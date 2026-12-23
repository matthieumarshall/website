"""Extract records from positively identified legacy publication layouts."""

import re
from collections import Counter

import pdfplumber
import pypdfium2
from _legacy_archive_models import (
    Document,
    RaceResult,
    Round,
    Season,
    Standing,
    TeamResult,
    Winner,
)
from _migration_helpers import normalise_category_heading

POS = re.compile(r"^[1-9]\d*$")
NUMBER = re.compile(r"^-?\d+$")
SEASON_BOOK = re.compile(r"(\d{4})-(\d{2})_OXL\.pdf")
INDIVIDUAL_2023 = re.compile(r"(\d+) (.+?), (.+?) \(\d+\) (-?\d+) (\d+) (?:-|-?\d+)")
TEAM_CODE = re.compile(r"([A-Z0-9]+)-([A-Z])")
PRIZE = re.compile(r"1 ([^,]+), (.+?) (.+?) \([^)]*\) (\d+)$")
KNOWN_FINALS = {
    "2019_52_ind.pdf": ("2019-2020", "Published final individual standings"),
    "2019_52_teams.pdf": ("2019-2020", "Published final team standings"),
    "2019_52_prizes.pdf": ("2019-2020", "Published season prize winners"),
    "2021_55.pdf": ("2021-2022", "Final round and published season standings"),
    "2022_53-min.pdf": ("2022-2023", "Final round and published season standings"),
    "OXL 23-24 Individual Standings R5.pdf": (
        "2023-2024",
        "Published final individual standings",
    ),
    "OXL 23-24 Team Standings R5.pdf": ("2023-2024", "Published final team standings"),
    "2024-25_OXL_Standings_After_R5.pdf": ("2024-2025", "Published final standings"),
    "2025-26_OXL_Standings_After_R5.pdf": ("2025-2026", "Published final standings"),
}


# Date and round are both printed on page 1 of these official course notices.
COURSE_ROUNDS = (
    (
        "2021-2022",
        3,
        "2022-01-09",
        "Shotover Park",
        "horspath/2022_shotoverpark_xcCourses-R01-min.pdf",
    ),
    (
        "2023-2024",
        1,
        "2023-11-05",
        "Cornbury Park",
        "cornbury/2023_cornbury_xcCourses.pdf",
    ),
    (
        "2024-2025",
        1,
        "2024-11-03",
        "Cornbury Estate",
        "cornbury/2024_cornbury_xcCourses.pdf",
    ),
    (
        "2025-2026",
        1,
        "2025-11-02",
        "Cornbury Estate",
        "cornbury/2025_cornbury_xcCourses.pdf",
    ),
)

# The published course notice identifies Round 1 and its date. The initial
# fixture import used 15 October and the generic venue label for this round.
REVIEWED_PLACEHOLDER_DATES = {("2023-2024", 1): "2023-10-15"}


def transcribe_known_sources(root, seasons, notes):
    """Use known final editions and retain a source for incomplete transcription."""
    for name, number, date, location, course in COURSE_ROUNDS:
        source = f"files/courses/{course}"
        if not (root / source).is_file():
            continue
        season = seasons.setdefault(name, Season(name=name))
        if not any(item.number == number for item in season.rounds):
            season.rounds.append(
                Round(
                    source=source,
                    page=1,
                    number=number,
                    date=date,
                    venue=location,
                    schedule_only=True,
                    expected_placeholder_date=REVIEWED_PLACEHOLDER_DATES.get(
                        (name, number)
                    ),
                )
            )
    for path in sorted((root / "files" / "results").rglob("*.pdf")):
        source = path.relative_to(root).as_posix()
        book = SEASON_BOOK.fullmatch(path.name)
        if path.name in KNOWN_FINALS:
            name, title = KNOWN_FINALS[path.name]
        elif book:
            name, title = (
                f"{book[1]}-{int(book[1]) + 1}",
                "Published season results and standings",
            )
        else:
            continue
        season = seasons.setdefault(name, Season(name=name))
        incomplete = True
        if book:
            final_rows, race_results, team_results = season_book(path, source)
            season.standings.extend(final_rows)
            season.results.extend(race_results)
            season.team_results.extend(team_results)
        elif name == "2023-2024":
            rows, incomplete = side_by_side(
                path, source, team="Team Standings" in path.name
            )
            season.standings.extend(rows)
        elif name in ("2024-2025", "2025-2026"):
            rows, incomplete = single_table(path, source)
            season.standings.extend(rows)
        elif path.name in (
            "2019_52_ind.pdf",
            "2019_52_teams.pdf",
            "2021_55.pdf",
            "2022_53-min.pdf",
        ):
            rows, incomplete = oxl_round_five_standings(path, source)
            season.standings.extend(rows)
            # Combined race packets retain other content even when the standings parse cleanly.
            incomplete = incomplete or path.name in ("2021_55.pdf", "2022_53-min.pdf")
        elif path.name == "2019_52_prizes.pdf":
            season.winners.extend(prize_winners(path, source))
        if incomplete:
            season.documents.append(Document(source=source, title=title))
            notes.append(
                f"{name}: source retained for incomplete native coverage: {path.name}"
            )


