"""Private-vault prompt loader (zero proprietary prompts or API keys inside tracked repo files).

Resolution order:
1. ``ESSAYMIND_PROMPTS_FILE`` environment variable (JSON mapping ``role -> prompt string``)
2. ``~/.config/essaymind/prompts.json`` (same vault location used by ``scripts/local_server.py``)
3. Minimal schema-only fallback strings (keeps public repo free of proprietary teaching/grading IP).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

_GENERIC_FALLBACKS: dict[str, str] = {
    "generate": "Return valid JSON matching the requested module schema. Keep quotes verbatim to the source.",
    "diagnose": "Return valid JSON diagnostic output matching the schema with concrete causal reasoning.",
}


def default_prompts_path() -> Path:
    override = os.environ.get("ESSAYMIND_PROMPTS_FILE", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".config" / "essaymind" / "prompts.json"


@dataclass(frozen=True)
class PromptVault:
    source: str
    loaded_from_vault: bool
    prompts: dict[str, str]

    def get(self, key: str, default: str = "") -> str:
        if key in self.prompts and self.prompts[key].strip():
            return self.prompts[key]
        return _GENERIC_FALLBACKS.get(key, default)


def load_private_prompts(prompts_path: Path | None = None) -> PromptVault:
    """Load proprietary prompt strings from the outside-repo vault, falling back cleanly if absent."""
    target = prompts_path or default_prompts_path()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cleaned = {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v.strip()}
                if cleaned:
                    return PromptVault(source=str(target), loaded_from_vault=True, prompts=cleaned)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            pass
    return PromptVault(source="generic_fallback", loaded_from_vault=False, prompts=dict(_GENERIC_FALLBACKS))
