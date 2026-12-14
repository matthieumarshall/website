"""One-time upgrade of stored result names using the league's club list."""

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from uuid import uuid4

from duckdb import DuckDBPyConnection as Connection


@dataclass(frozen=True)
class _Club:
    id: int
    name: str
    oxl_code: str | None
    opentrack_code: str | None


def normalise_name(name: str) -> str:
    """Migration 0035's frozen club matching rule."""
    name = name.casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^\w]+", " ", name).split())


def clean_athlete_name(name: str) -> str:
    """Migration 0035's frozen athlete name rule."""
    return re.sub(
        r"\s*\(\s*(?:2\s*c|(?:2nd|second)[ -]+claim)\s*\)\s*$",
        "",
        name.strip(),
        flags=re.IGNORECASE,
    ).strip()


class ClubRegistry:
    """Migration-local snapshot; intentionally independent of application services."""

    def __init__(self, db: Connection) -> None:
        self.clubs = {
            row[0]: _Club(*row)
            for row in db.execute(
                "SELECT id, name, oxl_code, opentrack_code FROM clubs"
            ).fetchall()
        }
        self._names: dict[str, set[int]] = {}
        for club in self.clubs.values():
            for value in (club.name, club.oxl_code, club.opentrack_code):
                if value:
                    self._names.setdefault(normalise_name(value), set()).add(club.id)
        for club_id, name in db.execute(
            "SELECT club_id, name FROM club_aliases"
        ).fetchall():
            if club_id in self.clubs:
                self._names.setdefault(normalise_name(name), set()).add(club_id)

    @classmethod
    def load(cls, db: Connection) -> "ClubRegistry":
        """Load migration inputs."""
        return cls(db)

    def owners(self, name: str) -> set[int]:
        """Find all matching club ids."""
        return set(self._names.get(normalise_name(name), set()))

    def contains_name(self, name: str) -> bool:
        """Check for a registered name."""
        return normalise_name(name) in self._names

    def resolve(self, name: str | None) -> _Club | None:
        """Resolve only an unambiguous club."""
        ids = self.owners(name or "")
        return self.clubs[next(iter(ids))] if len(ids) == 1 else None

    def canonical_name(self, name: str | None) -> str | None:
        """Retain unresolved names."""
        club = self.resolve(name)
        return club.name if club else name


_logger = logging.getLogger(__name__)

# Full name, OXL code, OpenTrack code, known historic names.
_CLUBS = (
    ("Abingdon AC", "Abi", "ABN", ("Abingdon Athletics Club",)),
    ("Alchester Running Club", "Alc", "ALCH", ()),
    ("Banbury Harriers AC", "Ban", "BANBH", ("Banbury Harriers Athletic Club",)),
    (
        "Benson Striders RC",
        "BnS",
        "BENSN",
        ("Benson Striders", "Benson Striders Running Club"),
    ),
    ("Bicester AC", "Bic", "BIC", ("Bicester Athletic Club",)),
    ("Cherwell Runners & Joggers", "Chw", "CHERJ", ()),
    ("Didcot Runners", "Did", "DIDCT", ()),
    ("Eynsham Road Runners", "Eyn", "EYNRR", ("Eynsham Roadrunners",)),
    (
        "Great Milton AC",
        "GtM",
        "GMILT",
        ("Great Milton Athletic Club", "Great Milton Athletics Club"),
    ),
    ("Harwell Harriers", "HwH", "HARWH", ("Harwell Harriers Running Club",)),
    (
        "Headington Road Runners",
        "Hea",
        "HEAD",
        ("Headington RoadRunners", "Headington RR"),
    ),
    ("Highworth Running Club", "Hig", "HIGHW", ("Highworth RC",)),
    ("Hook Norton Harriers", "HkN", "HOOK", ()),
    ("Kidlington RC", "KIDRC", "KIDRC", ("Kidlington Running Club",)),
    ("Newbury AC", "New", "NEWB", ("Newbury Athletic Club",)),
    (
        "Oxford Brookes Running & AC",
        "OxB",
        "OXBRO",
        ("Oxford Brookes Running & Athletic Club", "Oxford Brookes University"),
    ),
    ("Oxford City AC", "OxC", "OXFC", ("Oxford City Athletic Club",)),
    ("Oxford Tri", "OTC", "OXTRI", ("Oxford Tri Club",)),
    ("Radley AC", "Rad", "RAD", ("Radley Athletic Club",)),
    ("Reading AC", "READ", "READ", ("Reading Athletic Club",)),
    ("Swindon Harriers", "SwH", "SWINH", ()),
    ("Swindon Striders", "SwS", "SWINS", ()),
    (
        "Team Kennet Triathlon & AC",
        "TKT",
        "TKTRI",
        ("Team Kennet Athletics & Triathlon Club", "Team Kennet Tri"),
    ),
    ("Thame Runners", "THAMR", "THAMR", ()),
    ("White Horse Harriers", "WHH", "WHH", ("White Horse Harriers AC",)),
    ("Witney Road Runners", "Wit", "WITRR", ("Witney Roadrunners",)),
    ("Woodstock Harriers AC", "Wds", "WOODH", ("Woodstock Harriers",)),
)


