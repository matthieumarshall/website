"""Anonymous competition reads with explicit publication and privacy rules."""

import re
from typing import Literal

from fastapi import APIRouter

from website import repository
from website.errors import NotFoundError
from website.models import IndividualStanding, TeamStanding
from website.services._common import found
from website.services.standings_categories import scoring_category, team_race_name
from website.services.team_divisions import with_divisions
from website.web.api.models import (
    CategoryOut,
    FixtureOut,
    IndividualStandingOut,
    Page,
    Paging,
    RaceOut,
    ResultOut,
    SeasonOut,
    StandingsPage,
    TeamResultOut,
    TeamStandingOut,
)
from website.web.deps import DbDep, Fixtures, Results, Standings

router = APIRouter(prefix="/api/v1", tags=["Competition"])


def _adult(category: str, season: str = "", gender: str = "") -> bool:
    code = scoring_category(category, season, gender)
    return code in {"SM", "SW"} or bool(re.fullmatch(r"[MW]V?(?:35|[4-9][05])", code))


@router.get("/seasons")
def seasons(fixtures: Fixtures, paging: Paging) -> Page[SeasonOut]:
    """List league seasons."""
    return paging.page(
        [SeasonOut.model_validate(row) for row in fixtures.list_seasons()]
    )


@router.get("/seasons/{season_id}/fixtures")
def season_fixtures(
    season_id: int, fixtures: Fixtures, db: DbDep, paging: Paging
) -> Page[FixtureOut]:
    """List the fixtures for a season."""
    fixtures.get_season(season_id)
    rows = repository.list_fixtures_for_season(db, season_id)
    return paging.page([FixtureOut.model_validate(row) for row in rows])


@router.get("/fixtures/{fixture_id}")
def fixture(fixture_id: int, fixtures: Fixtures) -> FixtureOut:
    """Read a fixture and its published schedule."""
    return FixtureOut.model_validate(fixtures.get_fixture(fixture_id))


@router.get("/fixtures/{fixture_id}/races")
def fixture_races(
    fixture_id: int, fixtures: Fixtures, db: DbDep, paging: Paging
) -> Page[RaceOut]:
    """List races belonging to the fixture."""
    fixtures.get_fixture(fixture_id)
    rows = sorted(
        repository.list_races_for_fixture(db, fixture_id),
        key=lambda row: (row.display_order, row.id),
    )
    return paging.page([RaceOut.model_validate(row) for row in rows])


@router.get("/races/{race_id}")
def race(race_id: int, db: DbDep) -> RaceOut:
    """Read a race."""
    return RaceOut.model_validate(
        found(repository.get_race_by_id(db, race_id), "Race not found")
    )


@router.get("/races/{race_id}/results")
def race_results(race_id: int, results: Results, paging: Paging) -> Page[ResultOut]:
    """Return published placings, times and names for recognised adult categories."""
    selected_race, rows = results.race_results(race_id)
    adult_race = team_race_name(selected_race.name) in {"Men", "Women"}
    public_rows = []
    for row in rows:
        visible = adult_race and _adult(row.category, gender=row.gender)
        public_rows.append(
            ResultOut(
                position=row.position,
                time=row.time,
                category=row.category,
                category_position=row.category_position,
                gender_position=row.gender_position,
                athlete_name=row.athlete_name if visible else None,
                club=row.club if visible else None,
            )
        )
    return paging.page(public_rows)


@router.get("/fixtures/{fixture_id}/team-results")
def team_results(
    fixture_id: int, fixtures: Fixtures, db: DbDep, paging: Paging
) -> Page[TeamResultOut]:
    """List team scores and positions for a fixture."""
    selected = fixtures.get_fixture(fixture_id)
    rows = with_divisions(
        db,
        selected.season_id,
        repository.list_team_round_results_for_fixture(db, fixture_id),
    )
    return paging.page(
        [
            TeamResultOut.model_validate(row)
            for row in sorted(
                rows, key=lambda row: (row.category, row.position, row.id)
            )
        ]
    )


@router.get("/seasons/{season_id}/standings")
def standing_categories(
    season_id: int, fixtures: Fixtures, standings: Standings, paging: Paging
) -> Page[CategoryOut]:
    """List the available individual and team standings categories."""
    fixtures.get_season(season_id)
    return paging.page(
        [
            CategoryOut.model_validate(row)
            for row in standings.overview(season_id).categories
        ]
    )


@router.get("/seasons/{season_id}/standings/{kind}/{category}")
def standings_table(
    season_id: int,
    kind: Literal["individual", "team"],
    category: str,
    fixtures: Fixtures,
    standings: Standings,
    paging: Paging,
) -> StandingsPage:
    """Return a published standings table with its freshness indicators."""
    season = fixtures.get_season(season_id)
    categories = standings.overview(season_id).categories
    if not any(row.type == kind and row.category == category for row in categories):
        raise NotFoundError("Standings category not found")
    table = standings.table(season_id, category, kind)
    rows: list[IndividualStandingOut | TeamStandingOut] = []
    for row in table.rows:
        if isinstance(row, TeamStanding):
            rows.append(TeamStandingOut.model_validate(row))
        elif isinstance(row, IndividualStanding):
            public = IndividualStandingOut.model_validate(row)
            if not _adult(row.category, season.name):
                public = public.model_copy(update={"athlete_name": None, "club": None})
            rows.append(public)
    page = paging.page(rows)
    return StandingsPage(
        items=page.items,
        next_offset=page.next_offset,
        stale=table.stale,
        provisional=table.provisional,
    )
