"""Load versioned prompt files from prompts/<group>/<version>.md."""
from __future__ import annotations

from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# Optional friendly aliases mapped to canonical version filenames
ALIASES: dict[str, dict[str, str]] = {
    "response": {
        "naive": "v1",
        "grounded": "v2",
    },
}


def load_prompt(group: str, version: str) -> str:
    """Return the prompt text for `group` and `version` (or alias).

    Raises KeyError if the prompt file does not exist so callers expecting
    dict-lookup semantics behave identically.
    """
    canonical = ALIASES.get(group, {}).get(version, version)
    path = PROMPTS_DIR / group / f"{canonical}.md"
    if not path.is_file():
        raise KeyError(f"Unknown prompt {group}/{version} (expected {path})")
    return path.read_text(encoding="utf-8").strip()