def upgrade_clubs(db: Connection) -> None:
    """Update only uniquely identified existing clubs and preserve old aliases."""
    for name, code, track, aliases in _CLUBS:
        registry = ClubRegistry.load(db)
        matches = set().union(
            *(registry.owners(value) for value in (name, code, track, *aliases))
        )
        if len(matches) != 1:
            if matches:
                _logger.warning("Ambiguous canonical club %s: %s", name, matches)
            continue
        club_id = matches.pop()
        club = registry.clubs[club_id]
        owners = registry.owners(code) - {club_id}
        if owners:
            _logger.warning("Club code %s already belongs to another club", code)
            continue
        for alias in (club.name, club.oxl_code, club.opentrack_code, *aliases):
            if (
                alias
                and normalise_name(alias) != normalise_name(name)
                and not registry.contains_name(alias)
            ):
                db.execute(
                    "INSERT INTO club_aliases (club_id, name) VALUES (?, ?)",
                    [club_id, alias],
                )
                registry = ClubRegistry.load(db)
        # Retain primary names and codes before replacing them.
        for alias in (club.name, club.oxl_code, club.opentrack_code):
            if alias and normalise_name(alias) != normalise_name(name):
                exists = db.execute(
                    "SELECT id FROM club_aliases WHERE club_id = ? "
                    "AND lower(name) = lower(?) LIMIT 1",
                    [club_id, alias],
                ).fetchone()
                if exists is None:
                    db.execute(
                        "INSERT INTO club_aliases (club_id, name) VALUES (?, ?)",
                        [club_id, alias],
                    )
        db.execute(
            "UPDATE clubs SET name = ?, oxl_code = ?, opentrack_code = ? WHERE id = ?",
            [name, code, track, club_id],
        )


def _update_people(db: Connection, registry: ClubRegistry) -> None:
    """Normalise stored result and individual-standing names and clubs."""
    for table in ("results", "individual_standings"):
        for row_id, name, club in db.execute(
            f"SELECT id, athlete_name, club FROM {table}"  # noqa: S608  # nosec B608
        ).fetchall():
            db.execute(
                f"UPDATE {table} SET athlete_name = ?, club = ? WHERE id = ?",  # noqa: S608  # nosec B608
                [clean_athlete_name(name), registry.canonical_name(club), row_id],
            )


def _member_name(value: str) -> str:
    """Clean the name before a trailing team score, keeping the score."""
    match = re.match(r"^(.*?)(\s+\([^()]*\))$", value)
    return (
        clean_athlete_name(match.group(1)) + match.group(2)
        if match
        else clean_athlete_name(value)
    )


def _team_identity(
    registry: ClubRegistry, name: str, club: str | None, label: str | None
) -> tuple[str, str | None, str | None]:
    by_club = registry.resolve(club)
    by_name = registry.resolve(name)
    match = re.match(r"^(.*?)\s+([A-Z])$", name)
    suffix = None
    if by_name is None and match:
        by_name = registry.resolve(match.group(1))
        if by_name is not None:
            suffix = match.group(2)
    if by_club is None and club and normalise_name(club) == normalise_name(name):
        by_club = by_name
    if (
        (by_club is not None and by_name is None)
        or (by_club is not None and by_name is not None and by_club.id != by_name.id)
        or (club and by_club is None and by_name is not None)
        or (label and suffix and label != suffix)
    ):
        _logger.warning(
            "Conflicting team identity: team=%r club=%r label=%r", name, club, label
        )
        return name, club, label
    found = by_name or by_club
    if found is None:
        return name, club, label
    label = label or suffix
    return f"{found.name} {label}" if label else found.name, found.name, label


# User-reviewed duplicate groups. Anything else stops the migration for review.
_APPROVED_DUPLICATES = {
    ("2024-2025", "U11B", "Radley AC A", True),
    ("2025-2026", "U11B", "Great Milton AC A", True),
    ("2025-2026", "U13B", "Great Milton AC A", True),
    ("2025-2026", "U13B", "White Horse Harriers A", True),
    ("2025-2026", "U15G", "Great Milton AC A", True),
    ("2026-2027", "Men", "White Horse Harriers A", False),
    ("2026-2027", "U16B", "White Horse Harriers A", False),
    ("2026-2027", "Men", "Kidlington RC A", False),
    ("2026-2027", "Women", "Kidlington RC A", False),
    ("2026-2027", "Men", "Alchester Running Club A", False),
    ("2026-2027", "Women", "Alchester Running Club A", False),
}


