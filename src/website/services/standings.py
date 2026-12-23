"""Standings browsing and recalculation."""

import json
import logging
import re
from collections.abc import Callable, Sequence

from pydantic import BaseModel, ConfigDict

from website import repository
from website.db import Connection
from website.errors import NotFoundError, OperationFailedError, ValidationError
from website.models import (
    Fixture,
    IndividualStanding,
    Season,
    StandingCategory,
    TeamRoundResult,
    TeamStanding,
)
from website.models.forms import HistoricalStandingForm
from website.models.standings import ScoreValue
from website.services._common import found
from website.services.standings_calculator import recalculate_standings
from website.services.standings_categories import (
    merge_standing_categories,
    scoring_category,
    standing_category_catalog,
)
from website.services.standings_freshness import calculated_standings_stale
from website.services.team_divisions import with_divisions

_logger = logging.getLogger(__name__)

StandingRow = IndividualStanding | TeamStanding
Recalculator = Callable[[Connection, int], None]


class StandingsOverview(BaseModel):
    """The season selector and category list on the standings page."""

    model_config = ConfigDict(frozen=True)

    seasons: list[Season]
    selected_season: Season | None
    categories: list[StandingCategory]
    stale: bool = False


class StandingsTable(BaseModel):
    """One category's standings with per-fixture scores resolved."""

    model_config = ConfigDict(frozen=True)

    season: Season
    category: str
    standings_type: str
    rows: list[StandingRow]
    fixtures: list[Fixture]
    team_round_results: list[TeamRoundResult]
    stale: bool = False
    provisional: bool = False


def _parse_scores(raw: str) -> dict[str, object]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _fixture_id_for_index(index: int, fixtures: Sequence[Fixture]) -> str | None:
    return str(fixtures[index].id) if 0 <= index < len(fixtures) else None


def scores_by_fixture(
    raw_scores: str, fixtures: Sequence[Fixture]
) -> dict[str, ScoreValue]:
    """Map stored score keys to fixture ids.

    Keys may already be fixture ids, round labels (``"r1"``) or 1-based
    fixture positions (``"1"``); anything else is ignored.
    """
    fixture_ids = {str(f.id) for f in fixtures}
    by_round = {
        f.round_number: str(f.id) for f in fixtures if f.round_number is not None
    }
    resolved: dict[str, ScoreValue] = {}
    for raw_key, value in _parse_scores(raw_scores).items():
        if not isinstance(value, int | float | str):
            continue
        key = str(raw_key).strip()
        if key in fixture_ids:
            resolved[key] = value
            continue
        normalized = key.lower()
        if normalized.startswith("r") and normalized[1:].isdigit():
            round_number = int(normalized[1:])
            fixture_id = (
                by_round.get(round_number)
                if by_round
                else _fixture_id_for_index(round_number - 1, fixtures)
            )
        elif key.isdigit():
            fixture_id = _fixture_id_for_index(int(key) - 1, fixtures)
        else:
            fixture_id = None
        if fixture_id is not None and fixture_id not in resolved:
            resolved[fixture_id] = value
    return resolved


def historical_score_fields(
    row: StandingRow, fixtures: Sequence[Fixture]
) -> dict[str, object]:
    """Expose the printed round labels, even if a fixture is still missing."""
    fixture_labels = {
        str(fixture.id): f"r{fixture.round_number or index}"
        for index, fixture in enumerate(fixtures, 1)
    }
    return {
        fixture_labels.get(key, key): value
        for key, value in _parse_scores(row.fixture_scores).items()
    }


