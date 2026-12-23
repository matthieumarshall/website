"""The fixture calendar, with HTMX editing of seasons, fixtures and images."""

from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from website.errors import NotFoundError
from website.models.forms import FixtureCopyForm, FixtureForm, SeasonForm
from website.repository.legacy_archive import list_documents
from website.services.fixtures import COPY_PARTS, FixtureImages
from website.web.csrf import CsrfProtected
from website.web.deps import DbDep, Fixtures, ImageStoreDep, RendererDep, Results
from website.web.identity import is_staff
from website.web.rendering import Renderer
from website.web.security import RequireStaff
from website.web.uploads import read_upload

router = APIRouter(prefix="/fixtures")
_PAGE = "fixtures"
_FORM = "_fixture_form.html"
_FIXTURE = "/seasons/{season_id}/fixtures/{fixture_id}"


def _season_redirect(season_id: int) -> RedirectResponse:
    return RedirectResponse(url=f"/fixtures?season_id={season_id}", status_code=302)


def _gallery(
    request: Request,
    ui: Renderer,
    gallery: FixtureImages,
    season_id: int,
    fixture_id: int,
) -> HTMLResponse:
    return ui.page(
        request,
        "_fixture_images.html",
        _PAGE,
        fixture_id=fixture_id,
        season_id=season_id,
        view=gallery,
    )


# -- public --------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def fixtures(
    request: Request,
    service: Fixtures,
    results_svc: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
    fixture_id: int | None = None,
) -> HTMLResponse:
    """Show a season's fixtures (default: latest season)."""
    view = service.season_view(season_id, fixture_id)
    races = (
        results_svc.race_panel(view.active_fixture.id).races
        if view.active_fixture
        else []
    )
    return ui.page(
        request,
        "fixtures.html",
        _PAGE,
        season=view.selected_season,
        view=view,
        races=races,
        archive_documents=list_documents(
            db,
            view.active_fixture.season_id,
            staff=is_staff(request),
            fixture_id=view.active_fixture.id,
        )
        if view.active_fixture
        else [],
    )


@router.get("/season-panel", response_class=HTMLResponse)
def fixtures_season_panel(
    request: Request,
    service: Fixtures,
    results_svc: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
) -> HTMLResponse:
    """HTMX: swap in another season's fixtures."""
    if not ui.is_htmx(request):
        return fixtures(request, service, results_svc, ui, db, season_id)
    view = service.season_view(season_id)
    races = (
        results_svc.race_panel(view.active_fixture.id).races
        if view.active_fixture
        else []
    )
    response = ui.page(
        request,
        "_fixtures_season_panel.html",
        _PAGE,
        season=view.selected_season,
        view=view,
        races=races,
        archive_documents=list_documents(
            db,
            view.active_fixture.season_id,
            staff=is_staff(request),
            fixture_id=view.active_fixture.id,
        )
        if view.active_fixture
        else [],
    )
    response.headers["HX-Push-Url"] = (
        f"/fixtures?season_id={view.selected_season.id}"
        if view.selected_season
        else "/fixtures"
    )
    return response


@router.get("/fixture-detail", response_class=HTMLResponse)
def fixtures_fixture_detail(
    request: Request,
    fixture_id: int,
    service: Fixtures,
    results_svc: Results,
    ui: RendererDep,
    db: DbDep,
    season_id: int | None = None,
) -> HTMLResponse:
    """HTMX: swap in a fixture's details."""
    detail = service.detail(fixture_id)
    if season_id is not None and detail.fixture.season_id != season_id:
        raise NotFoundError("Fixture not found")
    if not ui.is_htmx(request):
        return fixtures(request, service, results_svc, ui, db, season_id, fixture_id)
    races = results_svc.race_panel(fixture_id).races
    response = ui.page(
        request,
        "_fixture_detail.html",
        _PAGE,
        season_id=season_id,
        view=detail,
        races=races,
        archive_documents=list_documents(
            db, detail.fixture.season_id, staff=is_staff(request), fixture_id=fixture_id
        ),
    )
    response.headers["HX-Push-Url"] = (
        f"/fixtures?season_id={detail.fixture.season_id}&fixture_id={fixture_id}"
    )
    return response


# -- staff: seasons ------------------------------------------------------------


@router.get("/seasons/new", response_class=HTMLResponse)
def fixtures_new_season_form(
    request: Request, _: RequireStaff, ui: RendererDep
) -> HTMLResponse:
    """HTMX: show the new season form."""
    return ui.page(request, "_season_form.html", _PAGE)


@router.get("/seasons/new-form-cancel", response_class=HTMLResponse)
def fixtures_new_season_form_cancel() -> HTMLResponse:
    """HTMX: clear the season form panel."""
    return HTMLResponse("")