def _archive_approved_rows(
    db: Connection, pending: list[tuple[int, str, str, bool, str, int]]
) -> None:
    """Preserve original standings and round rows before standardisation."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS standardise_0035_team_archive AS "
        "SELECT * FROM team_standings WHERE false"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS standardise_0035_round_archive AS "
        "SELECT * FROM team_round_results WHERE false"
    )
    for season_id, category in sorted({(r[0], r[1]) for r in pending if r[3]}):
        db.execute(
            "INSERT INTO standardise_0035_team_archive "
            "SELECT * FROM team_standings WHERE season_id = ? "
            "AND category = ? AND is_imported",
            [season_id, category],
        )
    for season_id in sorted({r[0] for r in pending if not r[3]}):
        db.execute(
            "INSERT INTO standardise_0035_team_archive "
            "SELECT * FROM team_standings WHERE season_id = ? AND NOT is_imported",
            [season_id],
        )
        db.execute(
            "INSERT INTO standardise_0035_round_archive "
            "SELECT tr.* FROM team_round_results tr JOIN fixtures f "
            "ON f.id = tr.fixture_id WHERE f.season_id = ?",
            [season_id],
        )


def _update_teams(db: Connection, registry: ClubRegistry) -> None:  # noqa: C901
    """Normalize unambiguous rows and queue reviewed duplicates for scoring."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS standardise_0035_pending ("
        "season_id INTEGER NOT NULL, category VARCHAR NOT NULL, "
        "team_name VARCHAR NOT NULL, is_imported BOOLEAN NOT NULL, "
        "source_table VARCHAR NOT NULL, source_id INTEGER NOT NULL, "
        "PRIMARY KEY (source_table, source_id))"
    )
    updates = []
    pending = []
    collisions = []
    seasons = dict(db.execute("SELECT id, name FROM seasons").fetchall())
    fixture_seasons = dict(db.execute("SELECT id, season_id FROM fixtures").fetchall())
    for table, group in (
        ("team_standings", "season_id"),
        ("team_round_results", "fixture_id"),
    ):
        extra = (
            ", scoring_members" if table == "team_round_results" else ", is_imported"
        )
        rows = db.execute(
            f"SELECT id, {group}, category, team_name, club, team_label"  # noqa: S608  # nosec B608
            f"{extra} FROM {table}"
        ).fetchall()
        identities = [_team_identity(registry, row[3], row[4], row[5]) for row in rows]
        targets = [
            (row[1], row[2], identity[0])
            for row, identity in zip(rows, identities, strict=True)
        ]
        counts = Counter(targets)
        for row, target, identity in zip(rows, targets, identities, strict=True):
            if counts[target] > 1:
                season_id = (
                    row[1] if table == "team_standings" else fixture_seasons[row[1]]
                )
                imported = bool(row[6]) if table == "team_standings" else False
                approved = (seasons[season_id], row[2], identity[0], imported)
                if approved in _APPROVED_DUPLICATES and counts[target] == 2:  # noqa: PLR2004
                    pending.append(
                        (season_id, row[2], identity[0], imported, table, row[0])
                    )
                else:
                    collisions.append(
                        f"{table} id={row[0]} group={row[1]} category={row[2]!r} "
                        f"original={row[3]!r} target={target[2]!r}"
                    )
            else:
                updates.append((table, row, identity))
    if collisions:
        raise ValueError(
            "Migration 0035 needs a decision on duplicate teams; "
            "no changes committed:\n" + "\n".join(collisions)
        )
    if pending:
        _archive_approved_rows(db, pending)
        db.executemany(
            "INSERT INTO standardise_0035_pending VALUES (?, ?, ?, ?, ?, ?)", pending
        )
    # Free all changed unique team names before assigning final values.
    for table, row, identity in updates:
        if table == "team_round_results" and identity[0] != row[3]:
            db.execute(
                "UPDATE team_round_results SET team_name = ? WHERE id = ?",
                [f"__migration_0035_{uuid4().hex}", row[0]],
            )
    for table, row, identity in updates:
        if table == "team_round_results":
            members = json.loads(row[6])
            db.execute(
                "UPDATE team_round_results SET scoring_members = ? WHERE id = ?",
                [json.dumps([_member_name(member) for member in members]), row[0]],
            )
        db.execute(
            f"UPDATE {table} SET team_name = ?, club = ?, "  # noqa: S608  # nosec B608
            "team_label = ? WHERE id = ?",
            [*identity, row[0]],
        )


def upgrade_results(db: Connection) -> None:
    """Standardise saved text; calculated standings become stale until recalculated."""
    registry = ClubRegistry.load(db)
    _update_teams(db, registry)
    _update_people(db, registry)
    # Invalidate existing calculation records without calling mutable scoring code.
    db.execute("DELETE FROM standings_calculation_state")


def apply(db: Connection, sql: str) -> None:
    """Run migration 0035 inside the migration runner's transaction."""
    before, after = sql.split("-- CLUB_CODE_UPDATE", 1)
    db.execute(before)
    upgrade_clubs(db)
    db.execute(after)
    upgrade_results(db)