class StandingsService:
    """Standings pages and the staff-only recalculation."""

    def __init__(
        self, db: Connection, recalculator: Recalculator = recalculate_standings
    ) -> None:
        """Bind the service to a database and a standings calculator."""
        self._db = db
        self._recalculate = recalculator

    def _categories(
        self, season_id: int | None
    ) -> tuple[Season | None, list[StandingCategory]]:
        if season_id is None:
            return None, []
        season = repository.get_season_by_id(self._db, season_id)
        if season is None:
            return None, []
        if season.is_archived:
            return season, repository.list_standing_categories(self._db, season_id)
        return season, merge_standing_categories(
            standing_category_catalog(season.name),
            repository.list_standing_categories(self._db, season_id),
            season.name,
        )

    def overview(self, season_id: int | None) -> StandingsOverview:
        """Return seasons plus the categories of *season_id* (default: latest)."""
        seasons = repository.list_seasons(self._db)
        if season_id is None and seasons:
            season_id = seasons[0].id
        selected_season, categories = self._categories(season_id)
        return StandingsOverview(
            seasons=seasons,
            selected_season=selected_season,
            categories=categories,
            stale=bool(
                selected_season
                and not selected_season.is_archived
                and calculated_standings_stale(self._db, selected_season.id)
            ),
        )

    def category_panel(self, season_id: int | None) -> StandingsOverview:
        """Return the categories of *season_id* only (no default season)."""
        selected_season, categories = self._categories(season_id)
        return StandingsOverview(
            seasons=[],
            selected_season=selected_season,
            categories=categories,
            stale=bool(
                selected_season
                and not selected_season.is_archived
                and calculated_standings_stale(self._db, selected_season.id)
            ),
        )

    def table(
        self, season_id: int, category: str, standings_type: str
    ) -> StandingsTable:
        """Return one category's standings table.

        Raises:
            NotFoundError: If the season does not exist.
        """
        season = found(
            repository.get_season_by_id(self._db, season_id), "Season not found"
        )
        fixtures = repository.list_fixtures_for_season(self._db, season_id)
        loaded: Sequence[StandingRow]
        provisional = False
        if standings_type == "team":
            loaded = repository.load_team_standings(self._db, season_id, category)
        elif season.is_archived:
            loaded = repository.load_individual_standings(self._db, season_id, category)
        else:
            canonical_category = scoring_category(category, season.name)
            senior_rows = repository.load_individual_standings(
                self._db, season_id, category
            )
            source_categories = {row.category for row in senior_rows}
            seen = {
                (row.athlete_name.casefold(), (row.club or "").casefold())
                for row in senior_rows
            }
            for stored in repository.list_standing_categories(self._db, season_id):
                if (
                    stored.type != "individual"
                    or stored.category == category
                    or scoring_category(stored.category, season.name)
                    != canonical_category
                ):
                    continue
                for row in repository.load_individual_standings(
                    self._db, season_id, stored.category
                ):
                    key = (row.athlete_name.casefold(), (row.club or "").casefold())
                    if key not in seen:
                        source_categories.add(row.category)
                        senior_rows.append(
                            row.model_copy(update={"category": category})
                        )
                        seen.add(key)
            provisional = len(source_categories) > 1 and any(
                row.is_imported for row in senior_rows
            )
            if len(source_categories) == 1 and all(
                not row.is_imported for row in senior_rows
            ):
                # Calculated positions already place incomplete athletes last.
                senior_rows.sort(key=lambda row: row.position)
            else:
                senior_rows.sort(
                    key=lambda row: (
                        row.total_score,
                        -row.rounds_competed,
                        row.position,
                    )
                )
            loaded = [
                row.model_copy(update={"position": i})
                for i, row in enumerate(senior_rows, 1)
            ]
        rows: list[StandingRow] = [
            row.model_copy(
                update={
                    "scores_by_fixture": scores_by_fixture(row.fixture_scores, fixtures)
                }
            )
            for row in loaded
        ]
        if standings_type == "team":
            rows = list(
                with_divisions(
                    self._db,
                    season_id,
                    [r for r in rows if isinstance(r, TeamStanding)],
                )
            )
        team_round_results = (
            repository.list_team_round_results_for_season(self._db, season_id, category)
            if standings_type == "team"
            else []
        )
        if team_round_results:
            team_round_results = [
                result
                for fixture in fixtures
                for result in with_divisions(
                    self._db,
                    season_id,
                    [r for r in team_round_results if r.fixture_id == fixture.id],
                )
            ]
        return StandingsTable(
            season=season,
            category=category,
            standings_type=standings_type,
            rows=rows,
            fixtures=fixtures,
            team_round_results=team_round_results,
            stale=not season.is_archived
            and calculated_standings_stale(self._db, season_id),
            provisional=provisional,
        )

    def historical_editor(
        self, season_id: int, category: str, kind: str, row_id: int | None
    ) -> tuple[StandingsTable, StandingRow | None]:
        """Resolve the requested archive row and restrict editing to archive seasons."""
        view = self.table(season_id, category, kind)
        if not view.season.is_archived:
            raise NotFoundError(
                "Historical standings editor is unavailable for this season"
            )
        if row_id is None:
            return view, None
        for row in view.rows:
            if row.id == row_id:
                return view, row
        raise NotFoundError("Standing not found")

    def save_historical(self, form: HistoricalStandingForm) -> None:
        """Save a published row using existing standings storage."""
        _, row = self.historical_editor(
            form.season_id, form.original_category, form.standings_type, form.row_id
        )
        category, name = form.category.strip(), form.name.strip()
        if not category or not name:
            raise ValidationError("Category and name are required")
        try:
            scores = json.loads(form.fixture_scores)
        except ValueError as exc:
            raise ValidationError("Enter round scores as a JSON object") from exc
        if not isinstance(scores, dict) or any(
            re.fullmatch(r"r[1-9]\d*", key) is None
            or type(value) not in (int, float, str)
            for key, value in scores.items()
        ):
            raise ValidationError(
                "Use published round labels such as r1 for round scores"
            )
        values = [
            category,
            name,
            form.club.strip() or None,
            form.position,
            form.total_score,
            form.rounds_competed,
            json.dumps(scores, separators=(",", ":")),
        ]
        if form.standings_type == "team":
            values.append(form.team_label.strip() or None)
            insert = (
                "INSERT INTO team_standings (season_id, is_imported, category,"
                " team_name, club, position, total_score, rounds_competed,"
                " fixture_scores, team_label) VALUES (?, true, ?, ?, ?, ?, ?, ?, ?, ?)"
            )
            update = (
                "UPDATE team_standings SET category = ?, team_name = ?, club = ?,"
                " position = ?, total_score = ?, rounds_competed = ?,"
                " fixture_scores = ?, team_label = ?, updated_at = current_timestamp"
                " WHERE id = ? AND season_id = ? AND is_imported"
            )
        else:
            insert = (
                "INSERT INTO individual_standings (season_id, is_imported, category,"
                " athlete_name, club, position, total_score, rounds_competed,"
                " fixture_scores) VALUES (?, true, ?, ?, ?, ?, ?, ?, ?)"
            )
            update = (
                "UPDATE individual_standings SET category = ?, athlete_name = ?,"
                " club = ?, position = ?, total_score = ?, rounds_competed = ?,"
                " fixture_scores = ?, updated_at = current_timestamp"
                " WHERE id = ? AND season_id = ? AND is_imported"
            )
        if row is None:
            self._db.execute(insert, [form.season_id, *values])
        else:
            self._db.execute(update, [*values, row.id, form.season_id])

    def recalculate(self, season_id: int) -> None:
        """Recalculate a season's standings from its race results.

        Raises:
            NotFoundError: If the season does not exist.
            OperationFailedError: If the calculation fails.
        """
        found(repository.get_season_by_id(self._db, season_id), "Season not found")
        try:
            self._recalculate(self._db, season_id)
        except Exception as exc:  # third-party scoring can fail in many ways
            _logger.exception("Error recalculating standings for season %s", season_id)
            raise OperationFailedError(f"Standings calculation failed: {exc}") from exc
