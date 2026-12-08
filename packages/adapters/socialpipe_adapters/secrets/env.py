import os
from pathlib import Path

from socialpipe_ports.secrets import SecretsProvider


def _read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from a .env file without extra dependencies."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        clean_val = val.strip().strip('"').strip("'")
        if key.strip() and clean_val:
            values[key.strip()] = clean_val
    return values


class EnvSecretsProvider(SecretsProvider):
    """Reads single or multiple API keys from environment variables and optional .env."""

    def __init__(
        self,
        env_file: str | Path | None = None,
        environ: dict[str, str] | None = None,
    ) -> None:
        self._file_values = _read_env_file(Path(env_file)) if env_file else {}
        self._environ = os.environ if environ is None else environ

    def _lookup(self, name: str) -> str:
        if name in self._environ and self._environ[name].strip():
            return self._environ[name].strip()
        return self._file_values.get(name, "").strip()

    def _all_keys(self) -> list[str]:
        seen: list[str] = []
        for k in list(self._environ.keys()) + list(self._file_values.keys()):
            if k not in seen:
                seen.append(k)
        return seen

    def get(self, ref: str) -> str:
        """Return the first secret value matching `ref`."""
        keys = self.get_many(ref)
        return keys[0]

    def get_many(self, ref: str) -> list[str]:
        """Return all non-empty keys for `ref` (comma-separated, singular, or _1/_2)."""
        found: list[str] = []

        def add_value(raw: str) -> None:
            for part in raw.split(","):
                item = part.strip()
                if item and item not in found:
                    found.append(item)

        # 1. Exact ref (e.g. GEMINI_API_KEYS="k1,k2" or GEMINI_API_KEY="k1")
        direct = self._lookup(ref)
        if direct:
            add_value(direct)

        # 2. Singular fallback (GEMINI_API_KEYS -> GEMINI_API_KEY)
        singular = ref[:-1] if ref.endswith("S") else ref
        if singular != ref:
            single_val = self._lookup(singular)
            if single_val:
                add_value(single_val)

        # 3. Numbered variants (GEMINI_API_KEY_1, GEMINI_API_KEY_2, ...)
        prefixes = (f"{singular}_", f"{ref}_")
        numbered: list[tuple[int, str]] = []
        for env_name in self._all_keys():
            for prefix in prefixes:
                if env_name.startswith(prefix):
                    suffix = env_name[len(prefix) :]
                    if suffix.isdigit():
                        numbered.append((int(suffix), env_name))
                        break
        numbered.sort(key=lambda item: item[0])
        for _, env_name in numbered:
            val = self._lookup(env_name)
            if val:
                add_value(val)

        if not found:
            raise KeyError(f"Secret {ref!r} not found in environment")
        return found
