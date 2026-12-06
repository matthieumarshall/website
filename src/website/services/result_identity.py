"""Normalize result names and identify rows consistently across write paths."""

from website.db import Connection
from website.services.club_identity import ClubRegistry
from website.services.name_normalisation import clean_athlete_name


class ResultIdentity:
    """A snapshot of the club registry used for one result-writing operation."""

    def __init__(self, registry: ClubRegistry) -> None:
        self._registry = registry

    @classmethod
    def load(cls, db: Connection) -> "ResultIdentity":
        """Load the registry once for a write operation."""
        return cls(ClubRegistry.load(db))

    def normalise(self, name: str, club: str | None) -> tuple[str, str | None]:
        """Return the stored athlete and club names."""
        club = (club.strip() or None) if club else None
        return clean_athlete_name(name), self._registry.canonical_name(club)

    def key(self, number: int | None, name: str, club: str | None) -> str:
        """Identify an imported row, preferring its race number when present."""
        if number is not None:
            return f"number:{number}"
        name, club = self.normalise(name, club)
        return f"name:{name.casefold()}|{(club or '').casefold()}"

    def normalise_external_key(self, key: str) -> str:
        """Match older name-based keys against the current registry."""
        if key.startswith("name:") and "|" in key:
            name, club = key[5:].split("|", 1)
            return self.key(None, name, club)
        return key
