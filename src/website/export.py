"""Helpers for building CSV and PDF exports of race results and standings."""

import csv
import io
import re
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from fpdf import FPDF, FontFace
from openpyxl import Workbook

from website.models import (
    Fixture,
    IndividualStanding,
    Result,
    TeamRoundResult,
    TeamStanding,
)
from website.models.results import RaceWithResults

# Brand colours matching website CSS tokens
_PRIMARY = (31, 58, 95)  # --brand-primary  #1f3a5f
_ACCENT = (107, 79, 58)  # --brand-accent   #6b4f3a
_BG = (247, 245, 242)  # --brand-bg       #f7f5f2
_TEXT = (26, 26, 46)  # --brand-text     #1a1a2e
_FONT_PATH = Path("static/fonts/dm-sans.ttf")
_FONT_STYLES = ("", "B", "I", "BI")
_SECONDS_PER_MINUTE = 60

_COLUMNS = [
    ("Pos", "position"),
    ("Race No", "race_number"),
    ("Name", "athlete_name"),
    ("Time", "time"),
    ("Category", "category"),
    ("Cat Pos", "category_position"),
    ("Gender", "gender"),
    ("Gen Pos", "gender_position"),
    ("Club", "club"),
]


def filter_results(
    results: list[Result],
    category: str | None = None,
    club: str | None = None,
    gender: str | None = None,
    name: str | None = None,
) -> list[Result]:
    """Return results matching all supplied filter values (case-insensitive)."""
    filtered = results
    if category:
        filtered = [r for r in filtered if r.category == category]
    if club:
        filtered = [r for r in filtered if r.club == club]
    if gender:
        filtered = [r for r in filtered if r.gender.lower() == gender.lower()]
    if name:
        needle = name.lower()
        filtered = [r for r in filtered if needle in r.athlete_name.lower()]
    return filtered


def _safe_filename(value: str) -> str:
    """Strip characters unsafe for filenames."""
    return re.sub(r"[^\w\-. ]", "_", value).strip()


def _round_filename(value: str) -> str:
    """Create a round filename safe for HTTP attachment headers."""
    return (
        _safe_filename(value)
        .encode("ascii", "replace")
        .decode("ascii")
        .replace("?", "_")
        or "round"
    )


def _excel_time(value: str) -> str | timedelta:
    """Convert a finish time to an Excel duration, keeping other values intact."""
    match = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.(\d+))?", value.strip())
    if not match:
        return value
    hours, minutes, seconds, fraction = match.groups()
    if (int(minutes) >= _SECONDS_PER_MINUTE and hours is not None) or int(
        seconds
    ) >= _SECONDS_PER_MINUTE:
        return value
    return timedelta(
        hours=int(hours or 0),
        minutes=int(minutes),
        seconds=int(seconds),
        microseconds=int((fraction or "")[:6].ljust(6, "0")),
    )


def build_power_of_ten_export(
    races: list[RaceWithResults], fixture_title: str
) -> tuple[bytes, str]:
    """Build a workbook with one sheet of stored results per race."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    for race in races:
        base = re.sub(r"[\\/*?:\[\]]", "_", race.race.name).strip(" '")[:31] or "Race"
        name = base
        suffix = 2
        while name.casefold() in {title.casefold() for title in workbook.sheetnames}:
            ending = f" ({suffix})"
            name = base[: 31 - len(ending)] + ending
            suffix += 1
        sheet = workbook.create_sheet(name)
        sheet.append([column for column, _ in _COLUMNS])
        for result in race.results:
            values = [getattr(result, field) for _, field in _COLUMNS]
            values[3] = _excel_time(result.time)
            sheet.append(values)
            for cell in sheet[sheet.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
            if isinstance(values[3], timedelta):
                sheet.cell(sheet.max_row, 4).number_format = (
                    "[h]:mm:ss.000000" if values[3].microseconds else "[h]:mm:ss"
                )
    if not races:
        workbook.create_sheet("Results").append([column for column, _ in _COLUMNS])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue(), f"{_round_filename(fixture_title)}_power_of_ten.xlsx"


def build_round_entry_csv(
    races: list[RaceWithResults], fixture_title: str
) -> tuple[str, str]:
    """Build a single CSV of all round result participants."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Full name", "Bib number", "Category"])
    for race in races:
        for result in race.results:
            writer.writerow([result.athlete_name, result.race_number, result.category])
    return output.getvalue(), f"{_round_filename(fixture_title)}_entry_list.csv"


