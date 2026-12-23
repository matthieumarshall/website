"""Season standings pages and staff recalculation."""

from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from website.errors import NotFoundError
from website.export import build_standings_csv, build_standings_pdf
from website.models.forms import HistoricalStandingForm, SeasonScopeForm
from website.models.standings import IndividualStanding
from website.repository.legacy_archive import get_document, list_documents
from website.services.standings import StandingRow, historical_score_fields
from website.web.csrf import CsrfProtected
from website.web.deps import DbDep, RendererDep, SettingsDep, Standings
from website.web.identity import is_staff
from website.web.security import RequireStaff
from website.web.stored_files import stored_file_response

router = APIRouter(prefix="/standings")
_PAGE = "standings"


@router.get("", response_class=HTMLResponse)
def standings(
    request: Request,
    service: Standings,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    standings_type: Literal["individual", "team"] = "individual",
) -> HTMLResponse:
    """Show a season's standings categories (default: latest season)."""
    view = service.overview(season_id)
    return ui.page(
        request,
        "standings.html",
        _PAGE,
        is_admin=is_staff(request),
        view=view,
        standings_type=standings_type,
        archive_documents=list_documents(
            db, season_id or view.selected_season.id, staff=is_staff(request)
        )
        if view.selected_season
        else [],
    )


@router.get("/category-panel", response_class=HTMLResponse)
def standings_category_panel(
    request: Request,
    service: Standings,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    standings_type: Literal["individual", "team"] = "individual",
) -> HTMLResponse:
    """HTMX: swap in the category list for another season."""
    view = service.category_panel(season_id)
    return ui.page(
        request,
        "_standings_category_panel.html",
        _PAGE,
        selected_season=view.selected_season,
        categories=view.categories,
        stale=view.stale,
        is_admin=is_staff(request),
        standings_type=standings_type,
        archive_documents=list_documents(
            db, season_id or view.selected_season.id, staff=is_staff(request)
        )
        if view.selected_season
        else [],
    )


@router.get("/table", response_class=HTMLResponse)
def standings_table(
    request: Request,
    season_id: int,
    category: str,
    service: Standings,
    ui: RendererDep,
    standings_type: str = "individual",
) -> HTMLResponse:
    """HTMX: swap in one category's standings table."""
    table = service.table(season_id, category, standings_type)
    return ui.page(
        request, "_standings_table.html", _PAGE, view=table, is_admin=is_staff(request)
    )


def _attachment(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="{filename}"'}


def _filter_export_rows(
    rows: list[StandingRow], division: int | None, club: str | None, name: str | None
) -> list[StandingRow]:
    """Apply the same filters as the displayed standings table."""
    return [
        row
        for row in rows
        if (division is None or getattr(row, "division", None) == division)
        and (not isinstance(row, IndividualStanding) or not club or row.club == club)
        and (
            not isinstance(row, IndividualStanding)
            or not name
            or name.lower() in row.athlete_name.lower()
        )
    ]


@router.get("/export/csv")
def standings_export_csv(
    season_id: int,
    category: str,
    service: Standings,
    standings_type: str = "individual",
    division: int | None = None,
    club: str | None = None,
    name: str | None = None,
) -> Response:
    """Download one category's standings as CSV."""
    table = service.table(season_id, category, standings_type)
    csv_text, filename = build_standings_csv(
        _filter_export_rows(table.rows, division, club, name),
        table.fixtures,
        table.season.name,
        category,
        standings_type,
    )
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv",
        headers=_attachment(filename),
    )


@router.get("/export/pdf")
def standings_export_pdf(
    season_id: int,
    category: str,
    service: Standings,
    standings_type: str = "individual",
    division: int | None = None,
    club: str | None = None,
    name: str | None = None,
) -> Response:
    """Download one category's standings as PDF."""
    table = service.table(season_id, category, standings_type)
    pdf_bytes, filename = build_standings_pdf(
        _filter_export_rows(table.rows, division, club, name),
        table.fixtures,
        table.season.name,
        category,
        standings_type,
    )
    return Response(
        content=pdf_bytes, media_type="application/pdf", headers=_attachment(filename)
    )


@router.post("/recalculate")
def standings_recalculate(
    form: Annotated[SeasonScopeForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Standings,
) -> RedirectResponse:
    """Staff: recalculate a season's standings from its race results."""
    service.recalculate(form.season_id)
    return RedirectResponse(
        url=f"/standings?season_id={form.season_id}", status_code=303
    )


@router.get("/source/{document_id}")
def archive_source(
    document_id: int, request: Request, db: DbDep, settings: SettingsDep
) -> Response:
    """Serve a compressed PDF used to fill a gap in the historical archive."""
    document = get_document(db, document_id, staff=is_staff(request))
    root = settings.results_pdf_root.resolve()
    path = (root / document.filename).resolve()
    if not path.is_relative_to(root):
        raise NotFoundError("Archive source not found")
    return stored_file_response(
        path,
        request.scope,
        media_type="application/pdf",
        filename=document.title + ".pdf",
    )


@router.get("/historical/edit", response_class=HTMLResponse)
def historical_standing_form(
    request: Request,
    _: RequireStaff,
    service: Standings,
    ui: RendererDep,
    season_id: int,
    standings_type: Literal["individual", "team"],
    category: str = "",
    row_id: int | None = None,
) -> HTMLResponse:
    """Open the editor for an existing or new published standing."""
    view, row = service.historical_editor(season_id, category, standings_type, row_id)
    scores = historical_score_fields(row, view.fixtures) if row is not None else {}
    return ui.page(
        request,
        "historical_standing_form.html",
        _PAGE,
        view=view,
        row=row,
        scores=scores,
    )


@router.post("/historical/edit")
def save_historical_standing(
    form: Annotated[HistoricalStandingForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Standings,
) -> RedirectResponse:
    """Save an official archive row without running the live scorer."""
    service.save_historical(form)
    query = urlencode(
        {"season_id": form.season_id, "standings_type": form.standings_type}
    )
    return RedirectResponse(f"/standings?{query}", status_code=303)
