"""One-time upgrade of stored result names using the league's club list."""

import json
import logging
import re
from collections import Counter

from website.db import Connection
from website.services.club_identity import (
    ClubRegistry,
    canonical_team_name,
    normalise_name,
)
from website.services.name_normalisation import clean_athlete_name

_logger = logging.getLogger(__name__)

# Full name, OXL code, OpenTrack code, known historic names.
_CLUBS = (
    ("Abingdon AC", "Abi", "ABN", ("Abingdon Athletics Club",)),
    ("Alchester Running Club", "Alc", "ALCH", ()),
    ("Banbury Harriers AC", "Ban", "BANBH", ("Banbury Harriers Athletic Club",)),
    ("Benson Striders Running Club", "BnS", "BENSN", ("Benson Striders",)),
    ("Bicester AC", "Bic", "BIC", ("Bicester Athletic Club",)),
    ("Cherwell Runners & Joggers", "Chw", "CHERJ", ()),
    ("Didcot Runners", "Did", "DIDCT", ()),
    ("Eynsham Roadrunners", "Eyn", "EYNRR", ("Eynsham Road Runners",)),
    ("Great Milton AC", "GtM", "GMILT", ("Great Milton Athletic Club",)),
    ("Harwell Harriers Running Club", "HwH", "HARWH", ("Harwell Harriers",)),
    (
        "Headington RoadRunners",
        "Hea",
        "HEAD",
        ("Headington Road Runners", "Headington RR"),
    ),
    ("Highworth Running Club", "Hig", "HIGHW", ("Highworth RC",)),
    ("Hook Norton Harriers", "HkN", "HOOK", ()),
    ("Kidlington RC", "KIDRC", "KIDRC", ("Kidlington Running Club",)),
    ("Newbury AC", "New", "NEWB", ("Newbury Athletic Club",)),
    (
        "Oxford Brookes Running & Athletic Club",
        "OxB",
        "OXBRO",
        ("Oxford Brookes University",),
    ),
    ("Oxford City AC", "OxC", "OXFC", ("Oxford City Athletic Club",)),
    ("Oxford Tri Club", "OTC", "OXTRI", ()),
    ("Radley AC", "Rad", "RAD", ("Radley Athletic Club",)),
    ("Reading AC", "READ", "READ", ("Reading Athletic Club",)),
    ("Swindon Harriers", "SwH", "SWINH", ()),
    ("Swindon Striders", "SwS", "SWINS", ()),
    (
        "Team Kennet Athletics & Triathlon Club",
        "TKT",
        "TKTRI",
        ("Team Kennet Triathlon & AC", "Team Kennet Tri"),
    ),
    ("Thame Runners", "THAMR", "THAMR", ()),
    ("White Horse Harriers AC", "WHH", "WHH", ("White Horse Harriers",)),
    ("Witney Roadrunners", "Wit", "WITRR", ("Witney Road Runners",)),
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


def _update_teams(db: Connection, registry: ClubRegistry) -> set[int]:
    """Update unique team labels; retain and report collisions for staff review."""
    blocked: set[int] = set()
    for table, group in (
        ("team_standings", "season_id"),
        ("team_round_results", "fixture_id"),
    ):
        extra = ", scoring_members" if table == "team_round_results" else ""
        rows = db.execute(
            f"SELECT id, {group}, category, team_name, club, team_label"  # noqa: S608  # nosec B608
            f"{extra} FROM {table}"
        ).fetchall()
        identities = [
            canonical_team_name(registry, row[3], row[4], row[5]) for row in rows
        ]
        targets = [
            (row[1], row[2], identity[0])
            for row, identity in zip(rows, identities, strict=True)
        ]
        counts = Counter(targets)
        originals = {(row[1], row[2], row[3]): row[0] for row in rows}
        for row, target, identity in zip(rows, targets, identities, strict=True):
            if table == "team_round_results":
                members = json.loads(row[6])
                db.execute(
                    "UPDATE team_round_results SET scoring_members = ? WHERE id = ?",
                    [json.dumps([_member_name(member) for member in members]), row[0]],
                )
            if counts[target] > 1 or originals.get(target, row[0]) != row[0]:
                _logger.warning("Team name collision in %s: %s", table, target)
                if table == "team_standings":
                    blocked.add(row[1])
                else:
                    season = db.execute(
                        "SELECT season_id FROM fixtures WHERE id = ?", [row[1]]
                    ).fetchone()
                    if season:
                        blocked.add(season[0])
                continue
            db.execute(
                f"UPDATE {table} SET team_name = ?, club = ?, "  # noqa: S608  # nosec B608
                "team_label = ? WHERE id = ?",
                [*identity, row[0]],
            )
    return blocked


def upgrade_results(db: Connection) -> None:
    """Apply canonical values and refresh calculated seasons transactionally."""
    from website.services.standings_calculator import (  # noqa: PLC0415
        recalculate_standings,
    )

    registry = ClubRegistry.load(db)
    _update_people(db, registry)
    blocked = _update_teams(db, registry)
    seasons = db.execute(
        "SELECT season_id FROM individual_standings WHERE NOT is_imported "
        "UNION SELECT season_id FROM team_standings WHERE NOT is_imported"
    ).fetchall()
    for (season_id,) in seasons:
        if season_id not in blocked:
            recalculate_standings(db, season_id, in_transaction=True)