def build_csv(
    results: list[Result], race_name: str, fixture_title: str
) -> tuple[str, str]:
    """Return (csv_string, suggested_filename)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([col for col, _ in _COLUMNS])
    for r in results:
        writer.writerow(
            [
                r.position,
                r.race_number if r.race_number is not None else "",
                r.athlete_name,
                r.time,
                r.category,
                r.category_position if r.category_position is not None else "",
                r.gender,
                r.gender_position if r.gender_position is not None else "",
                r.club if r.club else "",
            ]
        )
    filename = f"{_safe_filename(race_name)}_{_safe_filename(fixture_title)}.csv"
    return buf.getvalue(), filename


def build_pdf(
    results: list[Result], race_name: str, fixture_title: str
) -> tuple[bytes, str]:
    """Return (pdf_bytes, suggested_filename)."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()

    # Title
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_text_color(*_PRIMARY)
    pdf.cell(0, 8, f"{fixture_title} - {race_name}", new_x="LMARGIN", new_y="NEXT")
    # Accent rule under title
    pdf.set_draw_color(*_ACCENT)
    pdf.set_line_width(0.5)
    x_left = pdf.get_x()
    y = pdf.get_y()
    pdf.line(x_left, y, x_left + 277, y)
    pdf.set_line_width(0.2)
    pdf.set_draw_color(0, 0, 0)
    pdf.ln(3)

    # Column widths (landscape A4 = 277 mm usable)
    col_widths = [14, 18, 60, 22, 42, 16, 22, 16, 60]
    row_height = 6

    # Header row — brand-primary background, white text
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(*_PRIMARY)
    pdf.set_text_color(255, 255, 255)
    for (header, _), w in zip(_COLUMNS, col_widths, strict=True):
        pdf.cell(w, row_height, header, border=1, fill=True)
    pdf.ln()

    # Data rows with alternating background
    pdf.set_font("Helvetica", size=8)
    pdf.set_text_color(*_TEXT)
    for i, r in enumerate(results):
        fill = i % 2 == 1
        if fill:
            pdf.set_fill_color(*_BG)
        else:
            pdf.set_fill_color(255, 255, 255)
        values = [
            str(r.position),
            str(r.race_number) if r.race_number is not None else "",
            r.athlete_name,
            r.time,
            r.category,
            str(r.category_position) if r.category_position is not None else "",
            r.gender,
            str(r.gender_position) if r.gender_position is not None else "",
            r.club if r.club else "",
        ]
        for val, w in zip(values, col_widths, strict=True):
            # Truncate to fit cell; fpdf2 doesn't wrap in cell() without multi_cell
            max_chars = max(1, int(w / 2))
            display = val[:max_chars] if len(val) > max_chars else val
            pdf.cell(w, row_height, display, border=1, fill=True)
        pdf.ln()

    filename = f"{_safe_filename(race_name)}_{_safe_filename(fixture_title)}.pdf"
    raw = pdf.output()
    return bytes(raw) if raw is not None else b"", filename


# Landscape A4 usable width, and fixed widths of the non-round standings columns.
_PAGE_WIDTH = 277
_STANDINGS_FIXED_WIDTHS = (12, 60, 55, 18, 12)  # Pos, Name/Team, Club, Total, Rds
_MAX_ROUND_WIDTH = 16