def word_lines(page):
    """Group words by printed text baseline with minor font differences allowed."""
    words = sorted(page.extract_words(y_tolerance=2), key=lambda word: word["top"])
    line = []
    for word in words:
        if line and word["top"] - line[0]["top"] > 2.5:
            yield sorted(line, key=lambda value: value["x0"])
            line = []
        line.append(word)
    if line:
        yield sorted(line, key=lambda value: value["x0"])


def side_by_side(path, source, *, team):
    output = []
    incomplete = False
    categories = ["", ""]
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages, start=1):
            lines = list(word_lines(page))
            boundary = page.width / 2
            previous = ["", ""]
            for line in lines:
                halves = [
                    [
                        word["text"]
                        for word in line
                        if (word["x0"] >= boundary) == bool(side)
                    ]
                    for side in range(2)
                ]
                for side, tokens in enumerate(halves):
                    if not tokens:
                        continue
                    text = " ".join(tokens)
                    if text.startswith("POS "):
                        categories[side] = previous[side]
                        if not categories[side]:
                            incomplete = True
                    elif POS.fullmatch(tokens[0]) and categories[side]:
                        row = standings_2023(
                            tokens, categories[side], team, source, index
                        )
                        if row is not None:
                            output.append(row)
                        else:
                            incomplete = True
                    elif not text.startswith("OXL "):
                        previous[side] = text
    return output, incomplete or not output


def standings_2023(tokens, category, team, source, page):
    if not team:
        row = INDIVIDUAL_2023.fullmatch(" ".join(tokens))
        if row:
            position, name, club, score, rounds = row.groups()
            return Standing(
                source=source,
                page=page,
                kind="individual",
                category=category,
                name=name,
                club=club,
                position=int(position),
                score=int(score),
                rounds_competed=int(rounds),
            )
        return None
    if (
        len(tokens) != 8
        or not TEAM_CODE.fullmatch(tokens[1])
        or not all(NUMBER.fullmatch(t) for t in tokens[2:])
    ):
        return None
    position, team_name, *scores, total = tokens
    club, label = team_name.rsplit("-", 1)
    return Standing(
        source=source,
        page=page,
        kind="team",
        category=category,
        name=team_name,
        club=club,
        team_label=label,
        position=int(position),
        score=int(total),
        rounds_competed=5,
        fixture_scores=dict(enumerate(map(int, scores), 1)),
    )


def header_geometry(line, *, left_aligned=False):
    tokens = [word["text"].lower() for word in line]
    if not tokens or tokens[0] != "pos" or tokens[-1] != "score":
        return None
    team = "team" in tokens
    if not team and ("name" not in tokens or "club" not in tokens):
        return None
    centers = []
    for index, token in enumerate(tokens):
        if re.fullmatch(r"r[1-5]", token):
            centers.append((line[index]["x0"] + line[index]["x1"]) / 2)
        elif token == "r" and index + 1 < len(tokens) and tokens[index + 1] in "12345":
            centers.append((line[index]["x0"] + line[index + 1]["x1"]) / 2)
    if len(centers) != 5:
        return None
    club = None
    if not team:
        club_index = tokens.index("club")
        name_index = tokens.index("name")
        # In the later edition all club text begins at x=206.22. The earlier
        # report centers names and clubs in distinct columns.
        club = (
            205.5
            if left_aligned
            else (line[club_index]["x0"] + line[name_index]["x1"]) / 2
        )
    return team, club, [*centers, (line[-1]["x0"] + line[-1]["x1"]) / 2]


