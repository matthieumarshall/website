"""Seasons, fixtures and fixture images."""

import json
from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FIXTURES_PER_SEASON = 5


class TimetableEntry(BaseModel):
    """One scheduled item in a round timetable.

    A schedule item may be an operational event, or it can point at the race
    that it schedules.  Keeping the link optional preserves items such as
    course inspection and prize giving.
    """

    model_config = ConfigDict(frozen=True)

    event: str
    time: str
    id: int | None = None
    race_id: int | None = None
    source_race_id: int | None = None
    display_order: int = 0


def parse_timetable_json(timetable_json: str) -> list[TimetableEntry]:
    """Deserialise timetable JSON from a form hidden-input field.

    Expects a JSON array of ``{"event": str, "time": str}`` objects.
    Invalid input yields an empty list; blank or malformed rows are dropped.
    """
    try:
        raw = json.loads(timetable_json or "[]")
    except ValueError:
        return []
    if not isinstance(raw, list):
        return []
    entries: list[TimetableEntry] = []
    for item in raw:
        if isinstance(item, dict):
            event = str(item.get("event", "")).strip()
            time = str(item.get("time", "")).strip()
            if event or time:
                entries.append(
                    TimetableEntry(
                        event=event,
                        time=time,
                        id=item.get("id"),
                        race_id=item.get("race_id"),
                        source_race_id=item.get("source_race_id"),
                    )
                )
    return entries


class Season(BaseModel):
    """A league season."""

    model_config = ConfigDict(frozen=True)

    id: int
    name: str
    created_at: datetime
    is_archived: bool = False
    winners_published: bool = False


class SeasonCreate(BaseModel):
    """Validated input for creating a season."""

    name: str


class Fixture(BaseModel):
    """A single fixture (race day) within a season."""

    model_config = ConfigDict(frozen=True)

    id: int
    season_id: int
    round_number: int | None = None
    title: str
    date: date
    location_name: str
    address: str
    timetable: list[TimetableEntry]
    travel_instructions: str
    details: str = ""
    created_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    what3words: str | None = None
    # Path relative to data/uploads/ of the original results PDF, populated by
    # the migration script.  None when no source document is available.
    source_pdf: str | None = None

    @field_validator("timetable", mode="before")
    @classmethod
    def _parse_timetable_json(cls, v: object) -> object:
        """Accept the timetable as stored in the database (a JSON string)."""
        if v is None:
            return []
        if isinstance(v, str):
            return json.loads(v or "[]")
        return v


class FixtureImage(BaseModel):
    """An uploaded course map or photo for a fixture."""

    model_config = ConfigDict(frozen=True)

    id: int
    fixture_id: int
    filename: str
    uploaded_at: datetime


class FixtureDocumentType(StrEnum):
    """The compliance documents a fixture can carry."""

    event_licence = "event_licence"
    risk_assessment = "risk_assessment"
    medical_assessment = "medical_assessment"

    @property
    def label(self) -> str:
        """Return the human-readable name."""
        return self.value.replace("_", " ").capitalize()


class FixtureDocument(BaseModel):
    """An uploaded licence or assessment attached to a fixture."""

    model_config = ConfigDict(frozen=True)

    id: int
    fixture_id: int
    doc_type: FixtureDocumentType
    filename: str
    original_name: str
    file_type: str
    size_bytes: int
    uploaded_at: datetime
    uploaded_by_id: int | None = None


class FixtureCreate(BaseModel):
    """Validated fixture details used for create, update and copy."""

    title: str
    date: date
    location_name: str
    address: str
    timetable: list[TimetableEntry]
    travel_instructions: str
    details: str = ""
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    what3words_word1: str = ""
    what3words_word2: str = ""
    what3words_word3: str = ""

    @field_validator("latitude", "longitude", mode="before")
    @classmethod
    def blank_coordinates_are_none(cls, value: object) -> object:
        """Treat empty coordinate inputs as omitted values."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_coordinate_pair(self) -> "FixtureCreate":
        """Require latitude and longitude to be supplied together."""
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be provided together")
        return self

    @field_validator(
        "what3words_word1", "what3words_word2", "what3words_word3", mode="before"
    )
    @classmethod
    def validate_what3words_word(cls, v: object) -> str:
        """Validate what3words word: lowercase, alphabetic only, stripped."""
        if not isinstance(v, str):
            return ""
        v = v.strip().lower()
        if v and not all(c.isalpha() for c in v):
            raise ValueError("What3Words words must contain only letters")
        return v

    @property
    def what3words_words(self) -> tuple[str, str, str]:
        """Return the three what3words words in order."""
        return (self.what3words_word1, self.what3words_word2, self.what3words_word3)


class FixtureUpdate(FixtureCreate):
    """Validated input for updating an existing fixture."""