def _standings_table(
    rows: Sequence[IndividualStanding | TeamStanding],
    fixtures: Sequence[Fixture],
    standings_type: str,
) -> tuple[list[str], list[list[str]]]:
    """Return the header and cell text of a standings table, as shown on the site."""
    name_header = "Team" if standings_type == "team" else "Name"
    rounds = [f"R{fixture.round_number or i}" for i, fixture in enumerate(fixtures, 1)]
    has_divisions = any(
        isinstance(row, TeamStanding)
        and row.category.strip().casefold()
        in ("men", "women", "senior men", "senior women")
        for row in rows
    )
    header = [
        "Pos",
        name_header,
        "Club",
        *(["Division"] if has_divisions else []),
        *rounds,
        "Total",
        "Rds",
    ]
    body = []
    for row in rows:
        name = row.team_name if isinstance(row, TeamStanding) else row.athlete_name
        scores = [str(row.scores_by_fixture.get(str(f.id), "")) for f in fixtures]
        body.append(
            [
                str(row.division_position or "")
                if isinstance(row, TeamStanding) and has_divisions
                else str(row.position),
                name,
                row.club or "",
                *(
                    [str(row.division or "")]
                    if has_divisions and isinstance(row, TeamStanding)
                    else []
                ),
                *scores,
                str(row.total_score),
                str(row.rounds_competed),
            ]
        )
    return header, body


def _standings_filename(
    season_name: str, category: str, standings_type: str, extension: str
) -> str:
    parts = (season_name, category, standings_type)
    return "_".join(_safe_filename(part) for part in parts) + extension


def build_standings_csv(
    rows: Sequence[IndividualStanding | TeamStanding],
    fixtures: Sequence[Fixture],
    season_name: str,
    category: str,
    standings_type: str,
) -> tuple[str, str]:
    """Return (csv_string, suggested_filename) for one standings category."""
    header, body = _standings_table(rows, fixtures, standings_type)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(body)
    return buf.getvalue(), _standings_filename(
        season_name, category, standings_type, ".csv"
    )