def single_table(path, source):
    output = []
    incomplete = False
    geometry = None
    category = ""
    previous = ""
    with pdfplumber.open(path) as pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            lines = list(word_lines(page))
            for line in lines:
                text = " ".join(word["text"] for word in line)
                if new_geometry := header_geometry(
                    line, left_aligned=path.name.startswith("2025")
                ):
                    geometry = new_geometry
                    category = normalise_category_heading(previous)
                    continue
                if POS.fullmatch(line[0]["text"]) and geometry and category:
                    row = single_row(line, category, geometry, source, page_number)
                    if row is None:
                        incomplete = True
                    else:
                        output.append(row)
                elif not text.startswith(("Oxfordshire Cross Country League", "Page ")):
                    previous = text
    counts = Counter((row.kind, row.category, row.position) for row in output)
    # The PDF may repeat a broad heading for separate divisions. An explicitly
    # marked tie is accepted in the season-book parser, where the marker is present.
    ambiguous = {
        (kind, category)
        for (kind, category, position), n in counts.items()
        if position == 1 and n > 1
    }
    output = [row for row in output if (row.kind, row.category) not in ambiguous]
    return output, incomplete or bool(ambiguous) or not output


def single_row(line, category, geometry, source, page):
    team, club_center, centers = geometry
    edge = centers[0] - (centers[1] - centers[0]) / 2
    name_words, club_words, scores = [], [], {}
    for word in line[1:]:
        text = word["text"]
        x = (word["x0"] + word["x1"]) / 2
        if x >= edge:
            if not NUMBER.fullmatch(text):
                return None
            cell = min(range(len(centers)), key=lambda index: abs(centers[index] - x))
            if cell in scores:
                return None
            scores[cell] = int(text)
        elif club_center is not None and word["x0"] >= club_center:
            club_words.append(text)
        else:
            name_words.append(text)
    if not name_words or (not team and not club_words) or 5 not in scores:
        return None
    name = " ".join(name_words)
    club = " ".join(club_words) or None
    if team:
        match = re.fullmatch(r"(.+) ([A-Z])", name)
        club, label = match.groups() if match else (name, None)
    else:
        label = None
    total = scores.pop(5)
    return Standing(
        source=source,
        page=page,
        kind="team" if team else "individual",
        category=category,
        name=name,
        club=club,
        team_label=label,
        position=int(line[0]["text"]),
        score=total,
        rounds_competed=len(scores),
        fixture_scores={cell + 1: value for cell, value in scores.items()},
    )


def prize_winners(path, source):
    """Read the clearly separated team prize column plus unambiguous individual names."""
    winners = []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            for side, bounds in enumerate(
                (
                    (0, 0, page.width / 2, page.height),
                    (page.width / 2, 0, page.width, page.height),
                )
            ):
                category = ""
                for line in (page.crop(bounds).extract_text() or "").splitlines():
                    if line.endswith((" Individual", " Team")):
                        category, kind = line.rsplit(" ", 1)
                        continue
                    if not category or not line.startswith("1 "):
                        continue
                    if kind == "Team":
                        match = re.fullmatch(r"1 (.+?) '([A-Z])' [\d ()]+ (\d+)", line)
                        if match:
                            club, label, score = match.groups()
                            winners.append(
                                Winner(
                                    source=source,
                                    page=number,
                                    kind="team",
                                    category=normalise_category_heading(category),
                                    name=f"{club} {label}",
                                    club=club,
                                    score=int(score),
                                )
                            )
                    elif side == 0:
                        match = PRIZE.fullmatch(line)
                        if match:
                            surname, first, club, score = match.groups()
                            # The printed first name comes before the club. Only use
                            # this layout if the club has a verifiable known start.
                            if club.startswith(
                                (
                                    "Team Kennet",
                                    "Radley",
                                    "Abingdon",
                                    "Oxford",
                                    "Swindon",
                                    "White Horse",
                                    "Kidlington",
                                    "Newbury",
                                    "Witney",
                                    "Banbury",
                                    "Woodstock",
                                    "Bicester",
                                )
                            ):
                                winners.append(
                                    Winner(
                                        source=source,
                                        page=number,
                                        kind="individual",
                                        category=normalise_category_heading(category),
                                        name=f"{first} {surname}",
                                        club=club,
                                        score=int(score),
                                    )
                                )
    return winners


