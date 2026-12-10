"""Cluster naming, pairwise LLM merge consolidation, and noise assignment via `SovConfig`."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from . import progress
from .config import SovConfig
from .llm import ContextTooSmall

log = logging.getLogger(__name__)

NAME_SCHEMA = {
    "type": "object",
    "properties": {
        "theme": {"type": "string", "minLength": 3, "maxLength": 100},
        "description": {"type": "string", "minLength": 3, "maxLength": 500},
        "confidence": {"type": "number"},
    },
    "required": ["theme", "description", "confidence"],
}

GROUP_NAME_SCHEMA = {
    "type": "object",
    "properties": {
        "theme": {"type": "string", "maxLength": 100},
        "description": {"type": "string", "maxLength": 500},
    },
    "required": ["theme", "description"],
}

SAME_AS_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string", "maxLength": 600},
        "same_as": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["reason", "same_as"],
}

MERGE_NEIGHBOURS = 6
MERGE_EXAMPLES = 6
MERGE_AGREEMENT = 2 / 3


def centroids(vecs: np.ndarray, labels: np.ndarray) -> dict[int, np.ndarray]:
    """Compute unit-normalized centroid vectors for each non-noise cluster label."""
    out: dict[int, np.ndarray] = {}
    for c in sorted(set(labels)):
        if c < 0:
            continue
        m = vecs[labels == c].mean(axis=0)
        out[int(c)] = m / np.linalg.norm(m)
    return out


def _unique(posts: list[str]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for p in posts:
        counts[p] = counts.get(p, 0) + 1
    return list(counts.items())


def _fmt(posts: list[str]) -> str:
    lines: list[str] = []
    for i, (p, n) in enumerate(_unique(posts)):
        times = f" (posted {n} times)" if n > 1 else ""
        lines.append(f"[{i + 1}]{times} {p.strip()}")
    return "\n".join(lines)


def _name_messages(
    topic: str,
    keywords: list[str],
    posts: list[str],
    cfg: SovConfig,
) -> list[dict[str, str]]:
    n_unique = len(_unique(posts))
    user = (
        f"Parent topic: {topic}\n\n"
        f"A clustering step grouped these {len(posts)} posts ({n_unique} distinct texts) "
        f"together. Keywords that stand out in the group: {', '.join(keywords)}\n\n"
        f"=== POSTS IN THIS GROUP ===\n{_fmt(posts)}\n\n"
        "Read every post. Work out the single thing most of them share. Then give:\n"
        "- theme: a short, specific name (3 to 8 words) that would make sense on its own as a "
        f"row in a share of voice report. {cfg.resolved_naming_examples()}\n"
        "- description: one or two sentences on what the posts say. If a sizeable minority "
        "talks about something else, mention it here.\n"
        "- confidence: from 0 to 1, how clearly the posts share one theme."
    )
    return [
        {"role": "system", "content": cfg.resolved_system_prompt()},
        {"role": "user", "content": user},
    ]


def name_clusters(
    client: Any,
    topic: str,
    texts: list[str],
    vecs: np.ndarray,
    labels: np.ndarray,
    keywords: dict[int, list[str]],
    cfg: SovConfig | None = None,
) -> dict[int, dict[str, Any]]:
    """Name every cluster in a topic using `cfg` prompts. Returns `{label: info}`."""
    active_cfg = cfg or getattr(client, "cfg", None) or SovConfig()
    cents = centroids(vecs, labels)
    ids = list(cents)
    results: dict[int, dict[str, Any]] = {}
    progress.ui.task(f"Naming clusters: {topic}", len(ids))
    for c in ids:
        idx = np.where(labels == c)[0]
        order = idx[np.argsort(-(vecs[idx] @ cents[c]))]
        posts = [texts[i] for i in order]

        messages = _name_messages(topic, keywords.get(c, []), posts, active_cfg)
        n_tokens = client.count_tokens(messages)
        truncated = False
        if n_tokens > client.prompt_budget() and client.ctx < active_cfg.llm_ctx:
            raise ContextTooSmall(n_tokens)
        if n_tokens > client.prompt_budget():
            truncated = True
            keep = len(posts)
            while n_tokens > client.prompt_budget() and keep > 1:
                keep = int(keep * client.prompt_budget() / n_tokens * 0.97)
                messages = _name_messages(topic, keywords.get(c, []), posts[:keep], active_cfg)
                n_tokens = client.count_tokens(messages)
            log.warning(
                "CLUSTER TOO LARGE FOR CONTEXT: topic %s cluster %d has %d posts; "
                "only %d fit in %d tokens.",
                topic,
                c,
                len(posts),
                keep,
                client.ctx,
            )
        log.info("Naming cluster %d (%d posts, %d prompt tokens)", c, len(posts), n_tokens)
        answer = _name_one(client, messages, topic, c, keywords.get(c, []))
        if answer["theme"].strip().lower() == "other":
            answer["theme"] = f"Other ({', '.join(keywords.get(c, [])[:3])})"
        results[c] = {
            **answer,
            "size": len(posts),
            "prompt_tokens": n_tokens,
            "truncated": truncated,
            "keywords": keywords.get(c, []),
        }
        log.info("  -> %s (confidence %.2f)", answer["theme"], answer["confidence"])
        progress.ui.advance()
    return results


def _name_one(
    client: Any,
    messages: list[dict[str, str]],
    topic: str,
    c: int,
    keywords: list[str],
) -> dict[str, Any]:
    try:
        return client.chat_json(messages, NAME_SCHEMA, "cluster_name")[0]
    except ValueError:
        log.warning("Naming cluster %d in %s failed with thinking on; retrying without", c, topic)
    try:
        return client.chat_json_no_thinking(messages, NAME_SCHEMA, "cluster_name")[0]
    except ValueError:
        pass
    log.error("Could not name cluster %d in %s; using keyword fallback", c, topic)
    words = ", ".join(keywords[:4]) or f"cluster {c}"
    return {
        "theme": f"Unnamed theme ({words})",
        "description": "The LLM gave no usable name for this cluster; check it manually.",
        "confidence": 0.0,
    }


def _examples(
    texts: list[str],
    vecs: np.ndarray,
    labels: np.ndarray,
    c: int,
    cents: dict[int, np.ndarray],
    n: int = MERGE_EXAMPLES,
) -> list[str]:
    idx = np.where(labels == c)[0]
    out: list[str] = []
    for i in idx[np.argsort(-(vecs[idx] @ cents[c]))]:
        if texts[i] not in out:
            out.append(texts[i])
        if len(out) == n:
            break
    return out


def _merge_rules(cfg: SovConfig) -> str:
    return (
        "Judge the core claim or subject, the thing an analyst would count: who or what the "
        "posts are about and what they say about it.\n"
        "Count a group as the same theme when the core claim is the same, even if its posts cite "
        "a different source, describe a different mechanism, or use different wording or tone. "
        + cfg.resolved_merge_examples()
    )


def _describe(
    named: dict[int, dict[str, Any]],
    texts: list[str],
    vecs: np.ndarray,
    labels: np.ndarray,
    cents: dict[int, np.ndarray],
    c: int,
    n_examples: int,
) -> str:
    return (
        f"Theme: {named[c]['theme']}\nDescription: {named[c]['description']}\n"
        f"Example posts:\n{_fmt(_examples(texts, vecs, labels, c, cents, n_examples))}"
    )


def _which_are_same(
    client: Any,
    topic: str,
    named: dict[int, dict[str, Any]],
    texts: list[str],
    vecs: np.ndarray,
    labels: np.ndarray,
    cents: dict[int, np.ndarray],
    a: int,
    candidates: list[int],
    cfg: SovConfig,
) -> set[int]:
    others = "\n\n".join(
        f"=== GROUP {c} ===\n{_describe(named, texts, vecs, labels, cents, c, 4)}"
        for c in candidates
    )
    user = (
        f"Parent topic: {topic}\n\n=== MAIN GROUP ===\n"
        f"{_describe(named, texts, vecs, labels, cents, a, MERGE_EXAMPLES)}\n\n"
        f"Other groups in the same topic:\n\n{others}\n\n"
        "Which of the other groups should be reported as the same theme as the main group in "
        "a share of voice report? "
        + _merge_rules(cfg)
        + f"\nGive same_as as a list of group numbers from {sorted(candidates)}; it can be empty."
    )
    messages = [
        {"role": "system", "content": cfg.resolved_system_prompt()},
        {"role": "user", "content": user},
    ]
    n_tokens = client.count_tokens(messages)
    if n_tokens > client.prompt_budget() and client.ctx < cfg.llm_ctx:
        raise ContextTooSmall(n_tokens)
    try:
        answer, _ = client.chat_json(messages, SAME_AS_SCHEMA, "same_as")
    except ValueError:
        log.error("Merge check failed for %s; keeping it apart", named[a]["theme"])
        return set()
    same = {int(c) for c in answer["same_as"] if int(c) in candidates}
    log.info("  %s  ~  %s", named[a]["theme"], [named[c]["theme"] for c in same] or "none")
    return same


def merge_themes(
    client: Any,
    topic: str,
    named: dict[int, dict[str, Any]],
    texts: list[str],
    vecs: np.ndarray,
    labels: np.ndarray,
    cfg: SovConfig | None = None,
) -> dict[int, tuple[str, str]]:
    """Merge semantically identical clusters using pairwise neighbour verification."""
    active_cfg = cfg or getattr(client, "cfg", None) or SovConfig()
    ids = sorted(named)
    if len(ids) < 2:
        return {c: (named[c]["theme"], named[c]["description"]) for c in ids}

    cents = centroids(vecs, labels)
    cmat = np.stack([cents[c] for c in ids])
    sims = cmat @ cmat.T
    sim = {(a, b): float(sims[i, j]) for i, a in enumerate(ids) for j, b in enumerate(ids)}
    off_diag = sims[~np.eye(len(ids), dtype=bool)]
    close_enough = float(np.median(off_diag))

    votes: dict[tuple[int, int], list[bool]] = {}
    progress.ui.task(f"Checking themes for merges: {topic}", len(ids))
    for i, a in enumerate(ids):
        order = [j for j in np.argsort(-sims[i]) if j != i]
        candidates = [
            ids[j]
            for k, j in enumerate(order[:MERGE_NEIGHBOURS])
            if k == 0 or sims[i, j] >= close_enough
        ]
        same = _which_are_same(
            client, topic, named, texts, vecs, labels, cents, a, candidates, active_cfg
        )
        for c in candidates:
            pair = (min(a, c), max(a, c))
            votes.setdefault(pair, []).append(c in same)
        progress.ui.advance()
    verdicts = {p: all(v) for p, v in votes.items()}

    group_of: dict[int, frozenset[int]] = {c: frozenset([c]) for c in ids}
    for (a, b), is_same in sorted(verdicts.items(), key=lambda kv: -sim[kv[0]]):
        ga, gb = group_of[a], group_of[b]
        if not is_same or ga == gb:
            continue
        known = [verdicts.get((min(x, y), max(x, y)), False) for x in ga for y in gb]
        if sum(known) / len(known) >= MERGE_AGREEMENT:
            merged = ga | gb
            for c in merged:
                group_of[c] = merged

    groups = {g: sorted(g) for g in set(group_of.values())}
    out: dict[int, tuple[str, str]] = {}
    for members in groups.values():
        if len(members) == 1:
            c = members[0]
            out[c] = (named[c]["theme"], named[c]["description"])
            continue
        listing = "\n".join(
            f"- {named[c]['theme']}: {named[c]['description']}" for c in members
        )
        examples = sum((_examples(texts, vecs, labels, c, cents, 3) for c in members), [])
        user = (
            f"Parent topic: {topic}\n\nThese groups of posts were judged to be the same theme:\n"
            f"{listing}\n\nExample posts:\n{_fmt(examples)}\n\n"
            "Give one short theme name (3 to 8 words) and a one or two sentence description "
            "that covers all of them. Keep the most specific thing they share: the actual "
            "claim, product, person or event. Don't fall back to a vaguer umbrella name."
        )
        messages = [
            {"role": "system", "content": active_cfg.resolved_system_prompt()},
            {"role": "user", "content": user},
        ]
        try:
            answer, _ = client.chat_json(messages, GROUP_NAME_SCHEMA, "group_name")
        except ValueError:
            log.error("Could not rename merged group; using first member name")
            answer = {
                "theme": named[members[0]]["theme"],
                "description": named[members[0]]["description"],
            }
        log.info("Merged %s -> %s", [named[c]["theme"] for c in members], answer["theme"])
        for c in members:
            out[c] = (answer["theme"], answer["description"])
    return _unique_names(out, named)


def _unique_names(
    out: dict[int, tuple[str, str]], named: dict[int, dict[str, Any]]
) -> dict[int, tuple[str, str]]:
    owner: dict[str, frozenset[int]] = {}
    for c in sorted(out):
        name, desc = out[c]
        group = frozenset(k for k, v in out.items() if v == out[c])
        if name in owner and owner[name] != group:
            extra = next(
                (k for k in named[c].get("keywords", []) if k.lower() not in name.lower()),
                str(c),
            )
            new_name = f"{name} ({extra})"
            for k in group:
                out[k] = (new_name, desc)
            name = new_name
        owner[name] = group
    return out


def assign_noise(
    vecs: np.ndarray,
    labels: np.ndarray,
    final: dict[int, tuple[str, str]],
) -> tuple[np.ndarray, float | None, np.ndarray, np.ndarray]:
    """Assign each unclustered noise post to its nearest theme if above similarity floor."""
    theme_of = np.array([final[l][0] if l >= 0 else None for l in labels], dtype=object)
    names = sorted({v[0] for v in final.values()})
    if not names:
        return theme_of, None, np.zeros(len(labels), dtype=bool), np.full(len(labels), np.nan)

    cents = []
    for name in names:
        m = vecs[theme_of == name].mean(axis=0)
        cents.append(m / np.linalg.norm(m))
    cmat = np.stack(cents)
    name_idx = {n: i for i, n in enumerate(names)}

    clustered = labels >= 0
    own = np.array([vecs[i] @ cmat[name_idx[theme_of[i]]] for i in np.where(clustered)[0]])
    floor = float(np.percentile(own, 5))

    reassigned = np.zeros(len(labels), dtype=bool)
    for i in np.where(~clustered)[0]:
        s = cmat @ vecs[i]
        j = int(np.argmax(s))
        if s[j] >= floor:
            theme_of[i] = names[j]
            reassigned[i] = True
        else:
            theme_of[i] = "Other"

    closeness = np.array(
        [float(vecs[i] @ cmat[name_idx[t]]) if t in name_idx else np.nan for i, t in enumerate(theme_of)]
    )
    return theme_of, floor, reassigned, closeness
