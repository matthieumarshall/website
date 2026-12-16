"""Staff fixture and race mutations."""

import datetime as dt
import json
from collections.abc import Callable
from typing import Annotated, Self

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from website import repository
from website.errors import InvalidRequestError
from website.models import Fixture
from website.models.forms import FixtureForm
from website.services._common import found
from website.web.api.models import FixtureOut, RaceOut
from website.web.api.writes import Competition, Create, write_lock
from website.web.deps import DbDep, Fixtures, ResultsImport

router = APIRouter(prefix="/api/v1/staff", tags=["Staff competition"])


_WHAT3WORDS_FIELDS = 3


class Input(BaseModel):
    """Reject fields outside the published write contract."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Partial(Input):
    """Reject empty updates at the API boundary."""

    @model_validator(mode="after")
    def has_changes(self) -> Self:
        """Reject requests with no fields to change."""
        if not self.model_fields_set:
            raise ValueError("Supply at least one field to update")
        return self


Title = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(max_length=4_000)]
Markup = Annotated[str, Field(max_length=100_000)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
Order = Annotated[int, Field(ge=0, le=100_000)]


def _fixture_form(data: dict[str, object]) -> FixtureForm:
    fields = data.copy()
    what3words = fields.pop("what3words")
    words = (
        str(what3words).removeprefix("///").split(".") if what3words else ["", "", ""]
    )
    if len(words) != _WHAT3WORDS_FIELDS:
        raise InvalidRequestError("Supply three dot-separated what3words words")
    fields.update(
        date=str(fields["date"]),
        latitude="" if fields["latitude"] is None else str(fields["latitude"]),
        longitude="" if fields["longitude"] is None else str(fields["longitude"]),
        timetable_json=json.dumps(fields.pop("timetable")),
        what3words_word1=words[0],
        what3words_word2=words[1],
        what3words_word3=words[2],
    )
    return FixtureForm.model_validate(fields)


class ScheduleInput(Input):
    """A timetable item and its optional existing race link."""

    id: Annotated[int, Field(gt=0)] | None = None
    race_id: Annotated[int, Field(gt=0)] | None = None
    event: Annotated[str, Field(max_length=200)] = ""
    time: Annotated[str, Field(max_length=24)] = ""

    @model_validator(mode="after")
    def has_label_or_time(self) -> Self:
        """Require a visible timetable label or time."""
        if not self.event and not self.time:
            raise ValueError("Provide an event label or time")
        return self


class FixtureInput(Input):
    """Fields accepted when creating a fixture."""

    title: Title
    date: dt.date
    location_name: Title
    address: Text
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    what3words: Annotated[str, Field(max_length=128)] | None = None
    details: Markup = ""
    travel_instructions: Text = ""
    timetable: Annotated[list[ScheduleInput], Field(max_length=100)] = Field(
        default_factory=list
    )

    def as_form(self) -> FixtureForm:
        """Adapt structured API input to the shared fixture service."""
        return _fixture_form(self.model_dump())


class FixturePatch(Partial):
    """Fields that can be edited on an existing fixture."""

    title: Title | None = None
    date: dt.date | None = None
    location_name: Title | None = None
    address: Text | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    what3words: Annotated[str, Field(max_length=128)] | None = None
    details: Markup | None = None
    travel_instructions: Text | None = None
    timetable: Annotated[list[ScheduleInput], Field(max_length=100)] | None = None

    def as_form(self, current: Fixture) -> FixtureForm:
        """Preserve omitted fields and existing timetable links."""
        stored = FixtureOut.model_validate(current).model_dump(
            exclude={"id", "season_id", "round_number"}
        )
        changes = self.model_dump(exclude_unset=True)
        nullable = {"latitude", "longitude", "what3words"}
        if any(value is None and key not in nullable for key, value in changes.items()):
            raise InvalidRequestError(
                "Only coordinates and what3words can be cleared with null"
            )
        return _fixture_form({**stored, **changes})


class RaceInput(Input):
    """Fields accepted when creating a race."""

    name: Title
    display_order: Order = 0


class RacePatch(Partial):
    """Race metadata that can be edited."""

    name: Title | None = None
    display_order: Order | None = None

    @model_validator(mode="after")
    def has_values(self) -> Self:
        """Reject explicit null values."""
        if any(value is None for value in self.model_dump(exclude_unset=True).values()):
            raise ValueError("Race fields cannot be null")
        return self


@router.get("/fixtures/{fixture_id}")
def staff_fixture(fixture_id: int, _: Competition, service: Fixtures) -> FixtureOut:
    """Read the fixture that can be edited with this credential."""
    return FixtureOut.model_validate(service.get_fixture(fixture_id))


@router.post(
    "/seasons/{season_id}/fixtures", status_code=201, response_model=FixtureOut
)
def create_fixture(
    season_id: int,
    data: FixtureInput,
    _: Competition,
    service: Fixtures,
    create: Create,
    response: Response,
) -> FixtureOut | JSONResponse:
    """Create a fixture with optional coordinates supplied by the caller."""

    def apply(remember: Callable[[FixtureOut], None]) -> FixtureOut:
        result = service.create_fixture(
            season_id,
            data.as_form(),
            geocode_missing=False,
            on_created=lambda fixture: remember(FixtureOut.model_validate(fixture)),
        )
        return FixtureOut.model_validate(result)

    return create.with_commit_hook(
        data.model_dump(mode="json"),
        lambda item: f"/api/v1/staff/fixtures/{item.id}",
        apply,
        response,
    )


@router.patch("/fixtures/{fixture_id}")
def update_fixture(
    fixture_id: int, data: FixturePatch, _: Competition, service: Fixtures
) -> FixtureOut:
    """Edit supplied fixture fields."""
    with write_lock:
        form = data.as_form(service.get_fixture(fixture_id))
        return FixtureOut.model_validate(
            service.update_fixture(fixture_id, form, geocode_missing=False)
        )


@router.get("/races/{race_id}")
def staff_race(race_id: int, _: Competition, db: DbDep) -> RaceOut:
    """Read the race that can be edited with this credential."""
    return RaceOut.model_validate(
        found(repository.get_race_by_id(db, race_id), "Race not found")
    )


@router.post("/fixtures/{fixture_id}/races", status_code=201, response_model=RaceOut)
def create_race(
    fixture_id: int,
    data: RaceInput,
    _: Competition,
    service: ResultsImport,
    create: Create,
    response: Response,
) -> RaceOut | JSONResponse:
    """Create a race within a fixture."""
    return create.create(
        data.model_dump(),
        lambda item: f"/api/v1/staff/races/{item.id}",
        lambda: RaceOut.model_validate(
            service.create_race(fixture_id, data.name, data.display_order)
        ),
        response,
    )


@router.patch("/races/{race_id}")
def update_race(
    race_id: int, data: RacePatch, _: Competition, service: ResultsImport
) -> RaceOut:
    """Edit race metadata while preserving associated results."""
    with write_lock:
        return RaceOut.model_validate(
            service.update_race(race_id, data.name, data.display_order)
        )
