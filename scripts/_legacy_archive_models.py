"""Validated data in a reviewed legacy archive manifest."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    page: int | None = Field(default=None, ge=1)


class Round(Source):
    number: int = Field(ge=1)
    date: str
    venue: str = Field(min_length=1)
    address: str = ""
    schedule_only: bool = False
    expected_placeholder_date: str | None = None


class Standing(Source):
    kind: Literal["individual", "team"]
    category: str = Field(min_length=1)
    name: str = Field(min_length=1)
    position: int = Field(ge=1)
    score: int
    club: str | None = None
    team_label: str | None = None
    rounds_competed: int = Field(default=0, ge=0)
    fixture_scores: dict[int, int | str] = Field(default_factory=dict)


class Winner(Source):
    kind: Literal["individual", "team"]
    category: str = Field(min_length=1)
    name: str = Field(min_length=1)
    club: str | None = None
    score: int | None = None


class RaceResult(Source):
    round: int = Field(ge=1)
    race: str = Field(min_length=1)
    name: str = Field(min_length=1)
    position: int = Field(ge=1)
    club: str | None = None
    time: str = ""
    category: str = ""
    gender: str = ""
    race_number: int | None = None
    category_position: int | None = None
    gender_position: int | None = None


class TeamResult(Standing):
    kind: Literal["team"] = "team"
    round: int = Field(ge=1)
    scoring_members: list[str] = Field(default_factory=list)


class Document(Source):
    title: str = Field(min_length=1)
    round: int | None = Field(default=None, ge=1)
    staff_only: bool = False


class Season(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    rounds: list[Round] = Field(default_factory=list)
    standings: list[Standing] = Field(default_factory=list)
    winners: list[Winner] = Field(default_factory=list)
    results: list[RaceResult] = Field(default_factory=list)
    team_results: list[TeamResult] = Field(default_factory=list)
    documents: list[Document] = Field(default_factory=list)


class Inventory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewed: bool = False
    seasons: list[Season]
    review_notes: list[str] = Field(default_factory=list)
