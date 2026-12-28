"""Import the documented 2025–26 pyresults team files into an archive database.

Prepare a validated payload locally with ``prepare PYRESULTS_DIR COMPARISON_CSV
OUTPUT_JSON``. The comparison CSV is the independently extracted final-standings
PDF. Apply it with ``apply DATABASE JSON`` while the website is stopped and a
database backup is available. No original source files are modified.
"""

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

FIXTURES = {
    1: (1, "2025-11-02"),
    2: (163, "2025-12-13"),
    3: (164, "2026-01-04"),
    4: (165, "2026-02-01"),
    5: (166, "2026-03-01"),
}
CATEGORIES = {
    "U9B",
    "U9G",
    "U11B",
    "U11G",
    "U13B",
    "U13G",
    "U15B",
    "U15G",
    "U17M",
    "U17W",
    "Men",
    "Women",
}


def prepare(root: Path, comparison: Path, output: Path) -> None:
    published = {}
    with comparison.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = (int(row["Round"]), row["Category"], row["Team as published"])
            if key in published:
                raise ValueError(f"Duplicate published team: {key}")
            published[key] = int(row["Published round score"])

    records = []
    seen = set()
    for round_number, (fixture_id, _) in FIXTURES.items():
        directory = root / "data" / f"r{round_number}" / "teams"
        for category in sorted(CATEGORIES):
            with (directory / f"{category}.csv").open(
                encoding="utf-8-sig", newline=""
            ) as stream:
                for row in csv.DictReader(stream):
                    team = row["Team"].strip()
                    key = (round_number, category, team)
                    score = int(row["Score"])
                    if key in seen or published.get(key) != score:
                        raise ValueError(f"Duplicate or unpublished score: {key}")
                    seen.add(key)
                    match = re.fullmatch(r"(.+) ([A-Z])", team)
                    if not match:
                        raise ValueError(f"Invalid team name: {team}")
                    size = 7 if category == "Men" else 4 if category == "Women" else 3
                    members = [
                        row.get(f"Runner{i}", "").strip() for i in range(1, size + 1)
                    ]
                    members = [member for member in members if member]
                    points = [re.search(r"\((\d+)\)\s*$", member) for member in members]
                    if not members or not all(points):
                        raise ValueError(f"Invalid scoring members: {key}")
                    missing = size - len(members)
                    remainder = score - sum(
                        int(point.group(1)) for point in points if point is not None
                    )
                    if (not missing and remainder) or (
                        missing and (remainder <= 0 or remainder % missing)
                    ):
                        raise ValueError(f"Invalid penalty or score: {key}")
                    if missing:
                        members.extend([f"Penalty ({remainder // missing})"] * missing)
                    records.append(
                        [
                            fixture_id,
                            category,
                            int(row["Pos"]),
                            team,
                            match.group(1),
                            match.group(2),
                            score,
                            members,
                        ]
                    )
    if seen != set(published) or len(records) != 1082:
        raise ValueError(f"Source and published scores differ: {len(records)} rows")
    output.write_text(
        json.dumps(records, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    print(f"Validated {len(records)} team results; {output.stat().st_size} bytes")


def apply(database: Path, payload: Path) -> None:
    import duckdb

    records = json.loads(payload.read_text(encoding="utf-8"))
    if len(records) != 1082:
        raise ValueError("Unexpected payload size")
    counts = Counter(row[0] for row in records)
    if set(counts) != {item[0] for item in FIXTURES.values()}:
        raise ValueError("Unexpected fixture IDs")
    db = duckdb.connect(str(database))
    try:
        db.execute("BEGIN TRANSACTION")
        for fixture_id, date in FIXTURES.values():
            fixture = db.execute(
                "SELECT CAST(f.date AS VARCHAR), s.name, s.is_archived FROM fixtures f JOIN seasons s ON s.id=f.season_id WHERE f.id=?",
                [fixture_id],
            ).fetchone()
            if fixture != (date, "2025-2026", True):
                raise ValueError(
                    f"Fixture does not match archived season: {fixture_id} {fixture}"
                )
        existing_row = db.execute(
            "SELECT count(*) FROM team_round_results WHERE fixture_id IN (1, 163, 164, 165, 166)"
        ).fetchone()
        if existing_row is None:
            raise ValueError("Could not check existing team results")
        existing = existing_row[0]
        if existing:
            raise ValueError(f"Fixture team results already exist: {existing}")
        db.executemany(
            "INSERT INTO team_round_results (fixture_id, category, position, team_name, club, team_label, score, scoring_members, is_imported) VALUES (?, ?, ?, ?, ?, ?, ?, ?, true)",
            [row[:7] + [json.dumps(row[7], ensure_ascii=False)] for row in records],
        )
        inserted = db.execute(
            "SELECT fixture_id, count(*) FROM team_round_results WHERE fixture_id IN (1, 163, 164, 165, 166) GROUP BY fixture_id"
        ).fetchall()
        if dict(inserted) != counts:
            raise ValueError("Inserted counts do not match payload")
        db.execute("COMMIT")
        print(f"Imported {len(records)} rows: {dict(sorted(counts.items()))}")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "prepare":
        prepare(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    elif len(sys.argv) == 4 and sys.argv[1] == "apply":
        apply(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(__doc__)
