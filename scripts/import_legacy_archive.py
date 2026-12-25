"""Inventory and safely apply the original OXL website competition archive."""

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import duckdb
from _legacy_archive_models import Document, Inventory, Round, Season
from _migration_helpers import venue_name_from_filename

from website.db import run_migrations, transaction
from website.services.archive import pack, read_stored, stored_file
from website.services.compression import shrink_document
from website.services.name_normalisation import clean_athlete_name

ROUND_PDF = re.compile(r"(\d{8})-Rnd(\d+)[-_](.+?)(?:-min)?\.pdf", re.I)
SEASON = re.compile(r"(?:19|20)\d{2}-(?:19|20)\d{2}")
SCORES = "fixture_scores"
CAP = 100 * 1024 * 1024
PLACEHOLDER_VENUES = {"", "imported venue", "tbc", "tbd", "unknown"}

# The dated round files are authoritative for these fields unless a review provides
# better source evidence.  Keep the original spelling of established venue names.
VENUES = {
    "Ascott-under-Wychwood": "Ascott-under-Wychwood",
    "StoweSchool": "Stowe School",
}


def source_path(root: Path, source: str) -> Path:
    path = (root / source).resolve()
    if (
        not path.is_relative_to(root)
        or not path.is_file()
        or path.suffix.lower() != ".pdf"
    ):
        raise ValueError(f"Invalid source PDF: {source}")
    return path


def inventory(root: Path) -> Inventory:
    """Discover official dated packets and known standalone final publications."""
    from _legacy_archive_parsers import transcribe_known_sources

    seasons: dict[str, Season] = {}
    notes = []
    results = root / "files" / "results"
    for path in sorted(results.rglob("*.pdf")):
        name = path.parent.name
        match = ROUND_PDF.fullmatch(path.name)
        if not SEASON.fullmatch(name) or not match:
            continue
        raw_date, raw_number, venue = match.groups()
        date = datetime.strptime(raw_date, "%Y%m%d").date()
        if date.year not in (int(name[:4]), int(name[5:])):
            notes.append(f"Date outside season: {path.name}")
            continue
        number = int(raw_number)
        season = seasons.setdefault(name, Season(name=name))
        if any(round_.number == number for round_ in season.rounds):
            notes.append(f"Duplicate round: {name} round {number}: {path.name}")
            continue
        source = path.relative_to(root).as_posix()
        season.rounds.append(
            Round(
                source=source,
                number=number,
                date=date.isoformat(),
                venue=VENUES.get(venue, venue_name_from_filename(venue)),
            )
        )
        season.documents.append(
            Document(
                source=source, round=number, title=f"Round {number} published results"
            )
        )
    transcribe_known_sources(root, seasons, notes)
    for season in seasons.values():
        season.rounds.sort(key=lambda item: item.number)
    return Inventory(
        seasons=sorted(seasons.values(), key=lambda item: item.name), review_notes=notes
    )


def insert(db, sql, args):
    return db.execute(sql + " RETURNING id", args).fetchone()[0]


def remembered(db, key):
    row = db.execute(
        "SELECT record_id FROM legacy_import_records WHERE source_key = ?", [key]
    ).fetchone()
    return row[0] if row else None


def remember(db, key, record_id):
    db.execute("INSERT INTO legacy_import_records VALUES (?, ?)", [key, record_id])


def record_key(season, kind, *identity):
    return json.dumps(
        [season, kind, *identity], ensure_ascii=False, separators=(",", ":")
    )