def oxl_round_five_standings(path, source):
    """Read the side-by-side final reports with separately positioned round totals."""
    rows = []
    incomplete = False
    with pdfplumber.open(path) as pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            # Reject fixture and prize tables before the more expensive word layout.
            text = page.extract_text() or ""
            if "Standings" not in text or "Rnd1" not in text:
                continue
            for side in range(2):
                previous = ""
                geometry = None
                for line in word_lines(page):
                    words = [
                        word
                        for word in line
                        if (word["x0"] >= page.width / 2) == bool(side)
                    ]
                    labels = [word["text"] for word in words]
                    if not labels:
                        continue
                    if labels[0] == "Pos" and all(
                        label in labels for label in ("Rnd1", "Rnd5", "Total")
                    ):
                        heading = re.sub(
                            r" (?:Team )?Standings(?: \(cont'd\.\))?$", "", previous
                        )
                        if heading == previous:
                            geometry = None
                            continue
                        category = normalise_category_heading(heading)
                        geometry = {
                            label: (word["x0"] + word["x1"]) / 2
                            for label, word in zip(labels, words, strict=True)
                        }
                    elif geometry and POS.fullmatch(labels[0]):
                        row = round_five_row(
                            words, geometry, category, source, page_number
                        )
                        if row is None:
                            incomplete = True
                        else:
                            rows.append(row)
                    else:
                        previous = " ".join(labels)
    return rows, incomplete or not rows


def round_five_row(words, geometry, category, source, page):
    scores = {}
    names, clubs = [], []
    team = "Team" in geometry
    edge = geometry["Rnd1"] - 10
    score_columns = {
        column: x
        for column, x in geometry.items()
        if column.startswith("Rnd") or column in ("Total", "NonS", "LRTtl")
    }
    for word in words[1:]:
        text = word["text"]
        x = (word["x0"] + word["x1"]) / 2
        if x >= edge:
            if NUMBER.fullmatch(text):
                column = min(score_columns, key=lambda key: abs(score_columns[key] - x))
                if column in scores:
                    return None
                scores[column] = int(text)
        elif not team and x >= geometry["Club"] - 6:
            clubs.append(text)
        else:
            names.append(text)
    if "Total" not in scores or not names:
        return None
    name = " ".join(names)
    label = None
    if team:
        match = re.fullmatch(r"(.+) '([A-Z])'", name)
        if not match:
            return None
        club, label = match.groups()
        name = f"{club} {label}"
    else:
        if ", " not in name:
            return None
        surname, given = name.split(", ", 1)
        name = f"{given} {surname}"
        club = " ".join(clubs) or None
    round_scores = {
        int(key[3:]): score for key, score in scores.items() if key.startswith("Rnd")
    }
    return Standing(
        source=source,
        page=page,
        kind="team" if team else "individual",
        category=category,
        name=name,
        club=club,
        team_label=label,
        position=int(words[0]["text"]),
        score=scores["Total"],
        rounds_competed=len(round_scores),
        fixture_scores=round_scores,
    )


BOOK_ROUND = re.compile(r"Round ([1-6])(?: *- .+)?")
BOOK_RACE = re.compile(r"Race \d+ *- *(.+)")
BOOK_OVERALL = re.compile(
    r"Overall ((?:U\d+|Junior|Senior|Vet \d+) (?:Boys|Girls|Women|Men))"
)
BOOK_STANDING = re.compile(
    r"(\d+) (.+?) ([A-Za-z]{2,6}|Unatt) (\d+)(?: [|()].*)?(?: *=)?"
)
BOOK_RESULT = re.compile(
    r"(\d+) (.+?) ([A-Za-z]{2,6}|Unatt) ([A-Z0-9/+\-]{1,10}) (\d{1,2})[.:]([0-5]\d)"
)

