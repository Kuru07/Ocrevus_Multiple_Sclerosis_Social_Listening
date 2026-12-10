"""Modular Stage 2 theme-consolidation orchestrator driven by `SovConfig`."""

from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
import re
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

from . import cluster, data, embed, llm, progress, themes
from .config import SovConfig, build_sov_config, config_signature
from .keywords import ctfidf_keywords

log = logging.getLogger(__name__)


def _duration(seconds: float) -> str:
    h, rest = divmod(int(round(seconds)), 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m}m {s:02d}s" if m else f"{s}s"


class Timer:
    def __init__(self) -> None:
        self.times: dict[str, float] = {}

    def __call__(self, name: str):
        timer = self

        class _Block:
            def __enter__(self) -> None:
                self.t = time.time()

            def __exit__(self, *exc: Any) -> None:
                elapsed = time.time() - self.t
                timer.times[name] = timer.times.get(name, 0.0) + elapsed
                log.info("[%s] %.1fs", name, elapsed)

        return _Block()


def estimate_prompt_tokens(texts: list[str], vecs: np.ndarray, labels: np.ndarray) -> int:
    ids = sorted(set(labels) - {-1})
    if not ids:
        return 2000
    cents = themes.centroids(vecs, labels)
    naming = max(sum(len(t) for t in set(t for t, l in zip(texts, labels) if l == c)) for c in ids)
    examples = {c: sum(len(t) for t in themes._examples(texts, vecs, labels, c, cents)) for c in ids}
    cmat = np.stack([cents[c] for c in ids])
    merge = 0
    for i, c in enumerate(ids):
        near = [ids[j] for j in np.argsort(-(cmat @ cmat[i])) if ids[j] != c][:themes.MERGE_NEIGHBOURS]
        merge = max(merge, examples[c] + sum(examples[o] for o in near))
    return max(naming, merge) // 3 + 1500


def log_repeats(kept: pd.DataFrame, text_col: str, run_log: dict[str, Any]) -> None:
    text = kept[text_col].fillna("").astype(str)
    repeated = text.duplicated(keep=False)
    extra = int(text.duplicated().sum())
    log.info(
        "Exact repeats: %d posts are copies (%d distinct, %d extra). All kept.",
        int(repeated.sum()),
        int(text[repeated].nunique()),
        extra,
    )
    per_topic: dict[str, int] = {}
    for name, g in kept.assign(_t=text).groupby("topic_clean"):
        n = int(g["_t"].duplicated().sum())
        if n:
            per_topic[str(name)] = n
    run_log["exact_repeats"] = {"extra_copies": extra, "per_topic": per_topic}


class LLMServer:
    """Manages local llama.cpp server lifecycle with dynamic context resizing."""

    def __init__(self, cfg: SovConfig, timer: Timer) -> None:
        self.cfg = cfg
        self.max_ctx = cfg.llm_ctx
        self.timer = timer
        self.cm = None
        self.client: llm.Client | None = None
        self.ctx = 0
        self.history: list[dict[str, int]] = []
        self.crashes = 0

    def ensure(self, prompt_tokens: int, grow_only: bool = False) -> None:
        ctx, cpu_layers = llm.pick_context(prompt_tokens, self.cfg)
        ctx = min(ctx, self.max_ctx)
        if grow_only and ctx <= self.ctx:
            bigger = [t for t in self.cfg.context_tiers if self.ctx < t[0] <= self.max_ctx]
            if not bigger:
                raise RuntimeError(
                    f"Prompt of {prompt_tokens} tokens exceeds max context ({self.ctx})"
                )
            ctx, cpu_layers = bigger[0]
        if ctx == self.ctx:
            return
        self.stop()
        self._launch(ctx, cpu_layers)

    def _launch(self, ctx: int, cpu_layers: int) -> None:
        for attempt in range(4):
            progress.ui.set_stage(f"Loading naming LLM ({ctx // 1024}k context)")
            try:
                with self.timer("llm load"):
                    self.cm = llm.start(ctx, cpu_layers, self.cfg)
                    url = self.cm.__enter__()
                break
            except RuntimeError:
                if attempt == 3:
                    raise
                log.warning(
                    "LLM failed with %d layers on CPU; trying %d",
                    cpu_layers,
                    cpu_layers + 6,
                )
                cpu_layers += 6
        self.client = llm.Client(url, ctx, self.cfg)
        self.ctx = ctx
        self.history.append({"context": ctx, "cpu_layers": cpu_layers})

    def restart(self) -> None:
        ctx = self.ctx
        self.stop()
        self.ctx = 0
        layers = next((t[1] for t in self.cfg.context_tiers if t[0] == ctx), 0)
        if self.cfg.llm_cpu_ffn_layers is not None:
            layers = int(self.cfg.llm_cpu_ffn_layers)
        self._launch(ctx, layers)

    def stop(self) -> None:
        if self.cm is not None:
            self.cm.__exit__(None, None, None)
            self.cm = None