class Import:
    """Apply one validated manifest to a private, checkpointable database copy."""

    def __init__(self, db, root, upload_root, staging, notes):
        self.db = db
        self.root = root
        self.upload_root = upload_root
        self.staging = staging
        self.notes = notes
        self.counts = Counter()
        self.pending = {}

    def add(self, key, table, columns, values):
        existing = remembered(self.db, key)
        if existing is not None:
            return existing
        placeholders = ", ".join("?" for _ in columns)
        row_id = insert(
            self.db,
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
            values,
        )
        remember(self.db, key, row_id)
        self.counts[table] += 1
        return row_id

    def season(self, season):
        if (
            not SEASON.fullmatch(season.name)
            or int(season.name[5:]) != int(season.name[:4]) + 1
        ):
            raise ValueError(f"Invalid archive season: {season.name}")
        key = record_key(season.name, "season")
        season_id = remembered(self.db, key)
        if season_id is None:
            row = self.db.execute(
                "SELECT id FROM seasons WHERE name = ?", [season.name]
            ).fetchone()
            season_id = (
                row[0]
                if row
                else insert(
                    self.db,
                    "INSERT INTO seasons (name, is_archived) VALUES (?, true)",
                    [season.name],
                )
            )
            if row:
                self.db.execute(
                    "UPDATE seasons SET is_archived = true WHERE id = ?", [season_id]
                )
                self.counts["seasons_marked_archived"] += 1
            else:
                self.counts["seasons"] += 1
            remember(self.db, key, season_id)
        self.reconcile_numbering(season_id, season)
        fixtures = {}
        for round_ in season.rounds:
            fixture_id = self.round(season_id, season.name, round_)
            if fixture_id is not None:
                fixtures[round_.number] = fixture_id
        for standing in season.standings:
            self.standing(season, season_id, fixtures, standing)
        for winner in season.winners:
            self.winner(season, season_id, winner)
        for result in season.results:
            if result.round in fixtures:
                self.result(season, fixtures[result.round], result)
        for result in season.team_results:
            if result.round in fixtures:
                self.team_result(season, fixtures[result.round], result)
        for document in season.documents:
            if document.round is None or document.round in fixtures:
                self.document(season, season_id, fixtures.get(document.round), document)

    def reconcile_numbering(self, season_id, season):
        """Correct old date-order numbering only when the title verifies the round."""
        rows = self.db.execute(
            "SELECT id, round_number, date, title FROM fixtures WHERE season_id = ?",
            [season_id],
        ).fetchall()
        occupied = {
            number: fixture_id
            for fixture_id, number, _, _ in rows
            if number is not None
        }
        changes = {}
        for round_ in season.rounds:
            key = record_key(season.name, "round", round_.number)
            if remembered(self.db, key) is not None:
                continue
            date = datetime.fromisoformat(round_.date).date()
            matches = [
                fixture_id
                for fixture_id, number, stored_date, title in rows
                if stored_date == date
                and number != round_.number
                and title.strip().casefold() == f"round {round_.number}"
            ]
            if len(matches) == 1:
                changes[matches[0]] = round_.number
        while conflicts := [
            fixture_id
            for fixture_id, number in changes.items()
            if number in occupied and occupied[number] not in changes
        ]:
            for fixture_id in conflicts:
                del changes[fixture_id]
        # Release previous numbers before claiming the published numbers.
        for fixture_id in changes:
            self.db.execute(
                "UPDATE fixtures SET round_number = NULL WHERE id = ?", [fixture_id]
            )
        for fixture_id, number in changes.items():
            self.db.execute(
                "UPDATE fixtures SET round_number = ? WHERE id = ?",
                [number, fixture_id],
            )
        if changes:
            self.counts["round_numbers_corrected"] += len(changes)

    def round(self, season_id, season, round_):
        key = record_key(season, "round", round_.number)
        fixture_id = remembered(self.db, key)
        if fixture_id is not None:
            return fixture_id
        date = datetime.fromisoformat(round_.date).date()
        rows = self.db.execute(
            "SELECT id, round_number, date, location_name, address, title FROM fixtures"
            " WHERE season_id = ? AND (date = ? OR round_number = ?) ORDER BY id",
            [season_id, date, round_.number],
        ).fetchall()
        same_date = [row for row in rows if row[2] == date]
        occupied = [row for row in rows if row[1] == round_.number]
        if round_.expected_placeholder_date and not same_date and len(occupied) == 1:
            fixture_id, _, previous_date, venue, address, title = occupied[0]
            if (
                previous_date.isoformat() == round_.expected_placeholder_date
                and venue.strip().casefold() == "imported venue"
                and not address.strip()
                and title.strip().casefold() == f"round {round_.number}"
            ):
                self.db.execute(
                    "UPDATE fixtures SET date = ?, location_name = ?, address = ?"
                    " WHERE id = ?",
                    [date, round_.venue, round_.address, fixture_id],
                )
                self.counts["fixture_dates_corrected"] += 1
                self.counts["fixture_venues_filled"] += 1
                remember(self.db, key, fixture_id)
                return fixture_id
        if len(same_date) == 1 and (not occupied or occupied[0] == same_date[0]):
            fixture_id, old_number, _, venue, address, title = same_date[0]
            if (
                old_number != round_.number
                and title.strip().casefold() == f"round {round_.number}"
            ):
                self.db.execute(
                    "UPDATE fixtures SET round_number = ? WHERE id = ?",
                    [round_.number, fixture_id],
                )
                self.counts["round_numbers_corrected"] += 1
            elif old_number is not None and old_number != round_.number:
                self.notes.append(
                    f"{season} round {round_.number}: stored round {old_number} on {date}"
                )
                return None
            placeholder_venue = venue.strip().casefold() in PLACEHOLDER_VENUES
            self.db.execute(
                "UPDATE fixtures SET location_name = ?, address = ?, round_number = COALESCE(round_number, ?) WHERE id = ?",
                [
                    round_.venue if placeholder_venue else venue,
                    address or round_.address,
                    round_.number,
                    fixture_id,
                ],
            )
            if placeholder_venue:
                self.counts["fixture_venues_filled"] += 1
            if not placeholder_venue and re.sub(r"\W", "", venue.casefold()) != re.sub(
                r"\W", "", round_.venue.casefold()
            ):
                self.notes.append(
                    f"{season} round {round_.number}: kept stored venue {venue!r}; archive says {round_.venue!r}"
                )
            remember(self.db, key, fixture_id)
            return fixture_id
        if rows:
            self.notes.append(
                f"{season} round {round_.number}: conflicting stored date or round"
            )
            return None
        fixture_id = insert(
            self.db,
            "INSERT INTO fixtures (season_id, round_number, title, date, location_name, address, details)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                season_id,
                round_.number,
                f"Round {round_.number}",
                date,
                round_.venue,
                round_.address,
                "<p>Published schedule. No result packet was found for this round.</p>"
                if round_.schedule_only
                else "",
            ],
        )
        self.counts["fixtures"] += 1
        remember(self.db, key, fixture_id)
        return fixture_id

    def standing(self, season, season_id, fixtures, row):
        # Preserve the source spelling in the manifest key across importer versions.
        key = record_key(season.name, row.kind, row.category, row.name, row.club)
        athlete = clean_athlete_name(row.name) if row.kind == "individual" else row.name
        table = "team_standings" if row.kind == "team" else "individual_standings"
        name = "team_name" if row.kind == "team" else "athlete_name"
        columns = [
            "season_id",
            "category",
            name,
            "position",
            "total_score",
            "club",
            "rounds_competed",
            SCORES,
            "is_imported",
        ]
        scores = {f"r{n}": score for n, score in row.fixture_scores.items()}
        values = [
            season_id,
            row.category,
            athlete,
            row.position,
            row.score,
            row.club,
            row.rounds_competed,
            json.dumps(scores, separators=(",", ":")),
            True,
        ]
        if row.kind == "team":
            columns.append("team_label")
            values.append(row.team_label)
        existing = self.db.execute(
            f"SELECT id, position, total_score FROM {table}"
            f" WHERE season_id = ? AND category = ? AND lower({name}) = lower(?) AND is_imported",
            [season_id, row.category, athlete],
        ).fetchall()
        if existing and remembered(self.db, key) is None:
            if len(existing) == 1 and existing[0][1:] == (row.position, row.score):
                remember(self.db, key, existing[0][0])
            else:
                self.notes.append(f"Existing standings conflict with {key}")
            return
        self.add(key, table, columns, values)

    def winner(self, season, season_id, row):
        key = record_key(season.name, "winner", row.kind, row.category, row.name)
        winner_name = (
            clean_athlete_name(row.name) if row.kind == "individual" else row.name
        )
        table, name = (
            ("team_standings", "team_name")
            if row.kind == "team"
            else ("individual_standings", "athlete_name")
        )
        if self.db.execute(
            f"SELECT 1 FROM {table} WHERE season_id = ? AND position = 1 AND is_imported"
            f" AND category = ? AND lower({name}) = lower(?)",
            [season_id, row.category, winner_name],
        ).fetchone():
            return
        if self.db.execute(
            "SELECT 1 FROM winner_overrides WHERE season_id = ? AND winner_type = ? AND category = ?"
            " AND (mode = 'replace' OR lower(winner_name) = lower(?))",
            [season_id, row.kind, row.category, winner_name],
        ).fetchone():
            return
        self.add(
            key,
            "winner_overrides",
            [
                "season_id",
                "winner_type",
                "category",
                "winner_name",
                "club",
                "total_score",
                "mode",
            ],
            [
                season_id,
                row.kind,
                row.category,
                winner_name,
                row.club,
                row.score,
                "supplement",
            ],
        )

    def result(self, season, fixture_id, row):
        key = record_key(
            season.name,
            "result",
            row.round,
            row.race,
            row.name,
            row.club,
            row.race_number,
        )
        if remembered(self.db, key) is not None:
            return
        found = self.db.execute(
            "SELECT id FROM races WHERE fixture_id = ? AND lower(name) = lower(?)",
            [fixture_id, row.race],
        ).fetchall()
        if len(found) > 1:
            self.notes.append(
                f"{season.name} round {row.round}: ambiguous race {row.race}"
            )
            return
        race_id = (
            found[0][0]
            if found
            else insert(
                self.db,
                "INSERT INTO races (fixture_id, name) VALUES (?, ?)",
                [fixture_id, row.race],
            )
        )
        columns = [
            "race_id",
            "athlete_name",
            "position",
            "club",
            "time",
            "category",
            "gender",
            "race_number",
            "category_position",
            "gender_position",
            "source",
            "is_locked",
        ]
        values = [
            race_id,
            row.name,
            row.position,
            row.club,
            row.time,
            row.category,
            row.gender,
            row.race_number,
            row.category_position,
            row.gender_position,
            "legacy_archive",
            True,
        ]
        if (
            remembered(self.db, key) is None
            and self.db.execute(
                "SELECT 1 FROM results WHERE race_id = ? AND (lower(athlete_name) = lower(?)"
                " OR (race_number = ? AND is_locked))",
                [race_id, row.name, row.race_number],
            ).fetchone()
        ):
            self.notes.append(f"Preserved existing result: {key}")
            return
        self.add(key, "results", columns, values)

    def team_result(self, season, fixture_id, row):
        key = record_key(season.name, "team result", row.round, row.category, row.name)
        if remembered(self.db, key) is not None:
            return
        existing = self.db.execute(
            "SELECT id, is_imported FROM team_round_results"
            " WHERE fixture_id = ? AND category = ? AND team_name = ?",
            [fixture_id, row.category, row.name],
        ).fetchone()
        if existing:
            result_id, imported = existing
            if imported:
                self.notes.append(f"Existing team result requires review: {key}")
                return
            self.db.execute(
                "UPDATE team_round_results SET position = ?, score = ?, club = ?,"
                " team_label = ?, scoring_members = ?, is_imported = true WHERE id = ?",
                [
                    row.position,
                    row.score,
                    row.club,
                    row.team_label,
                    json.dumps(row.scoring_members),
                    result_id,
                ],
            )
            remember(self.db, key, result_id)
            self.counts["team_round_results_verified"] += 1
            return
        self.add(
            key,
            "team_round_results",
            [
                "fixture_id",
                "category",
                "team_name",
                "position",
                "score",
                "club",
                "team_label",
                "scoring_members",
                "is_imported",
            ],
            [
                fixture_id,
                row.category,
                row.name,
                row.position,
                row.score,
                row.club,
                row.team_label,
                json.dumps(row.scoring_members),
                True,
            ],
        )

    def document(self, season, season_id, fixture_id, document):
        key = record_key(season.name, "document", document.round, document.source)
        if remembered(self.db, key) is not None:
            return
        source = source_path(self.root, document.source)
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        logical = f"results/legacy/{digest}.pdf"
        # The old importer recorded the original basename under this round ID.
        # The file may since have been rewritten losslessly and gzipped.
        current = self.db.execute(
            "SELECT source_pdf FROM fixtures WHERE id = ?", [fixture_id]
        ).fetchone()
        if current and current[0]:
            path = (self.upload_root / current[0]).resolve()
            if path.is_relative_to(self.upload_root) and stored_file(path):
                existing = read_stored(path)
                legacy_location = f"results/{fixture_id}/{source.name}"
                if existing == data or (
                    current[0] == legacy_location and existing.startswith(b"%PDF-")
                ):
                    logical = current[0]
                    self.counts["existing_pdfs_reused"] += 1
        if logical not in self.pending and not stored_file(self.upload_root / logical):
            shrunk = shrink_document(data, ".pdf")
            packed = pack(shrunk)
            relative = logical + ".gz" if packed is not None else logical
            staged = self.staging / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(shrunk if packed is None else packed)
            self.pending[logical] = relative, staged
        self.add(
            key,
            "legacy_archive_documents",
            ["season_id", "fixture_id", "title", "filename", "staff_only"],
            [season_id, fixture_id, document.title, logical, document.staff_only],
        )


