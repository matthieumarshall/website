"""Normalisation of imported athlete names."""

import re


def clean_athlete_name(name: str) -> str:
    """Remove a trailing second-claim annotation without changing other names."""
    return re.sub(
        r"\s*\(\s*(?:2\s*c|(?:2nd|second)[ -]+claim)\s*\)\s*$",
        "",
        name.strip(),
        flags=re.IGNORECASE,
    ).strip()