def summary_table(kept: pd.DataFrame, text_col: str) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    themed = kept[kept["Consolidated Theme"].notna()]
    for (topic, theme), g in themed.groupby(["topic_clean", "Consolidated Theme"], sort=True):
        typical = g.sort_values("Theme Similarity", ascending=False).drop_duplicates(text_col)
        examples = typical[text_col].astype(str).head(5)
        row: dict[str, Any] = {
            "Topic": topic,
            "Consolidated Theme": theme,
            "Description": g["Theme Description"].iloc[0],
            "Posts": len(g),
            "From noise": int(g["Theme Assigned By"].str.endswith("nearest theme").sum()),
            "Truncated in LLM step": bool(g["Theme Truncated"].any()),
        }
        for i, ex in enumerate(examples, 1):
            row[f"Example {i}"] = ex[:1000]
        rows.append(row)
    if not rows:
        return pd.DataFrame(
            columns=["Topic", "Consolidated Theme", "Description", "Posts", "From noise", "Truncated in LLM step"]
        )
    out = pd.DataFrame(rows)
    return out.sort_values(["Topic", "Posts"], ascending=[True, False])


def write_outputs(
    out_df: pd.DataFrame,
    run_log: dict[str, Any],
    output_dir: Path,
    out_name: str,
    text_col: str,
) -> None:
    xlsx = output_dir / f"{out_name}.xlsx"
    xlsx.parent.mkdir(parents=True, exist_ok=True)
    original_cols = [c for c in out_df.columns if c not in ("topic_clean", "topic_num")]
    with pd.ExcelWriter(xlsx) as w:
        out_df.rename(columns={"topic_clean": "Topic"})[["Topic"] + original_cols].to_excel(
            w, sheet_name="Posts", index=False
        )
        summary_table(out_df, text_col).to_excel(w, sheet_name="Theme Summary", index=False)
        params = [
            {
                "Topic": t,
                "Posts": i["posts"],
                **{k: v for k, v in i["hdbscan"].items()},
                "Leiden": json.dumps(i.get("leiden")) if i.get("leiden") else "",
                "Noise floor": i.get("noise_floor"),
                "Largest cluster prompt tokens": i.get("largest_cluster_tokens"),
                "Truncated clusters": ", ".join(map(str, i.get("truncated_clusters", []))),
            }
            for t, i in run_log["topics"].items()
        ]
        pd.DataFrame(params).to_excel(w, sheet_name="Run Log", index=False)
        pd.DataFrame([run_log["timings_s"]]).to_excel(
            w, sheet_name="Run Log", index=False, startrow=len(params) + 3
        )
    with open(output_dir / f"{out_name}_runlog.json", "w", encoding="utf-8") as fh:
        json.dump(run_log, fh, indent=2, default=float)
    log.info("Wrote %s (+ _runlog.json)", xlsx)