def build_standings_pdf(
    rows: Sequence[IndividualStanding | TeamStanding],
    fixtures: Sequence[Fixture],
    season_name: str,
    category: str,
    standings_type: str,
) -> tuple[bytes, str]:
    """Return (pdf_bytes, suggested_filename) for one standings category."""
    header, body = _standings_table(rows, fixtures, standings_type)
    pos_w, name_w, club_w, total_w, rds_w = _STANDINGS_FIXED_WIDTHS
    spare = _PAGE_WIDTH - sum(_STANDINGS_FIXED_WIDTHS)
    round_w = min(_MAX_ROUND_WIDTH, spare / len(fixtures)) if fixtures else 0
    has_divisions = "Division" in header
    if has_divisions:
        name_w -= 10
        club_w -= 10
    widths = [
        pos_w,
        name_w,
        club_w,
        *([20] if has_divisions else []),
        *([round_w] * len(fixtures)),
        total_w,
        rds_w,
    ]

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()

    kind = "Team" if standings_type == "team" else "Individual"
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_text_color(*_PRIMARY)
    pdf.cell(
        0,
        8,
        f"{season_name} Standings - {category} ({kind})",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_draw_color(*_ACCENT)
    pdf.set_line_width(0.5)
    x_left, y = pdf.get_x(), pdf.get_y()
    pdf.line(x_left, y, x_left + _PAGE_WIDTH, y)
    pdf.set_line_width(0.2)
    pdf.set_draw_color(0, 0, 0)
    pdf.ln(3)

    row_height = 6
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(*_PRIMARY)
    pdf.set_text_color(255, 255, 255)
    for text, w in zip(header, widths, strict=True):
        pdf.cell(w, row_height, text, border=1, fill=True, align="C")
    pdf.ln()

    pdf.set_font("Helvetica", size=8)
    pdf.set_text_color(*_TEXT)
    for i, values in enumerate(body):
        pdf.set_fill_color(*(_BG if i % 2 == 1 else (255, 255, 255)))
        for col, (val, w) in enumerate(zip(values, widths, strict=True)):
            max_chars = max(1, int(w / 2))
            align = "L" if col in (1, 2) else "C"
            pdf.cell(w, row_height, val[:max_chars], border=1, fill=True, align=align)
        pdf.ln()

    raw = pdf.output()
    filename = _standings_filename(season_name, category, standings_type, ".pdf")
    return bytes(raw) if raw is not None else b"", filename


def build_document_pdf(title: str, html_content: str) -> bytes:
    """Render an HTML document to an A4 portrait PDF with league branding."""
    from fpdf.html import HTMLMixin  # noqa: PLC0415 — local import to avoid circular

    class _DocPDF(FPDF, HTMLMixin):
        pass

    pdf = _DocPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(left=20, top=20, right=20)

    if _FONT_PATH.exists():
        # fpdf2 embeds TrueType fonts with full Unicode support.
        for style in _FONT_STYLES:
            pdf.add_font("DM Sans", style=style, fname=str(_FONT_PATH))
        pdf.set_font("DM Sans", size=11)
    else:
        pdf.set_font("Helvetica", size=11)

    pdf.add_page()

    # Branded title block
    font_family = "DM Sans" if _FONT_PATH.exists() else "Helvetica"
    pdf.set_font(font_family, "B", 16)
    pdf.set_text_color(*_PRIMARY)
    pdf.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
    # Accent rule under title
    pdf.set_draw_color(*_ACCENT)
    pdf.set_line_width(0.5)
    usable_width = pdf.w - pdf.l_margin - pdf.r_margin
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + usable_width, pdf.get_y())
    pdf.set_line_width(0.2)
    pdf.set_draw_color(0, 0, 0)
    pdf.ln(4)

    # Default body text to brand-text; HTML inline colours override this where present.
    # Heading tag_styles override fpdf2's built-in red (#800000) heading defaults.
    pdf.set_font(font_family, size=11)
    pdf.set_text_color(*_TEXT)
    _heading_style = FontFace(color=_PRIMARY)
    content_to_render = (
        html_content
        if html_content and html_content.strip()
        else "<p>No content has been published yet.</p>"
    )
    pdf.write_html(
        content_to_render,
        tag_styles={f"h{i}": _heading_style for i in range(1, 7)},
    )
    raw = pdf.output()
    return bytes(raw) if raw is not None else b""


def build_rules_pdf(html_content: str) -> bytes:
    """Render the rules-and-constitution HTML content to an A4 portrait PDF."""
    return build_document_pdf("Rules and Constitution", html_content)


def build_team_results_export(
    rows: Sequence[TeamRoundResult], fixture_title: str, output_format: str
) -> tuple[bytes, str]:
    """Build a CSV or PDF of a round's team results."""
    has_divisions = any(
        row.category.strip().casefold()
        in ("men", "women", "senior men", "senior women")
        for row in rows
    )
    header = [
        "Category",
        "Pos",
        *(["Division"] if has_divisions else []),
        "Team",
        "Score",
        "Scoring runners",
    ]
    body = [
        [
            row.category,
            str(row.division_position or "") if has_divisions else str(row.position),
            *([str(row.division or "")] if has_divisions else []),
            row.team_name,
            str(row.score),
            ", ".join(row.scoring_members),
        ]
        for row in rows
    ]
    filename = f"{_safe_filename(fixture_title)}_team_results.{output_format}"
    if output_format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)
        writer.writerows(body)
        return buf.getvalue().encode("utf-8"), filename
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()
    pdf.add_font("DM Sans", fname=str(_FONT_PATH))
    pdf.set_font("DM Sans", size=8)
    for values in [header, *body]:
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(0, 6, " | ".join(values), border=1)
    raw = pdf.output()
    return bytes(raw) if raw is not None else b"", filename