@router.post("/seasons")
def fixtures_create_season(
    form: Annotated[SeasonForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
) -> RedirectResponse:
    """Staff: create a season."""
    return _season_redirect(service.create_season(form.name).id)


@router.post("/seasons/{season_id}/rename")
def fixtures_rename_season(
    season_id: int,
    form: Annotated[SeasonForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
) -> RedirectResponse:
    """Rename the selected season."""
    service.rename_season(season_id, form.name)
    return _season_redirect(season_id)


@router.post("/seasons/{season_id}/delete")
def fixtures_delete_season(
    season_id: int, _: RequireStaff, _csrf: CsrfProtected, service: Fixtures
) -> RedirectResponse:
    """Staff: delete an empty season."""
    service.delete_season(season_id)
    return RedirectResponse(url="/fixtures", status_code=302)


# -- staff: fixtures -----------------------------------------------------------


@router.get("/seasons/{season_id}/fixtures/new", response_class=HTMLResponse)
def fixtures_new_fixture_form(
    season_id: int,
    request: Request,
    _: RequireStaff,
    service: Fixtures,
    ui: RendererDep,
    copy_from: int | None = None,
    parts: Annotated[list[str] | None, Query()] = None,
) -> HTMLResponse:
    """Show the new fixture form, optionally prefilled from another fixture."""
    season = service.season_for_new_fixture(season_id)
    source = service.prefill_from(copy_from, parts) if copy_from else None
    return ui.page(
        request,
        _FORM,
        _PAGE,
        season=season,
        fixture=None,
        prefill=source,
        copy_source_id=copy_from,
        copy_parts=list(COPY_PARTS) if parts is None else parts,
        copy_groups=service.copy_sources(),
    )


@router.post("/seasons/{season_id}/fixtures")
def fixtures_create_fixture(
    season_id: int,
    form: Annotated[FixtureForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
) -> RedirectResponse:
    """Staff: create a fixture."""
    service.create_fixture(season_id, form)
    return _season_redirect(season_id)


@router.get(f"{_FIXTURE}/edit", response_class=HTMLResponse)
def fixtures_edit_form(
    season_id: int,
    fixture_id: int,
    request: Request,
    _: RequireStaff,
    service: Fixtures,
    ui: RendererDep,
    results_svc: Results,
    copy_from: int | None = None,
    parts: Annotated[list[str] | None, Query()] = None,
) -> HTMLResponse:
    """Show a round editor, optionally prefilled from another round."""
    season = service.get_season(season_id)
    fixture = service.get_fixture(fixture_id)
    if fixture.season_id != season_id:
        raise NotFoundError("Round not found")
    form_source = (
        service.copy_parts_into(fixture_id, copy_from, parts) if copy_from else None
    )
    return ui.page(
        request,
        _FORM,
        _PAGE,
        season=season,
        fixture=fixture,
        form_source=form_source,
        copy_source_id=copy_from,
        copy_parts=list(COPY_PARTS) if parts is None else parts,
        copy_groups=service.copy_sources(),
        races=results_svc.race_panel(fixture_id).races,
    )


@router.post(f"{_FIXTURE}/edit")
def fixtures_update_fixture(
    season_id: int,
    fixture_id: int,
    form: Annotated[FixtureForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
) -> RedirectResponse:
    """Staff: save a fixture."""
    if service.get_fixture(fixture_id).season_id != season_id:
        raise NotFoundError("Round not found")
    service.update_fixture(fixture_id, form)
    return _season_redirect(season_id)


@router.post(f"{_FIXTURE}/delete")
def fixtures_delete_fixture(
    season_id: int,
    fixture_id: int,
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
    confirmed: Annotated[bool, Form()] = False,
) -> RedirectResponse:
    """Staff: delete a fixture."""
    if service.get_fixture(fixture_id).season_id != season_id:
        raise NotFoundError("Round not found")
    service.delete_fixture(fixture_id, confirmed)
    return _season_redirect(season_id)


@router.get(f"{_FIXTURE}/copy", response_class=HTMLResponse)
def fixtures_copy_form(
    season_id: int,
    fixture_id: int,
    request: Request,
    _: RequireStaff,
    service: Fixtures,
    ui: RendererDep,
) -> HTMLResponse:
    """HTMX: show a new-fixture form prefilled from an existing fixture."""
    source = service.get_fixture(fixture_id)
    return ui.page(
        request,
        _FORM,
        _PAGE,
        # fixture=None means "create new"; prefill carries the source data
        fixture=None,
        prefill=source,
        copy_source_id=fixture_id,
        copy_parts=list(COPY_PARTS),
        season=service.season_or_none(season_id),
        seasons=service.list_seasons(),
        copy_mode=True,
    )


@router.post("/copy")
def fixtures_copy_submit(
    form: Annotated[FixtureCopyForm, Form()],
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
) -> RedirectResponse:
    """Staff: create a copy of a fixture in the chosen season."""
    service.create_fixture(form.season_id, form)
    return _season_redirect(form.season_id)


# -- staff: images ---------------------------------------------------------------


@router.post(f"{_FIXTURE}/images")
async def fixture_upload_image(
    season_id: int,
    fixture_id: int,
    request: Request,
    file: UploadFile,
    _: RequireStaff,
    _csrf: CsrfProtected,
    store: ImageStoreDep,
    service: Fixtures,
    ui: RendererDep,
) -> HTMLResponse:
    """HTMX: upload a course map or photo and refresh the gallery."""
    gallery = service.add_image(fixture_id, await read_upload(file, store))
    return _gallery(request, ui, gallery, season_id, fixture_id)


@router.post(f"{_FIXTURE}/images/{{image_id}}/delete")
async def fixture_delete_image(
    season_id: int,
    fixture_id: int,
    image_id: int,
    request: Request,
    _: RequireStaff,
    _csrf: CsrfProtected,
    service: Fixtures,
    ui: RendererDep,
) -> HTMLResponse:
    """HTMX: delete an image and refresh the gallery."""
    gallery = service.delete_image(fixture_id, image_id)
    return _gallery(request, ui, gallery, season_id, fixture_id)
