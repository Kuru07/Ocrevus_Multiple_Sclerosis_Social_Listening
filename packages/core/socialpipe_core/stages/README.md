# socialpipe_core/stages

**Purpose:** One module per pipeline stage, run in order by the orchestrator.

| File | Stage |
|---|---|
| `clean.py` | Run the configured clean steps |
| `dedup.py` | Drop duplicates by the configured key |
| `pretag.py` | Rule-based entity tagging, no LLM |
| `classify.py` | LLM classification in batches, cache lookup |
| `postprocess.py` | Compute Entity Bucket in code, apply routing |
| `validate.py` | Check ids, allowed values, "Topic 11 iff not MS", canonical drugs |
| `qa.py` | Confidence threshold, escalation, review queue, audit sample |

**Rule:** stages talk to ports, never to vendor SDKs.
