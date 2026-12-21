"""Normalisation of imported athlete names."""

import re
import unicodedata


def clean_athlete_name(name: str) -> str:
    """Clean annotations and correct known athlete name transcription errors."""
    name = re.sub(
        r"\s*\(\s*(?:2\s*c|(?:2nd|second)[ -]+claim)\s*\)\s*$",
        "",
        name.strip(),
        flags=re.IGNORECASE,
    ).strip()
    if unicodedata.normalize("NFC", name).casefold() in {
        "victoria b÷deker",
        "victoria b�deker",
        "victoria bödeker",
        "victoria bodeker",
    }:
        return "Victoria Bodeker"
    return name