def run(
    input_path: str | Path,
    sheet: str | None = None,
    output_dir: str | Path | None = None,
    topic_numbers: list[int] | None = None,
    text_column: str | None = None,
    leiden: bool = False,
    out_name: str | None = None,
    *,
    cfg: SovConfig | None = None,
    domain_name: str | None = None,
    primary_brand: str | None = None,
    skip_topic_words: tuple[str, ...] | list[str] | None = None,
    cache_dir: str | Path | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Run integrated theme consolidation on `input_path` using an explicit `SovConfig`."""
    active_cfg = cfg or build_sov_config(
        domain_name=domain_name,
        primary_brand=primary_brand,
        sheet=sheet,
        skip_topic_words=skip_topic_words,
        cache_dir=cache_dir,
        output_dir=output_dir,
    )
    out_root = Path(output_dir) if output_dir is not None else active_cfg.output_dir
    active_cfg.cache_dir.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)

    ui = progress.ui
    timer = Timer()
    run_start = time.time()
    run_log: dict[str, Any] = {
        "started": datetime.now().isoformat(timespec="seconds"),
        **config_signature(active_cfg),
        "input": str(input_path),
        "topics": {},
    }

    ui.set_stage("Loading posts")
    with timer("load"):
        df, cols = data.load(input_path, active_cfg, sheet=sheet, text_column=text_column)
        available = data.list_topics(df, active_cfg)
        wanted = sorted(set(topic_numbers)) if topic_numbers else list(available)
        missing = [t for t in wanted if t not in available]
        if missing:
            raise ValueError(f"Unknown topic number(s) {missing}. Available: {available}")
        kept = df[df["topic_num"].isin(wanted)].copy()
        log.info("%d posts in selected topics", len(kept))
        log_repeats(kept, cols.text_col, run_log)
        for num in wanted:
            ui.add_topic(available[num], int((kept["topic_num"] == num).sum()))

    ui.set_stage("Embedding posts")
    with timer("embed"):
        vecs = embed.embed_posts(
            kept[cols.text_col].fillna("").astype(str).tolist(), active_cfg
        )

    per_topic: dict[int, tuple] = {}
    ui.set_stage("Clustering each topic")
    for num in wanted:
        name = available[num]
        mask = (kept["topic_num"] == num).to_numpy()
        texts = kept.loc[mask, cols.text_col].fillna("").astype(str).tolist()
        tv = vecs[mask]
        ui.topic(name, status="running", step="clustering")
        ui.task(f"Clustering: {name}", None)
        t0 = time.time()
        words = np.array([len(re.findall(r"[^\W\d_]{2,}", t)) for t in texts])
        substantive = words >= active_cfg.min_words_to_cluster
        with timer("cluster"):
            labels = np.full(len(texts), -1)
            sub_labels, chosen, sweep = cluster.cluster_topic(tv[substantive])
            labels[substantive] = sub_labels
        ui.topic(
            name,
            status="waiting",
            step="clustered, waiting for LLM",
            clusters=labels.max() + 1,
            noise=f"{(labels < 0).mean():.0%}",
        )
        info: dict[str, Any] = {"posts": len(texts), "hdbscan": chosen, "sweep": sweep}
        if leiden:
            with timer("leiden check"):
                info["leiden"] = cluster.leiden_check(tv, labels)
        with timer("keywords"):
            kw = ctfidf_keywords(texts, labels)
        per_topic[num] = (mask, texts, tv, labels, kw, substantive, time.time() - t0)
        run_log["topics"][name] = info

    kept["Cluster"] = -1
    kept["Consolidated Theme"] = None
    kept["Theme Description"] = None
    kept["Theme Assigned By"] = None
    kept["Theme Truncated"] = False
    kept["Theme Similarity"] = np.nan

    server = LLMServer(active_cfg, timer)
    try:
        ui.set_stage("Naming and merging themes")
        for num, (mask, texts, tv, labels, kw, substantive, cluster_time) in per_topic.items():
            name = available[num]
            info = run_log["topics"][name]
            t0 = time.time() - cluster_time
            server.ensure(estimate_prompt_tokens(texts, tv, labels))
            while True:
                try:
                    ui.topic(name, status="running", step="naming clusters")
                    with timer("llm naming"):
                        named = themes.name_clusters(
                            server.client, name, texts, tv, labels, kw, active_cfg
                        )
                    ui.topic(name, step="merging themes")
                    with timer("llm merge"):
                        final = themes.merge_themes(
                            server.client, name, named, texts, tv, labels, active_cfg
                        )
                    break
                except llm.ContextTooSmall as exc:
                    server.ensure(exc.prompt_tokens, grow_only=True)
                except requests.ConnectionError:
                    server.crashes += 1
                    if server.crashes > 3:
                        raise
                    server.restart()

            theme_of, floor, reassigned, closeness = themes.assign_noise(tv, labels, final)
            desc = {t: d for t, d in final.values()}
            desc["Other"] = "Did not fit any theme in this topic closely enough."
            truncated_themes = {final[c][0] for c, n in named.items() if n["truncated"]}

            rows = kept.index[mask]
            kept.loc[rows, "Cluster"] = labels
            kept.loc[rows, "Consolidated Theme"] = theme_of
            kept.loc[rows, "Theme Description"] = [desc[t] for t in theme_of]
            how = np.where(
                labels >= 0,
                "cluster",
                np.where(reassigned, "nearest theme", "below floor"),
            )
            how = np.where(~substantive, np.char.add("short post, ", how.astype(str)), how)
            kept.loc[rows, "Theme Assigned By"] = how
            kept.loc[rows, "Theme Truncated"] = [t in truncated_themes for t in theme_of]
            kept.loc[rows, "Theme Similarity"] = np.round(closeness, 3)

            info["clusters"] = {
                int(c): {k: v for k, v in n.items()} | {"final_theme": final[c][0]}
                for c, n in named.items()
            }
            info["noise_floor"] = floor
            info["largest_cluster_tokens"] = max(
                (n["prompt_tokens"] for n in named.values()), default=0
            )
            info["truncated_clusters"] = [
                int(c) for c, n in named.items() if n["truncated"]
            ]
            n_themes = len({t for t in theme_of if t != "Other"})
            note = f"done, {len(info['truncated_clusters'])} truncated!" if info["truncated_clusters"] else "done"
            ui.topic(name, status="done", step=note, themes=n_themes, time=f"{time.time() - t0:.0f}s")
        run_log["llm_context"] = server.history
    finally:
        server.stop()

    run_log["timings_s"] = {k: round(v, 1) for k, v in timer.times.items()}
    run_log["timings_s"]["total"] = round(time.time() - run_start, 1)
    run_log["finished"] = datetime.now().isoformat(timespec="seconds")
    resolved_out_name = out_name or f"sov_themes_{datetime.now():%Y%m%d_%H%M}"

    skipped = df[~df["topic_num"].isin(list(available))].copy()
    skipped["Theme Assigned By"] = np.where(
        skipped["topic_clean"].isna() | skipped["topic_num"].isna(),
        "skipped (no topic)",
        "skipped (non-relevant/noise topic)",
    )
    skipped["Cluster"] = -1
    skipped["Consolidated Theme"] = None
    skipped["Theme Description"] = None
    skipped["Theme Truncated"] = False
    skipped["Theme Similarity"] = np.nan
    out_df = pd.concat([kept, skipped]).sort_index()

    ui.set_stage("Writing output")
    out_df.to_pickle(active_cfg.cache_dir / "last_run_posts.pkl")
    with open(active_cfg.cache_dir / "last_run_log.json", "w", encoding="utf-8") as fh:
        json.dump(run_log, fh, indent=2, default=float)
    write_outputs(out_df, run_log, out_root, resolved_out_name, cols.text_col)
    took = _duration(time.time() - run_start)
    log.info("Finished in %s", took)
    ui.set_stage(f"Finished in {took}")
    return kept, run_log
