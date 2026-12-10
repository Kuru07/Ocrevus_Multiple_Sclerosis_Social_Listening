"""Bootstrap helper to wire a Phase1Orchestrator from a pack and file paths."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import (
    DictionaryRuleTagger,
    RuleSentimentScorer,
)
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.config.schema import PackConfig
from socialpipe_core.orchestrator import (
    Phase1Orchestrator,
    Phase2Orchestrator,
    compute_file_sha256,
)
from socialpipe_core.registry import (
    create_classified_sink,
    create_llm_client,
    create_secrets_provider,
    create_source,
    create_state_store,
    create_theme_consolidator,
    create_xlsx_sink,
)
from socialpipe_core.stages.clean import filter_and_clean_posts
from socialpipe_core.stages.dedup import LowercaseSha256DedupStrategy, assign_dedup_keys
from socialpipe_core.stages.field_mapper import FieldMapper
from socialpipe_core.stages.pretag import tag_and_route_posts
from socialpipe_ports.classify import LLMClient
from socialpipe_ports.models import Phase1RunSummary, Phase2RunSummary, Post, RunContext
from socialpipe_ports.themes import ThemeConsolidator


def run_phase1_etl(
    pack_dir: str | Path,
    input_path: str | Path,
    output_path: str | Path,
    state_db_path: str | Path | None = None,
    audit_output_path: str | Path | None = None,
    run_id: str | None = None,
    resume: bool = False,
    batch_size: int | None = None,
    stop_after_batch: int | None = None,
) -> Phase1RunSummary:
    """Build and run the Phase 1 ETL pipeline."""
    pack = load_pack_from_dir(pack_dir)
    out_path = Path(output_path)
    db_path = Path(state_db_path) if state_db_path else out_path.with_suffix(".state.db")
    audit_path = Path(audit_output_path) if audit_output_path else out_path.with_suffix(".audit.jsonl")

    effective_batch_size = batch_size or pack.pipeline.phase1.batch_size
    effective_run_id = run_id or f"{pack.pack_id}-{uuid.uuid4().hex[:8]}"

    source = create_source(input_path, sheet_name=pack.pipeline.phase1.source_sheet)
    state_store = create_state_store(db_path)
    sink = create_xlsx_sink(
        output_path=out_path,
        duplicate_columns=pack.fieldmap.duplicate_posts_columns,
        unique_columns=pack.fieldmap.unique_posts_columns,
        noise_columns=pack.fieldmap.noise_posts_columns,
        sheet_names=pack.pipeline.phase1.output_sheets,
        fail_on_cell_overflow=pack.pipeline.phase1.fail_on_cell_overflow,
    )

    ctx = RunContext(
        run_id=effective_run_id,
        pack_id=pack.pack_id,
        pack_version=pack.pack_version,
        config_hash=pack.config_hash,
        input_file=str(input_path),
        input_file_hash=compute_file_sha256(input_path),
        output_file=str(out_path),
        batch_size=effective_batch_size,
        resume=resume,
        unique_columns=tuple(pack.fieldmap.unique_posts_columns),
        duplicate_columns=tuple(pack.fieldmap.duplicate_posts_columns),
        noise_columns=tuple(pack.fieldmap.noise_posts_columns),
    )

    try:
        orchestrator = Phase1Orchestrator(
            pack=pack,
            source=source,
            state_store=state_store,
            sink=sink,
        )
        return orchestrator.run(
            ctx=ctx,
            audit_output_path=audit_path,
            stop_after_batch=stop_after_batch,
        )
    finally:
        state_store.close()


def _safe_int(val: Any, default: int | None = None) -> int | None:
    if val is None:
        return default
    text = str(val).strip()
    if text.isdigit():
        return int(text)
    return default


def _str_val(val: Any) -> str:
    return "" if val is None else str(val)


def _post_from_unique_row(
    row_num: int,
    data: dict[str, Any],
    pack: PackConfig,
) -> Post:
    """Hydrate a Post directly from a Phase 1 `Unique Posts` sheet row."""
    sc = pack.fieldmap.source_columns
    post_id_col = sc.get("post_id", "Post ID")
    msg_col = pack.fieldmap.text_resolution.fallback_columns[0]
    msg = _str_val(data.get(msg_col) if msg_col in data else data.get("Message"))
    raw_drugs = _str_val(data.get("Drug Mentions"))
    pre_drugs = [d.strip() for d in raw_drugs.split(",") if d.strip()] if raw_drugs else []
    bucket = _str_val(data.get("Entity Bucket")).strip()
    is_rule_noise = bucket == pack.routing.buckets.noise
    return Post(
        source_row=row_num,
        post_id=_str_val(data.get(post_id_col) if post_id_col in data else data.get("Post ID")),
        raw_text=msg,
        clean_text=msg,
        raw_row=data,
        sender_user_id=_str_val(data.get(sc.get("sender_user_id", "SenderUserId"))),
        sender_screen_name=_str_val(data.get(sc.get("sender_screen_name", "SenderScreenName"))),
        sender_profile_link=_str_val(data.get(sc.get("sender_profile_link", "SenderProfileLink"))),
        sender_followers_count=data.get(sc.get("sender_followers_count", "Sender Followers Count"), ""),
        sender_influencer_score=data.get(sc.get("sender_influencer_score", "SenderInfluencerScore"), ""),
        sender_age=data.get(sc.get("sender_age", "SenderAge"), ""),
        sender_gender=_str_val(data.get(sc.get("sender_gender", "SenderGender"))),
        created_time=_str_val(data.get(sc.get("created_time", "CreatedTime"))),
        country_code=_str_val(data.get(sc.get("country_code", "CountryCode"))),
        year_month=_str_val(data.get("Year-Month")),
        pre_drugs=pre_drugs,
        domain_matched=not is_rule_noise,
        send_to_llm=not is_rule_noise,
        noise_reason="phase1_rule_noise" if is_rule_noise else "",
        entity_bucket=bucket,
        sentiment=_str_val(data.get("Sentiment")),
        group_id=_safe_int(data.get("Group_ID")),
        repeated_count=_safe_int(data.get("Repeated_Count"), default=1) or 1,
    )


def _load_posts_for_phase2(
    pack: PackConfig,
    input_path: str | Path,
    *,
    sheet_name: str | None = None,
    max_posts: int | None = None,
) -> list[Post]:
    """Load posts from Phase 1 `Unique Posts`, raw export, or minimal sheet."""
    target_sheet = sheet_name or "Unique Posts"
    source = create_source(input_path, sheet_name=target_sheet)
    headers = source.get_headers()
    header_set = set(headers)
    is_phase1_unique = "Entity Bucket" in header_set and "Drug Mentions" in header_set
    has_full_fieldmap = all(col in header_set for col in pack.fieldmap.required_source_columns)

    sc = pack.fieldmap.source_columns
    post_id_col = sc.get("post_id", "Post ID")
    text_col = pack.fieldmap.text_resolution.fallback_columns[0]
    mapper = FieldMapper(pack.fieldmap) if (not is_phase1_unique and has_full_fieldmap) else None
    posts: list[Post] = []
    batch_sz = min(max_posts, 1000) if max_posts else 1000

    for _, records in source.iter_batches(batch_size=batch_sz, skip_batches=0):
        for rec in records:
            if is_phase1_unique:
                posts.append(_post_from_unique_row(rec.row_number, rec.data, pack))
            elif mapper is not None:
                posts.append(mapper.map_record(rec))
            else:
                msg = _str_val(rec.data.get(text_col) if text_col in rec.data else rec.data.get("Message"))
                posts.append(
                    Post(
                        source_row=rec.row_number,
                        post_id=_str_val(rec.data.get(post_id_col) if post_id_col in rec.data else rec.data.get("Post ID")),
                        raw_text=msg,
                        raw_row=rec.data,
                        group_id=_safe_int(rec.data.get("Group_ID")),
                    )
                )
            if max_posts is not None and len(posts) >= max_posts:
                break
        if max_posts is not None and len(posts) >= max_posts:
            break

    if is_phase1_unique:
        assign_dedup_keys(posts, LowercaseSha256DedupStrategy())
        return posts

    cleaned, _ = filter_and_clean_posts(
        posts, build_clean_steps(pack.pipeline.phase1.cleaning_steps)
    )
    tagged, _ = tag_and_route_posts(
        cleaned,
        DictionaryRuleTagger(pack.dictionary),
        YamlRouter(pack.routing),
        RuleSentimentScorer(pack.dictionary.sentiment_lexicon),
    )
    assign_dedup_keys(tagged, LowercaseSha256DedupStrategy())
    return tagged


def run_phase2_classify(
    pack_dir: str | Path,
    input_path: str | Path,
    output_path: str | Path,
    *,
    sheet_name: str | None = None,
    state_db_path: str | Path | None = None,
    env_file: str | Path | None = None,
    run_id: str | None = None,
    batch_size: int | None = None,
    wave_batches: int | None = None,
    model: str | None = None,
    classify_all: bool | None = None,
    max_posts: int | None = None,
    consolidate_themes: bool | None = None,
    sov_dir: str | Path | None = None,
    topic_numbers: list[int] | None = None,
    stop_after_wave: int | None = None,
    llm_client: LLMClient | None = None,
    theme_consolidator: ThemeConsolidator | None = None,
) -> Phase2RunSummary:
    """Build and execute the Phase 2 LLM classification, caching, and export pipeline."""
    pack_root = Path(pack_dir)
    pack = load_pack_from_dir(pack_root)
    p2 = pack.pipeline.phase2
    out_path = Path(output_path)
    db_path = Path(state_db_path) if state_db_path else out_path.with_suffix(".state.db")
    effective_run_id = run_id or f"{pack.pack_id}-p2-{uuid.uuid4().hex[:8]}"

    posts = _load_posts_for_phase2(
        pack, input_path, sheet_name=sheet_name, max_posts=max_posts
    )
    prompt_provider = PromptTemplateProvider.from_file(
        pack_root / p2.prompt_file, pack=pack
    )
    taxonomy_path = pack_root / p2.taxonomy_file

    if llm_client is None:
        secrets = create_secrets_provider(env_file=env_file)
        llm_client = create_llm_client(
            secrets,
            p2.secret_ref,
            model=model or p2.model,
            thinking_level=p2.thinking_level,
            requests_per_minute=p2.requests_per_minute,
        )

    use_consolidate = (
        p2.theme_consolidation.enabled
        if consolidate_themes is None
        else consolidate_themes
    )
    consolidator = theme_consolidator
    if consolidator is None and use_consolidate:
        tc = p2.theme_consolidation
        taxonomy_aliases = {
            f"{t.id}. {alias}": f"{t.id}. {t.name}"
            for t in pack.taxonomy.topics
            for alias in t.aliases
        }
        merged_aliases = {**taxonomy_aliases, **tc.topic_aliases}
        skip_words = tuple(
            dict.fromkeys(
                [
                    pack.taxonomy.non_relevant_topic_label.lower(),
                    *(w.lower() for w in tc.skip_topic_words),
                    "non-domain",
                    "noise",
                ]
            )
        )
        consolidator = create_theme_consolidator(
            sov_dir=sov_dir or tc.sov_dir,
            python_executable=tc.python_executable,
            leiden=tc.leiden,
            backend=tc.backend,
            domain_name=pack.taxonomy.domain_name,
            primary_brand=pack.routing.primary_brand,
            id_column=tc.id_column or pack.fieldmap.source_columns.get("post_id", "Post ID"),
            text_columns=tc.text_columns or pack.fieldmap.text_resolution.fallback_columns,
            topic_column=tc.topic_column,
            topic_aliases=merged_aliases,
            skip_topic_words=skip_words,
            min_words_to_cluster=tc.min_words_to_cluster,
            embed_instruction=tc.embed_instruction,
            system_prompt=tc.system_prompt,
            naming_examples=tc.naming_examples,
            merge_examples=tc.merge_examples,
            cache_dir=tc.cache_dir or (out_path.parent / ".sov_cache"),
            models_dir=tc.models_dir,
        )

    qa_sheet = p2.output_sheets[1] if len(p2.output_sheets) > 1 else "QA Review"
    sink = create_classified_sink(
        out_path,
        main_sheet=p2.output_sheets[0] if p2.output_sheets else "Unique Posts",
        qa_sheet=qa_sheet,
        fail_on_cell_overflow=p2.fail_on_cell_overflow,
    )
    cache = create_state_store(db_path, backend=pack.pipeline.phase1.state_backend)

    try:
        orchestrator = Phase2Orchestrator(
            pack=pack,
            prompt_provider=prompt_provider,
            llm_client=llm_client,
            sink=sink,
            taxonomy_path=taxonomy_path,
            cache=cache,
            theme_consolidator=consolidator,
            model_name=model or getattr(llm_client, "model", p2.model),
        )
        return orchestrator.run(
            posts,
            run_id=effective_run_id,
            classify_all=classify_all,
            batch_size=batch_size,
            wave_batches=wave_batches,
            topic_numbers=topic_numbers or p2.theme_consolidation.topic_numbers,
            stop_after_wave=stop_after_wave,
        )
    finally:
        cache.close()
