"""The policy wording and the claims manual, split into numbered sections."""

import re
from functools import cache

from backend.db import DATA_DIR

HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)
FILES = {"wording": "policy_wording.md", "manual": "claims_manual.md"}


@cache
def sections(document: str) -> dict[int, tuple[str, str]]:
    """Return each section's number, title and text for a document."""
    text = (DATA_DIR / FILES[document]).read_text(encoding="utf-8")
    matches = list(HEADING.finditer(text))
    result: dict[int, tuple[str, str]] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result[int(match.group(1))] = (
            match.group(2),
            text[match.start() : end].strip(),
        )
    return result