BOOK_TEAM = re.compile(r"(\d+) ([^\W\d_].*?) (\d+)(?: \| ([\d ]+?))? *=?")


def season_book(path, source):
    """Read final-round and individual race sections of the original text reports."""
    lines = []
    with pypdfium2.PdfDocument(path) as pdf:
        for index, page in enumerate(pdf, 1):
            text = page.get_textpage()
            lines.extend(
                (index, line.strip()) for line in text.get_text_bounded().splitlines()
            )
            text.close()
            page.close()
    previous_page = max(
        (
            page
            for page, line in lines
            if (match := BOOK_ROUND.fullmatch(line)) and int(match[1]) < 5
        ),
        default=0,
    )
    final_start = next(
        (
            index
            for index, (page, line) in enumerate(lines)
            if page > previous_page
            and BOOK_ROUND.fullmatch(line)
            and line.startswith("Round 5")
        ),
        len(lines),
    )
    standings = []
    results = []
    team_results = []
    category = ""
    current_race = ""
    current_round = None
    section = ""
    division = ""
    for index, (page, line) in enumerate(lines):
        if heading := BOOK_OVERALL.fullmatch(line):
            category = heading[1]
        elif (
            index >= final_start and category and (row := BOOK_STANDING.fullmatch(line))
        ):
            position, name, club, score = row.groups()
            category_name = normalise_category_heading(category)
            standings.append(
                Standing(
                    source=source,
                    page=page,
                    kind="individual",
                    category=category_name,
                    name=name,
                    club=club,
                    position=int(position),
                    score=int(score),
                )
            )
        elif line and not set(line) <= {"-"}:
            category = ""
        if match := BOOK_RACE.fullmatch(line):
            current_race = match[1]
            current_round = None
            section = division = ""
        elif current_race and (match := BOOK_ROUND.fullmatch(line)):
            current_round = int(match[1])
            section = "Individual Results"
        elif current_round is not None and line in (
            "Team Results",
            "Individual Results",
            "Overall Standings",
        ):
            section = line
            division = ""
        elif section in ("Team Results", "Overall Standings") and line in (
            "First Division",
            "Second Division",
            "Third Division",
        ):
            division = f" ? {line}"
        elif (
            current_round is not None
            and section == "Individual Results"
            and (match := BOOK_RESULT.fullmatch(line))
        ):
            position, name, club, category_code, minutes, seconds = match.groups()
            gender = (
                "female"
                if current_race.endswith(("Girls", "Women"))
                else ("male" if current_race.endswith(("Boys", "Men")) else "")
            )
            results.append(
                RaceResult(
                    source=source,
                    page=page,
                    round=current_round,
                    race=current_race,
                    name=name,
                    position=int(position),
                    club=club,
                    category=category_code,
                    gender=gender,
                    time=f"{minutes}:{seconds}",
                )
            )
        elif section in ("Team Results", "Overall Standings") and (
            match := BOOK_TEAM.fullmatch(line)
        ):
            position, team_name, score, detail = match.groups()
            club = re.sub(r" [A-Z]$", "", team_name)
            label = team_name[-1] if club != team_name else None
            fields = {
                "source": source,
                "page": page,
                "kind": "team",
                "category": current_race + division,
                "name": team_name,
                "club": club,
                "team_label": label,
                "position": int(position),
                "score": int(score),
            }
            if section == "Team Results" and current_round is not None:
                team_results.append(
                    TeamResult.model_validate({**fields, "round": current_round})
                )
            elif index >= final_start:
                scores = [int(value) for value in (detail or "").split()]
                fields["rounds_competed"] = len(scores)
                if len(scores) == 5:
                    fields["fixture_scores"] = dict(enumerate(scores, 1))
                standings.append(Standing.model_validate(fields))
        elif (
            line
            and not set(line) <= {"-"}
            and not all(token.isdigit() for token in line.split())
        ):
            section = ""
    return standings, results, team_results