def apply(args, manifest):
    database, uploads, root = (
        args.database.resolve(),
        args.uploads.resolve(),
        args.source.resolve(),
    )
    if database.is_relative_to(root) or uploads.is_relative_to(root):
        raise ValueError(
            "Database and upload paths must be outside the original archive"
        )
    if args.apply and not manifest.reviewed:
        raise ValueError("Review the manifest and set reviewed=true before applying it")
    if database.with_suffix(database.suffix + ".wal").exists():
        raise ValueError(
            "A DuckDB WAL is present. Stop the website and checkpoint a healthy database first."
        )
    if not database.is_file():
        raise ValueError("Provide an existing checkpointed database")
    if args.apply:
        # A running DuckDB writer owns a file lock even before it creates a WAL.
        with duckdb.connect(str(database), read_only=True):
            pass
    stat = database.stat()
    sources = {
        record.source
        for season in manifest.seasons
        for record in [
            *season.rounds,
            *season.standings,
            *season.winners,
            *season.results,
            *season.team_results,
            *season.documents,
        ]
    }
    for source in sorted(sources):
        source_path(root, source)
    # The source database remains untouched until the stage passes the hard size check.
    with tempfile.TemporaryDirectory(
        prefix="legacy-import-", dir=database.parent
    ) as temp:
        staging = Path(temp)
        candidate = staging / database.name
        shutil.copy2(database, candidate)
        report = list(manifest.review_notes)
        with duckdb.connect(str(candidate)) as db:
            run_migrations(db)
            db.execute(
                "INSERT INTO legacy_archive_budget VALUES (1, ?) ON CONFLICT DO NOTHING",
                [stat.st_size],
            )
            budget = db.execute(
                "SELECT database_bytes FROM legacy_archive_budget WHERE id = 1"
            ).fetchone()
            if budget is None:
                raise RuntimeError("Archive storage baseline was not recorded")
            baseline = budget[0]
            runner = Import(db, root, uploads, staging, report)
            with transaction(db):
                for season in manifest.seasons:
                    runner.season(season)
                if (
                    runner.counts["fixtures"]
                    or runner.counts["round_numbers_corrected"]
                ):
                    db.execute("DELETE FROM fixture_round_slots")
                    db.execute(
                        "INSERT INTO fixture_round_slots SELECT season_id, round_number, id"
                        " FROM fixtures WHERE round_number IS NOT NULL"
                    )
            db.execute("CHECKPOINT")
        growth = candidate.stat().st_size - stat.st_size
        documents = sum(file.stat().st_size for _, file in runner.pending.values())
        retained = sum(
            file.stat().st_size
            for file in (uploads / "results" / "legacy").glob("*.pdf*")
            if file.is_file()
        )
        cumulative = max(0, candidate.stat().st_size - baseline) + retained + documents
        eligible = cumulative <= CAP
        print(
            json.dumps(
                {
                    "changes": runner.counts,
                    "database_growth": growth,
                    "new_pdf_bytes": documents,
                    "total_growth": growth + documents,
                    "archive_growth_to_date": cumulative,
                    "cap_bytes": CAP,
                    "within_cap": eligible,
                    "review": report,
                },
                indent=2,
                ensure_ascii=True,
            )
        )
        if not args.apply:
            return
        if not eligible:
            raise ValueError("Archive exceeds the permanent 100 MiB storage cap")
        current = database.stat()
        if database.with_suffix(database.suffix + ".wal").exists() or (
            current.st_mtime_ns,
            current.st_size,
        ) != (stat.st_mtime_ns, stat.st_size):
            raise ValueError(
                "Database changed during import. Apply while the website is stopped."
            )
        installed = []
        try:
            with duckdb.connect(str(database), read_only=True):
                pass
            for relative, staged in runner.pending.values():
                target = (uploads / relative).resolve()
                if not target.is_relative_to(uploads):
                    raise ValueError(f"Upload path escapes upload root: {relative}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as file:
                    installed.append(target)
                    file.write(staged.read_bytes())
            candidate.replace(database)
        except BaseException:
            for target in installed:
                target.unlink(missing_ok=True)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/original_website"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--database", type=Path, default=Path("data/app.duckdb"))
    parser.add_argument("--uploads", type=Path, default=Path("data/uploads"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--prepare", action="store_true", help="Write an unreviewed archive manifest"
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Install a reviewed archive on a stopped site",
    )
    args = parser.parse_args()
    if not args.prepare:
        apply(
            args,
            Inventory.model_validate_json(args.manifest.read_text(encoding="utf-8")),
        )
        return
    if args.manifest.resolve().is_relative_to(args.source.resolve()):
        parser.error("Write the manifest outside the original archive")
    manifest = inventory(args.source.resolve())
    with args.manifest.open("x", encoding="utf-8") as file:
        file.write(manifest.model_dump_json(indent=2) + "\n")


if __name__ == "__main__":
    main()
