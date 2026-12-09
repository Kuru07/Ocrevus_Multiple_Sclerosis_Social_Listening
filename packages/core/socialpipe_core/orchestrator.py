"""Phase 1 ETL orchestrator: streaming batches, filtering, dedup, checkpointing, and export."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterator

from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import (
    DictionaryRuleTagger,
    RuleSentimentScorer,
)
from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.schema import PackConfig
from socialpipe_core.stages.classify import run_classify
from socialpipe_core.stages.clean import filter_and_clean_posts
from socialpipe_core.stages.dedup import LowercaseSha256DedupStrategy, assign_dedup_keys
from socialpipe_core.stages.field_mapper import FieldMapper
from socialpipe_core.stages.postprocess import (
    TopicCatalog,
    build_classified_export,
    run_postprocess,
)
from socialpipe_core.stages.pretag import tag_and_route_posts
from socialpipe_core.stages.qa import ThresholdConfidencePolicy, run_qa
from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    RelevanceContractRule,
    run_validate,
)
from socialpipe_ports.classify import LLMClient, PromptProvider
from socialpipe_ports.models import (
    CachedClassification,
    Phase1RunSummary,
    Phase2RunSummary,
    Post,
    RunContext,
)
from socialpipe_ports.qa import ConfidencePolicy
from socialpipe_ports.sink import ClassifiedSink, Sink
from socialpipe_ports.source import SourceConnector
from socialpipe_ports.state import ClassificationCache, StateStore
from socialpipe_ports.telemetry import Reporter
from socialpipe_ports.themes import ThemeConsolidator


def compute_file_sha256(file_path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 of an input file in streaming chunks."""
    h = hashlib.sha256()
    with Path(file_path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class _NullReporter:
    def emit(self, event: str, payload: dict[str, Any] | None = None) -> None:
        return None


def _stream_raw_rows(source: SourceConnector, batch_size: int) -> Iterator[dict[str, Any]]:
    for _, records in source.iter_batches(batch_size=batch_size, skip_batches=0):
        for rec in records:
            yield rec.data


class Phase1Orchestrator:
    """Coordinates Phase 1 ETL stages without invoking any LLM."""

    def __init__(
        self,
        pack: PackConfig,
        source: SourceConnector,
        state_store: StateStore,
        sink: Sink,
        reporter: Reporter | None = None,
    ) -> None:
        self.pack = pack
        self.source = source
        self.state_store = state_store
        self.sink = sink
        self.reporter = reporter or _NullReporter()
        self.mapper = FieldMapper(pack.fieldmap)
        self.clean_steps = build_clean_steps(pack.pipeline.phase1.cleaning_steps)
        self.tagger = DictionaryRuleTagger(pack.dictionary)
        self.router = YamlRouter(pack.routing)
        self.sentiment_scorer = RuleSentimentScorer(pack.dictionary.sentiment_lexicon)
        self.dedup_strategy = LowercaseSha256DedupStrategy()

    def run(
        self,
        ctx: RunContext,
        audit_output_path: str | Path | None = None,
        stop_after_batch: int | None = None,
    ) -> Phase1RunSummary:
        """Execute Phase 1 ETL. `stop_after_batch` is used by tests to simulate interruption."""
        headers = self.source.get_headers()
        self.mapper.validate_headers(headers)

        last_completed = self.state_store.init_or_validate_run(ctx)
        self.reporter.emit(
            "phase1_started",
            {"run_id": ctx.run_id, "resume_from_batch": last_completed},
        )

        try:
            for batch_idx, raw_records in self.source.iter_batches(
                batch_size=ctx.batch_size, skip_batches=last_completed
            ):
                mapped = [self.mapper.map_record(rec) for rec in raw_records]
                cleaned, empty_audit = filter_and_clean_posts(mapped, self.clean_steps)
                tagged, noise_audit = tag_and_route_posts(
                    cleaned, self.tagger, self.router, self.sentiment_scorer
                )
                assign_dedup_keys(tagged, self.dedup_strategy)

                all_audit = empty_audit + noise_audit
                new_unique, dup_cnt = self.state_store.commit_batch(
                    ctx=ctx,
                    batch_index=batch_idx,
                    total_rows_in_batch=len(raw_records),
                    surviving_posts=tagged,
                    audit_records=all_audit,
                )
                self.reporter.emit(
                    "batch_committed",
                    {
                        "batch": batch_idx,
                        "rows": len(raw_records),
                        "new_unique": new_unique,
                        "duplicates": dup_cnt,
                        "filtered_empty": len(empty_audit),
                        "filtered_noise": len(noise_audit),
                    },
                )
                if stop_after_batch is not None and batch_idx >= stop_after_batch:
                    raise InterruptedError(
                        f"Simulated interruption after batch {batch_idx}"
                    )

            self.sink.write_workbook(
                raw_headers=headers,
                raw_rows=_stream_raw_rows(self.source, ctx.batch_size),
                duplicate_rows=self.state_store.iter_duplicate_posts(ctx.run_id),
                unique_rows=self.state_store.iter_unique_posts(ctx.run_id),
                noise_rows=self.state_store.iter_noise_posts(ctx.run_id),
            )

            if audit_output_path is not None:
                audit_path = Path(audit_output_path)
                audit_path.parent.mkdir(parents=True, exist_ok=True)
                with audit_path.open("w", encoding="utf-8") as fh:
                    for rec in self.state_store.iter_audit_records(ctx.run_id):
                        fh.write(
                            json.dumps(
                                {
                                    "source_row": rec.source_row,
                                    "post_id": rec.post_id,
                                    "filter_stage": rec.filter_stage,
                                    "reason": rec.reason,
                                },
                                ensure_ascii=False,
                            )
                            + "\n"
                        )

            summary = self.state_store.mark_completed(ctx.run_id)
            self.reporter.emit("phase1_completed", {"run_id": ctx.run_id, "unique": summary.unique_count})
            return summary
        except Exception as exc:
            self.state_store.mark_failed(ctx.run_id, str(exc))
            raise


def compute_prompt_hash(prompt_template: str) -> str:
    """Compute a deterministic SHA-256 digest of the prompt template text."""
    return hashlib.sha256(prompt_template.encode("utf-8")).hexdigest()


def compute_cache_key(dedup_key: str, model: str, prompt_hash: str) -> str:
    """Build cache key tying deduped text hash to model name and prompt hash."""
    raw = f"{dedup_key}|{model}|{prompt_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _apply_cached_classification(post: Post, cached: CachedClassification) -> None:
    """Hydrate persisted Phase 2 fields onto `post` without re-calling LLM."""
    post.is_relevant = cached.is_relevant
    post.speaker_voice = cached.speaker_voice
    post.primary_topic = cached.primary_topic
    post.sentiment = cached.sentiment
    post.entity_sentiments = dict(cached.entity_sentiments)
    post.drugs_mentioned = list(cached.drugs_mentioned)
    post.confidence = cached.confidence
    post.reason = cached.reason
    if cached.theme:
        post.theme = cached.theme
    post.llm_outputs = dict(cached.llm_outputs)
    post.validation_issues = list(cached.validation_issues)
    post.qa_status = cached.qa_status
    post.needs_review = cached.needs_review


def _to_cached_record(
    post: Post, cache_key: str, model: str, prompt_hash: str
) -> CachedClassification:
    """Serialize a classified `Post` into a `CachedClassification` record."""
    return CachedClassification(
        cache_key=cache_key,
        dedup_key=post.dedup_key,
        model=model,
        prompt_hash=prompt_hash,
        is_relevant=post.is_relevant,
        speaker_voice=post.speaker_voice or "",
        primary_topic=str(post.primary_topic or ""),
        sentiment=post.sentiment or "",
        entity_sentiments=dict(post.entity_sentiments),
        drugs_mentioned=list(post.drugs_mentioned),
        confidence=post.confidence,
        reason=post.reason,
        theme=post.theme or "",
        llm_outputs=dict(post.llm_outputs),
        validation_issues=list(post.validation_issues),
        qa_status=post.qa_status,
        needs_review=post.needs_review,
    )


class Phase2Orchestrator:
    """Coordinates Phase 2 LLM classification, caching, QA, export, and SOV consolidation."""

    def __init__(
        self,
        pack: PackConfig,
        prompt_provider: PromptProvider,
        llm_client: LLMClient,
        sink: ClassifiedSink,
        taxonomy_path: str | Path,
        *,
        qa_policy: ConfidencePolicy | None = None,
        cache: ClassificationCache | None = None,
        theme_consolidator: ThemeConsolidator | None = None,
        model_name: str | None = None,
        reporter: Reporter | None = None,
    ) -> None:
        self.pack = pack
        self.prompt_provider = prompt_provider
        self.llm_client = llm_client
        self.sink = sink
        self.taxonomy_path = Path(taxonomy_path)
        self.qa_policy = qa_policy or ThresholdConfidencePolicy(
            threshold=pack.pipeline.phase2.qa_confidence_threshold
        )
        self.cache = cache
        self.theme_consolidator = theme_consolidator
        self.model_name = model_name or str(
            getattr(llm_client, "model", pack.pipeline.phase2.model)
        )
        self.reporter = reporter or _NullReporter()
        self.dedup_strategy = LowercaseSha256DedupStrategy()
        self.catalog = TopicCatalog.from_yaml(self.taxonomy_path)
        self.rules = [
            AllowedValuesRule.from_yaml(self.taxonomy_path),
            RelevanceContractRule.from_yaml(self.taxonomy_path),
        ]
        template_text = str(getattr(prompt_provider, "template", ""))
        self.prompt_hash = compute_prompt_hash(f"{template_text}|{pack.config_hash}")

    def _hydrate_from_cache(
        self, candidates: list[Post]
    ) -> tuple[dict[str, str], list[Post], int]:
        key_by_post_id = {
            post.post_id: compute_cache_key(
                post.dedup_key, self.model_name, self.prompt_hash
            )
            for post in candidates
        }
        if self.cache is None or not candidates:
            return key_by_post_id, list(candidates), 0

        cached_map = self.cache.get_classifications(list(key_by_post_id.values()))
        uncached: list[Post] = []
        cache_hits = 0
        for post in candidates:
            ckey = key_by_post_id[post.post_id]
            cached = cached_map.get(ckey)
            if cached is not None:
                _apply_cached_classification(post, cached)
                run_postprocess([post], config=self.pack.routing)
                cache_hits += 1
            else:
                uncached.append(post)
        return key_by_post_id, uncached, cache_hits

    def _write_export(
        self,
        posts: list[Post],
        *,
        include_analysis_columns: bool,
        extra_sheets: dict[str, tuple[list[str], list[dict[str, Any]]]] | None = None,
    ) -> str:
        cols, export_rows, qa_rows = build_classified_export(
            posts,
            catalog=self.catalog,
            columns=self.pack.fieldmap.unique_posts_columns,
            include_qa_columns=True,
            include_analysis_columns=include_analysis_columns,
            llm_field_map=self.pack.fieldmap.llm_field_map,
        )
        if extra_sheets:
            return self.sink.write_classified(
                cols, export_rows, qa_rows=qa_rows, extra_sheets=extra_sheets
            )
        return self.sink.write_classified(cols, export_rows, qa_rows=qa_rows)

    def run(
        self,
        posts: list[Post],
        *,
        run_id: str,
        classify_all: bool | None = None,
        batch_size: int | None = None,
        max_retries: int | None = None,
        wave_batches: int | None = None,
        topic_numbers: list[int] | None = None,
        include_analysis_columns: bool = True,
        stop_after_wave: int | None = None,
    ) -> Phase2RunSummary:
        """Execute Phase 2 waves with SQLite caching, export, and optional Stage 2 SOV."""
        p2 = self.pack.pipeline.phase2
        use_classify_all = p2.classify_all_posts if classify_all is None else classify_all
        eff_batch_size = batch_size or p2.batch_size
        eff_retries = p2.max_retries if max_retries is None else max_retries
        eff_wave_batches = wave_batches or p2.wave_batches

        missing_dedup = [p for p in posts if not p.dedup_key]
        if missing_dedup:
            assign_dedup_keys(missing_dedup, self.dedup_strategy)

        if use_classify_all:
            candidates = list(posts)
            skipped_noise = 0
        else:
            candidates = [p for p in posts if p.send_to_llm]
            skipped_posts = [p for p in posts if not p.send_to_llm]
            skipped_noise = len(skipped_posts)
            if skipped_posts:
                run_postprocess(skipped_posts, config=self.pack.routing)
                run_qa(skipped_posts, self.qa_policy)

        key_by_post_id, uncached, cache_hits = self._hydrate_from_cache(candidates)
        self.reporter.emit(
            "phase2_started",
            {
                "run_id": run_id,
                "total": len(posts),
                "cache_hits": cache_hits,
                "to_classify": len(uncached),
            },
        )

        wave_size = max(1, eff_batch_size * max(1, eff_wave_batches))
        llm_classified = 0
        for wave_idx, start in enumerate(range(0, len(uncached), wave_size), start=1):
            wave = uncached[start : start + wave_size]
            run_classify(
                wave,
                self.prompt_provider,
                self.llm_client,
                batch_size=eff_batch_size,
                max_retries=eff_retries,
                classify_all=use_classify_all,
                non_relevant_reason_prefix=self.pack.taxonomy.non_relevant_reason_prefix,
                default_sentiment_key=self.pack.taxonomy.default_domain_sentiment_key,
            )
            run_validate(wave, self.rules)
            run_postprocess(wave, config=self.pack.routing)
            run_qa(wave, self.qa_policy)

            to_cache = [
                _to_cached_record(
                    p, key_by_post_id[p.post_id], self.model_name, self.prompt_hash
                )
                for p in wave
                if "classification missing from LLM response" not in p.validation_issues
            ]
            if self.cache is not None and to_cache:
                self.cache.save_classifications(to_cache)
            llm_classified += len(wave)

            self.reporter.emit(
                "phase2_wave_completed",
                {"run_id": run_id, "wave": wave_idx, "classified": len(wave)},
            )
            if stop_after_wave is not None and wave_idx >= stop_after_wave:
                raise InterruptedError(
                    f"Simulated interruption after wave {wave_idx}"
                )

        written_path = self._write_export(
            posts, include_analysis_columns=include_analysis_columns
        )

        consolidated_count = 0
        if self.theme_consolidator is not None:
            consolidation = self.theme_consolidator.consolidate(
                written_path,
                sheet_name=p2.output_sheets[0],
                topic_numbers=topic_numbers,
            )
            for post in posts:
                hit = consolidation.themes_by_post_id.get(post.post_id)
                if hit is not None:
                    post.consolidated_theme = hit[0]
                    post.theme_justification = hit[1]
                    consolidated_count += 1
            extra_sheets = (
                {
                    "Theme Summary": (
                        consolidation.summary_columns,
                        consolidation.summary_rows,
                    )
                }
                if consolidation.summary_columns
                else None
            )
            written_path = self._write_export(
                posts,
                include_analysis_columns=True,
                extra_sheets=extra_sheets,
            )

        summary = Phase2RunSummary(
            run_id=run_id,
            status="COMPLETED",
            total_posts=len(posts),
            skipped_noise=skipped_noise,
            cache_hits=cache_hits,
            llm_classified=llm_classified,
            relevant_count=sum(1 for p in posts if p.is_relevant),
            not_relevant_count=sum(1 for p in posts if not p.is_relevant),
            qa_flagged_count=sum(1 for p in posts if p.needs_review),
            validation_issue_count=sum(1 for p in posts if p.validation_issues),
            consolidated_theme_count=consolidated_count,
            output_file=written_path,
        )
        self.reporter.emit(
            "phase2_completed",
            {"run_id": run_id, "output_file": written_path},
        )
        return summary
