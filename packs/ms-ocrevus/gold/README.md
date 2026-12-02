# gold

**Purpose:** Labelled gold set used by `gold-eval.yml` to score the pipeline and protect against drift.

**Should contain:** 300 to 400 posts, at least 20 per topic and per Entity Bucket, each tagged independently by two people, plus a record of Cohen's kappa per dimension (below 0.7 means the definition needs clarifying).

**Rule:** re-run the gold set before changing the prompt, taxonomy or model.
