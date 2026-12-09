from concurrent.futures import ThreadPoolExecutor
import json

from socialpipe_ports.classify import LLMClient, PromptProvider
from socialpipe_ports.models import Post


def chunk_posts(posts: list[Post], batch_size: int = 20) -> list[list[Post]]:
    """Split posts into batches of at most `batch_size` items."""
    if batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")
    return [posts[i : i + batch_size] for i in range(0, len(posts), batch_size)]


def strip_markdown_fences(raw_text: str) -> str:
    """Remove accidental ```json ... ``` code fences around a JSON response."""
    text = raw_text.strip()
    if not text.startswith("```"):
        return text

    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_llm_response(raw_text: str) -> dict[str, dict]:
    """Parse a JSON object keyed by post ID ({'<post_id>': {...}})."""
    cleaned = strip_markdown_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Expected top-level JSON object keyed by post id")

    parsed: dict[str, dict] = {}
    for post_id, item in data.items():
        if isinstance(item, dict):
            parsed[str(post_id)] = item
    return parsed


def _extract_entity_sentiments(item: dict) -> dict[str, str]:
    """Collect any target `*_sentiment` or `entity_sentiments` values from LLM JSON."""
    collected: dict[str, str] = {}
    nested = item.get("entity_sentiments")
    if isinstance(nested, dict):
        for k, v in nested.items():
            key = str(k).strip().lower()
            val = str(v).strip() if v is not None else ""
            if key and val:
                collected[key] = val

    for k, v in item.items():
        key = str(k).strip().lower()
        if key.endswith("_sentiment") and v is not None:
            val = str(v).strip()
            if val:
                collected[key] = val
    return collected


def apply_llm_result(
    post: Post,
    item: dict,
    *,
    non_relevant_reason_prefix: str = "not ms-related",
    default_sentiment_key: str = "domain_sentiment",
) -> None:
    """Copy prompt JSON classification fields onto `post`."""
    reason = str(item.get("reason") or "").strip()
    primary_topic = item.get("primary_topic")
    raw_conf = item.get("confidence")

    prefix_lower = non_relevant_reason_prefix.strip().lower()
    reason_lower = reason.lower()
    is_not_relevant = (
        bool(prefix_lower and reason_lower.startswith(prefix_lower))
        or reason_lower.startswith("not domain-related")
        or reason_lower.startswith("not ms-related")
        or (primary_topic in (None, "") and raw_conf is None)
    )

    if is_not_relevant:
        post.is_relevant = False
        post.speaker_voice = ""
        post.primary_topic = ""
        post.sentiment = ""
        post.entity_sentiments = {}
        post.confidence = None
        post.reason = reason
        post.llm_outputs = {}
        return

    entity_sentiments = _extract_entity_sentiments(item)
    raw_sentiment = str(item.get("sentiment") or "").strip()
    default_key = default_sentiment_key.strip().lower()
    if raw_sentiment and default_key and default_key not in entity_sentiments:
        entity_sentiments[default_key] = raw_sentiment

    fallback_entity_sent = (
        entity_sentiments.get(default_key)
        or entity_sentiments.get("domain_sentiment")
        or entity_sentiments.get("ms_sentiment")
        or ""
    )

    post.is_relevant = True
    post.speaker_voice = str(item.get("speaker_voice") or "").strip()
    post.primary_topic = (
        str(primary_topic).strip() if primary_topic is not None else ""
    )
    post.entity_sentiments = entity_sentiments
    post.sentiment = raw_sentiment or fallback_entity_sent
    post.confidence = float(raw_conf) if raw_conf is not None else None
    post.reason = reason
    post.llm_outputs = dict(item)

    raw_drugs = item.get("drugs_mentioned")
    if isinstance(raw_drugs, list):
        post.drugs_mentioned = [str(d).strip() for d in raw_drugs if str(d).strip()]

    if "theme" in item and item["theme"] is not None:
        post.theme = str(item["theme"]).strip()


def classify_batch(
    batch: list[Post],
    prompt_provider: PromptProvider,
    llm_client: LLMClient,
    *,
    non_relevant_reason_prefix: str = "not ms-related",
    default_sentiment_key: str = "domain_sentiment",
) -> list[Post]:
    """Classify one batch and return any posts missing from the LLM response."""
    if not batch:
        return []

    prompt = prompt_provider.render(batch)
    raw_response = llm_client.generate(prompt)

    try:
        results = parse_llm_response(raw_response)
    except (ValueError, TypeError):
        return list(batch)

    missing: list[Post] = []
    for post in batch:
        item = results.get(post.post_id)
        if item is None:
            missing.append(post)
            continue
        try:
            apply_llm_result(
                post,
                item,
                non_relevant_reason_prefix=non_relevant_reason_prefix,
                default_sentiment_key=default_sentiment_key,
            )
        except (ValueError, TypeError):
            missing.append(post)

    return missing


def _run_batch_with_retries(
    batch: list[Post],
    prompt_provider: PromptProvider,
    llm_client: LLMClient,
    max_retries: int,
    *,
    non_relevant_reason_prefix: str = "not ms-related",
    default_sentiment_key: str = "domain_sentiment",
) -> None:
    """Classify one batch and retry only missing post IDs up to `max_retries` times."""
    missing = classify_batch(
        batch,
        prompt_provider,
        llm_client,
        non_relevant_reason_prefix=non_relevant_reason_prefix,
        default_sentiment_key=default_sentiment_key,
    )
    for _ in range(max_retries):
        if not missing:
            break
        missing = classify_batch(
            missing,
            prompt_provider,
            llm_client,
            non_relevant_reason_prefix=non_relevant_reason_prefix,
            default_sentiment_key=default_sentiment_key,
        )

    for post in missing:
        issue = "classification missing from LLM response"
        if issue not in post.validation_issues:
            post.validation_issues.append(issue)


def run_classify(
    posts: list[Post],
    prompt_provider: PromptProvider,
    llm_client: LLMClient,
    batch_size: int = 20,
    max_retries: int = 2,
    max_workers: int | None = None,
    classify_all: bool = False,
    non_relevant_reason_prefix: str = "not ms-related",
    default_sentiment_key: str = "domain_sentiment",
) -> list[Post]:
    """Classify posts in batches, in parallel when multiple keys exist."""
    to_classify = (
        list(posts)
        if classify_all
        else [post for post in posts if post.send_to_llm]
    )
    batches = chunk_posts(to_classify, batch_size=batch_size)
    if not batches:
        return posts

    workers = (
        max_workers
        if max_workers is not None
        else int(getattr(llm_client, "recommended_workers", 1))
    )
    workers = max(1, min(workers, len(batches)))

    if workers == 1:
        for batch in batches:
            _run_batch_with_retries(
                batch,
                prompt_provider,
                llm_client,
                max_retries,
                non_relevant_reason_prefix=non_relevant_reason_prefix,
                default_sentiment_key=default_sentiment_key,
            )
        return posts

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                _run_batch_with_retries,
                batch,
                prompt_provider,
                llm_client,
                max_retries,
                non_relevant_reason_prefix=non_relevant_reason_prefix,
                default_sentiment_key=default_sentiment_key,
            )
            for batch in batches
        ]
        for future in futures:
            future.result()

    return posts
