"""Public race results: browsing panels, exports and source PDFs."""

from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from website.errors import NotFoundError
from website.export import (
    build_csv,
    build_pdf,
    build_power_of_ten_export,
    build_round_entry_csv,
    build_team_results_export,
)
from website.repository.legacy_archive import list_documents
from website.services.results import ResultFilters, ResultsViewMode
from website.web.deps import DbDep, RendererDep, Results, SettingsDep
from website.web.identity import is_staff
from website.web.stored_files import stored_file_response

router = APIRouter(prefix="/results")
_PAGE = "results"
Filters = Annotated[ResultFilters, Depends()]


def _browse_url(
    season_id: int | None,
    fixture_id: int | None,
    race_id: int | None,
    view_mode: ResultsViewMode,
) -> str:
    params = {
        "season_id": season_id,
        "fixture_id": fixture_id,
        "race_id": race_id,
        "view_mode": view_mode,
    }
    return "/results?" + urlencode(
        {key: value for key, value in params.items() if value is not None}
    )


def _attachment(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="{filename}"'}


@router.get("", response_class=HTMLResponse)
def results(
    request: Request,
    service: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    fixture_id: int | None = None,
    race_id: int | None = None,
    view_mode: ResultsViewMode = "individual",
) -> HTMLResponse:
    """Show results, defaulting to the latest season's first fixture and race."""
    view = service.browse(season_id, fixture_id, race_id, view_mode)
    return ui.page(
        request,
        "results.html",
        _PAGE,
        view=view,
        season_id=view.selected_season.id if view.selected_season else None,
        view_mode=view.view_mode,
        archive_documents=list_documents(
            db,
            view.active_fixture.season_id,
            staff=is_staff(request),
            fixture_id=view.active_fixture.id,
        )
        if view.active_fixture
        else [],
    )


@router.get("/fixture-panel", response_class=HTMLResponse)
def results_fixture_panel(
    request: Request,
    service: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    view_mode: ResultsViewMode = "individual",
) -> HTMLResponse:
    """HTMX: swap in a season's fixtures with the first fixture selected."""
    if not ui.is_htmx(request):
        return results(request, service, ui, db, season_id, view_mode=view_mode)
    view = service.browse(season_id, view_mode=view_mode)
    response = ui.page(
        request,
        "_results_fixture_panel.html",
        _PAGE,
        view=view,
        season_id=view.selected_season.id if view.selected_season else None,
        view_mode=view.view_mode,
        archive_documents=list_documents(
            db,
            view.active_fixture.season_id,
            staff=is_staff(request),
            fixture_id=view.active_fixture.id,
        )
        if view.active_fixture
        else [],
    )
    response.headers["HX-Push-Url"] = _browse_url(
        view.selected_season.id if view.selected_season else None,
        view.active_fixture.id if view.active_fixture else None,
        view.active_race.id if view.active_race else None,
        view.view_mode,
    )
    return response


@router.get("/race-panel", response_class=HTMLResponse)
def results_race_panel(
    request: Request,
    fixture_id: int,
    service: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    race_id: int | None = None,
    view_mode: ResultsViewMode = "individual",
) -> HTMLResponse:
    """HTMX: swap in a fixture's races with one race selected."""
    panel = service.race_panel(fixture_id, race_id, view_mode)
    if season_id is not None and season_id != panel.active_fixture.season_id:
        raise NotFoundError("Fixture not found")
    if not ui.is_htmx(request):
        return results(
            request,
            service,
            ui,
            db,
            season_id or panel.active_fixture.season_id,
            fixture_id,
            race_id,
            view_mode,
        )
    response = ui.page(
        request,
        "_results_race_panel.html",
        _PAGE,
        season_id=season_id,
        view=panel,
        view_mode=panel.view_mode,
        archive_documents=list_documents(
            db,
            panel.active_fixture.season_id,
            staff=is_staff(request),
            fixture_id=panel.active_fixture.id,
        ),
    )
    response.headers["HX-Push-Url"] = _browse_url(
        panel.active_fixture.season_id,
        panel.active_fixture.id,
        panel.active_race.id if panel.active_race else None,
        panel.view_mode,
    )
    return response


@router.get("/race-table", response_class=HTMLResponse)
def results_race_table(
    request: Request,
    race_id: int,
    service: Results,
    ui: RendererDep,
    fixture_id: int | None = None,
    season_id: int | None = None,
) -> HTMLResponse:
    """HTMX: swap in one race's results table."""
    race, race_results = service.race_results(race_id)
    return ui.page(
        request,
        "_results_race_table.html",
        _PAGE,
        active_race=race,
        race_results=race_results,
        fixture_id=fixture_id,
        season_id=season_id,
    )


@router.get("/export/csv")
def results_export_csv(race_id: int, service: Results, filters: Filters) -> Response:
    """Download a race's (filtered) results as CSV."""
    export = service.export(race_id, filters)
    csv_text, filename = build_csv(
        export.results, export.race_name, export.fixture_title
    )
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv",
        headers=_attachment(filename),
    )


@router.get("/round-export/power-of-ten")
def round_power_of_ten_export(fixture_id: int, service: Results) -> Response:
    """Download every race in the round as a workbook."""
    fixture, races = service.round_results(fixture_id)
    content, filename = build_power_of_ten_export(races, fixture.title)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=_attachment(filename),
    )


@router.get("/round-export/entry-list")
def round_entry_list_export(fixture_id: int, service: Results) -> Response:
    """Download the round's result participants as one CSV."""
    fixture, races = service.round_results(fixture_id)
    content, filename = build_round_entry_csv(races, fixture.title)
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv",
        headers=_attachment(filename),
    )


@router.get("/export/pdf")
def results_export_pdf(race_id: int, service: Results, filters: Filters) -> Response:
    """Download a race's (filtered) results as PDF."""
    export = service.export(race_id, filters)
    pdf_bytes, filename = build_pdf(
        export.results, export.race_name, export.fixture_title
    )
    return Response(
        content=pdf_bytes, media_type="application/pdf", headers=_attachment(filename)
    )


@router.get("/source-pdf")
def results_source_pdf(
    fixture_id: int, request: Request, service: Results, settings: SettingsDep
) -> Response:
    """Serve the original results PDF for a fixture (gzip-encoded if archived)."""
    path = service.source_pdf_path(fixture_id, settings.results_pdf_root)
    return stored_file_response(
        path, request.scope, media_type="application/pdf", filename=path.name
    )


@router.get("/team-table", response_class=HTMLResponse)
def team_results_table(
    request: Request, fixture_id: int, category: str, service: Results, ui: RendererDep
) -> HTMLResponse:
    """Show one category's team scores for a round."""
    panel = service.race_panel(fixture_id, view_mode="team")
    return ui.page(
        request, "_results_team_table.html", _PAGE, view=panel, category=category
    )


@router.get("/team-export/{output_format}")
def team_results_export(
    fixture_id: int,
    output_format: Literal["csv", "pdf"],
    service: Results,
    division: int | None = None,
    category: str | None = None,
) -> Response:
    """Download a round's team results, optionally filtered by category and division."""
    panel = service.race_panel(fixture_id, view_mode="team")
    rows = [
        row
        for row in panel.team_round_results
        if (division is None or row.division == division)
        and (category is None or row.category == category)
    ]
    content, filename = build_team_results_export(
        rows, panel.active_fixture.title, output_format
    )
    return Response(
        content=content,
        media_type="text/csv" if output_format == "csv" else "application/pdf",
        headers=_attachment(filename),
    )
