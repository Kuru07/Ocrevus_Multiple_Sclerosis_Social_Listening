# socialpipe_core/builtin

**Purpose:** Default, vendor-free implementations of ports that are driven by pack config.

**Should contain:**
- `clean_steps.py`: regex clean steps (ordered, configurable)
- `dictionary_tagger.py`: `RuleTagger` driven by `dictionary.yaml`
- `yaml_router.py`: `Router` driven by `routing.yaml` (entity bucket logic)
- `jinja_prompt_provider.py`: sandboxed Jinja `PromptProvider` for the `.md` prompts

**Rule:** anything needing a third-party service belongs in `adapters`, not here.
