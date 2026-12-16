"""Explicit public response models and pagination."""

from datetime import date
from typing import Annotated, Generic, TypeVar

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict

from website.models.standings import ScoreValue

T = TypeVar("T")


class Output(BaseModel):
    """Project only the fields declared by this API model."""

    model_config = ConfigDict(from_attributes=True)


class SeasonOut(Output):
    """A league season."""

    id: int
    name: str


class RaceOut(Output):
    """A race scheduled in a fixture."""

    id: int
    fixture_id: int
    name: str
    display_order: int


class ScheduleOut(Output):
    """A published timetable item."""

    id: int | None
    race_id: int | None
    time: str
    event: str


class FixtureOut(Output):
    """Published round information."""

    id: int
    season_id: int
    round_number: int | None
    title: str
    date: date
    location_name: str
    address: str
    timetable: list[ScheduleOut]
    travel_instructions: str
    details: str
    latitude: float | None
    longitude: float | None
    what3words: str | None


class ResultOut(Output):
    """An individual race result with identity fields subject to redaction."""

    position: int
    time: str
    category: str
    category_position: int | None
    gender_position: int | None
    athlete_name: str | None
    club: str | None


class TeamResultOut(Output):
    """A team score for one round."""

    fixture_id: int
    category: str
    position: int
    team_name: str
    score: int
    division: int | None
    division_position: int | None


class CategoryOut(Output):
    """An available standings category."""

    category: str
    type: str
    count: int


class StandingOut(Output):
    """Published season points and round scores."""

    position: int
    category: str
    club: str | None
    total_score: int
    rounds_competed: int
    scores_by_fixture: dict[str, ScoreValue]


class IndividualStandingOut(StandingOut):
    """An individual placing with identity fields subject to redaction."""

    athlete_name: str | None


class TeamStandingOut(StandingOut):
    """A team placing, including division information when available."""

    team_name: str
    division: int | None
    division_position: int | None


class Page(BaseModel, Generic[T]):
    """A bounded list with the offset for the next page."""

    items: list[T]
    next_offset: int | None


class StandingsPage(Page[IndividualStandingOut | TeamStandingOut]):
    """A page of standings with the current scoring status."""

    stale: bool
    provisional: bool


class Pagination:
    """Bound the number of records returned, with a stable offset."""

    def __init__(
        self,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> None:
        self.offset = offset
        self.limit = limit

    def page(self, rows: list[T]) -> Page[T]:
        """Build the page and indicate whether there is a following page."""
        end = self.offset + self.limit
        return Page(
            items=rows[self.offset : end], next_offset=end if len(rows) > end else None
        )


Paging = Annotated[Pagination, Depends()]
