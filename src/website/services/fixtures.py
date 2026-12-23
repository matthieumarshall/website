"""Seasons, fixtures and fixture images."""

import datetime as dt
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from website import repository
from website.db import Connection
from website.errors import ConflictError, InvalidRequestError, ValidationError
from website.integrations.geocoding import Geocoder
from website.models import (
    MAX_FIXTURES_PER_SEASON,
    Fixture,
    FixtureCreate,
    FixtureDocument,
    FixtureImage,
    Season,
    SeasonCreate,
)
from website.models.fixtures import parse_timetable_json
from website.models.forms import FixtureForm
from website.repository.seasons import rename_season
from website.richtext import sanitise_html
from website.services._common import found
from website.services.standings_calculator import recalculate_standings
from website.services.uploads import FileStore, UploadedFile

_logger = logging.getLogger(__name__)


class FixturesView(BaseModel):
    """A season's fixtures with the first fixture expanded."""

    model_config = ConfigDict(frozen=True)

    seasons: list[Season]
    selected_season: Season | None
    fixtures: list[Fixture]
    active_fixture: Fixture | None
    images: list[FixtureImage]
    documents: list[FixtureDocument]


class FixtureDetail(BaseModel):
    """Everything shown in a fixture's detail panel."""

    model_config = ConfigDict(frozen=True)

    fixture: Fixture
    season: Season | None
    images: list[FixtureImage]
    documents: list[FixtureDocument]
    has_results: bool


class CopySourceGroup(BaseModel):
    """A season's fixtures, offered as sources to copy details from."""

    model_config = ConfigDict(frozen=True)

    season: Season
    fixtures: list[Fixture]


class FixtureImages(BaseModel):
    """A fixture's image gallery after an upload or delete."""

    model_config = ConfigDict(frozen=True)

    fixture: Fixture | None
    season: Season | None
    images: list[FixtureImage]


COPY_PARTS = ("location", "details", "timetable", "races", "travel", "maps")


def _prefill(source: Fixture, parts: frozenset[str]) -> Fixture:
    """Return *source* with the details the user chose not to copy blanked."""
    blank: dict[str, object] = {"date": dt.date.today()}
    if "details" not in parts:
        blank["details"] = ""
    if "location" not in parts:
        blank.update(
            location_name="",
            address="",
            latitude=None,
            longitude=None,
            what3words=None,
        )
    if "timetable" not in parts:
        blank["timetable"] = []
    else:
        blank["timetable"] = [
            e.model_copy(
                update={"id": None, "source_race_id": e.race_id, "race_id": None}
            )
            for e in source.timetable
        ]
    if "travel" not in parts:
        blank["travel_instructions"] = ""
    return source.model_copy(update=blank)


def _copy_parts(target: Fixture, source: Fixture, parts: frozenset[str]) -> Fixture:
    """Overlay selected reusable round definition parts onto *target*."""
    updates: dict[str, object] = {}
    if "details" in parts:
        updates["details"] = source.details
    if "location" in parts:
        updates.update(
            location_name=source.location_name,
            address=source.address,
            latitude=source.latitude,
            longitude=source.longitude,
            what3words=source.what3words,
        )
    if "timetable" in parts:
        updates["timetable"] = [
            e.model_copy(
                update={"id": None, "source_race_id": e.race_id, "race_id": None}
            )
            for e in source.timetable
        ]
    if "travel" in parts:
        updates["travel_instructions"] = source.travel_instructions
    return target.model_copy(update=updates)


def _validated_fixture(form: FixtureForm) -> FixtureCreate:
    try:
        return FixtureCreate.model_validate(
            {
                "title": form.title.strip(),
                "date": form.date,
                "location_name": form.location_name.strip(),
                "address": form.address.strip(),
                "latitude": form.latitude,
                "longitude": form.longitude,
                "timetable": parse_timetable_json(form.timetable_json),
                "travel_instructions": form.travel_instructions.strip(),
                "details": sanitise_html(form.details).strip(),
                "what3words_word1": form.what3words_word1,
                "what3words_word2": form.what3words_word2,
                "what3words_word3": form.what3words_word3,
            }
        )
    except PydanticValidationError as exc:
        message = "; ".join(str(error["msg"]) for error in exc.errors())
        raise ValidationError(message) from exc


def _what3words(fixture: FixtureCreate) -> str | None:
    """Join the three words, which must be given together or not at all."""
    words = fixture.what3words_words
    if any(words) and not all(words):
        raise InvalidRequestError(
            "All three What3Words words must be provided together"
        )
    return ".".join(words) if all(words) else None


class FixtureService:
    """Fixture calendar management for the public site and staff editors."""

    def __init__(
        self, db: Connection, geocoder: Geocoder, image_store: FileStore
    ) -> None:
        """Bind the service to a database, a geocoder and the fixture image store."""
        self._db = db
        self._geocoder = geocoder
        self._images = image_store

    def season_view(
        self, season_id: int | None, fixture_id: int | None = None
    ) -> FixturesView:
        """Return a season's fixtures (default: latest season)."""
        db = self._db
        seasons = repository.list_seasons(db)
        if fixture_id is not None:
            fixture = found(
                repository.get_fixture_by_id(db, fixture_id), "Fixture not found"
            )
            if season_id is None:
                season_id = fixture.season_id
        if season_id is None and seasons:
            season_id = seasons[0].id
        selected = (
            repository.get_season_by_id(db, season_id)
            if season_id is not None
            else None
        )
        if season_id is not None:
            selected = found(selected, "Season not found")
        fixtures = (
            repository.list_fixtures_for_season(db, selected.id) if selected else []
        )
        first: Fixture | None
        if fixture_id is not None:
            first = found(
                next((f for f in fixtures if f.id == fixture_id), None),
                "Fixture not found",
            )
        else:
            first = fixtures[0] if fixtures else None
        return FixturesView(
            seasons=seasons,
            selected_season=selected,
            fixtures=fixtures,
            active_fixture=first,
            images=repository.list_fixture_images(db, first.id) if first else [],
            documents=(
                repository.list_fixture_documents(db, first.id) if first else []
            ),
        )

    def detail(self, fixture_id: int) -> FixtureDetail:
        """Return a fixture's detail panel.

        Raises:
            NotFoundError: If the fixture does not exist.
        """
        db = self._db
        fixture = found(
            repository.get_fixture_by_id(db, fixture_id), "Fixture not found"
        )
        return FixtureDetail(
            fixture=fixture,
            season=repository.get_season_by_id(db, fixture.season_id),
            images=repository.list_fixture_images(db, fixture_id),
            documents=repository.list_fixture_documents(db, fixture_id),
            has_results=repository.fixture_has_results(db, fixture_id),
        )

    def get_season(self, season_id: int) -> Season:
        """Return a season.

        Raises:
            NotFoundError: If the season does not exist.
        """
        return found(
            repository.get_season_by_id(self._db, season_id), "Season not found"
        )

    def season_or_none(self, season_id: int) -> Season | None:
        """Return a season, or None if it does not exist."""
        return repository.get_season_by_id(self._db, season_id)

    def get_fixture(self, fixture_id: int) -> Fixture:
        """Return a fixture.

        Raises:
            NotFoundError: If the fixture does not exist.
        """
        return found(
            repository.get_fixture_by_id(self._db, fixture_id), "Fixture not found"
        )

    def list_seasons(self) -> list[Season]:
        """Return every season, latest first."""
        return repository.list_seasons(self._db)

    def create_season(self, name: str) -> Season:
        """Create a season.

        Raises:
            ValidationError: If the name is blank.
            ConflictError: If a season with that name exists.
        """
        validated = SeasonCreate(name=name.strip())
        if not validated.name:
            raise ValidationError("Season name cannot be empty")
        try:
            return repository.create_season(self._db, validated.name)
        except (repository.IntegrityError, ValueError) as exc:
            raise ConflictError("A season with that name already exists") from exc

    def rename_season(self, season_id: int, name: str) -> None:
        """Rename the selected season."""
        self.get_season(season_id)
        if not name.strip():
            raise ValidationError("Season name cannot be empty")
        try:
            rename_season(self._db, season_id, name.strip())
        except (repository.IntegrityError, ValueError) as exc:
            raise ConflictError("A season with that name already exists") from exc

    def delete_season(self, season_id: int) -> None:
        """Delete an empty season.

        Raises:
            ConflictError: If the season still has fixtures.
        """
        try:
            repository.delete_season(self._db, season_id)
        except ValueError as exc:
            raise ConflictError(str(exc)) from exc

    def season_for_new_fixture(self, season_id: int) -> Season:
        """Return a season that still has room for another fixture.

        Raises:
            NotFoundError: If the season does not exist.
            ConflictError: If the season is already full.
        """
        season = self.get_season(season_id)
        count = repository.count_fixtures_for_season(self._db, season_id)
        if count >= MAX_FIXTURES_PER_SEASON and not season.is_archived:
            raise ConflictError(
                f"Season already has {count} fixtures "
                f"(maximum is {MAX_FIXTURES_PER_SEASON})."
            )
        return season

    def _coordinates(
        self, fixture: FixtureCreate, *, geocode_missing: bool
    ) -> tuple[float | None, float | None]:
        if not geocode_missing or fixture.latitude is not None or not fixture.address:
            return (fixture.latitude, fixture.longitude)
        coords = self._geocoder.geocode(fixture.address)
        return (coords[0], coords[1]) if coords else (None, None)

    def copy_sources(self) -> list[CopySourceGroup]:
        """Return every season's fixtures, latest season first."""
        groups = (
            CopySourceGroup(
                season=season,
                fixtures=repository.list_fixtures_for_season(self._db, season.id),
            )
            for season in repository.list_seasons(self._db)
        )
        return [group for group in groups if group.fixtures]

    def prefill_from(self, source_id: int, parts: list[str] | None = None) -> Fixture:
        """Return a source fixture with only the chosen *parts* kept.

        *parts* are any of ``COPY_PARTS``; ``None`` keeps everything. The date is
        always reset because a copy is a different race day.

        Raises:
            NotFoundError: If the source fixture does not exist.
        """
        chosen = frozenset(COPY_PARTS if parts is None else parts)
        return _prefill(self.get_fixture(source_id), chosen)

    def copy_parts_into(
        self, target_id: int, source_id: int, parts: list[str] | None = None
    ) -> Fixture:
        """Return a target round prefilled with selected parts from another round."""
        chosen = frozenset(COPY_PARTS if parts is None else parts)
        return _copy_parts(
            self.get_fixture(target_id), self.get_fixture(source_id), chosen
        )

    @contextmanager
    def _round_change(self) -> Iterator[list[str]]:
        """Commit a round change as a unit and clean up copied files on failure."""
        copied_files: list[str] = []
        self._db.execute("BEGIN")
        try:
            yield copied_files
            self._db.execute("COMMIT")
        except BaseException:
            try:
                self._db.execute("ROLLBACK")
            except Exception:
                _logger.exception("Could not roll back round changes")
            for filename in copied_files:
                try:
                    self._images.delete(filename)
                except Exception:
                    _logger.exception(
                        "Could not remove copied round image %s", filename
                    )
            raise

    def _copy_images(
        self, source_id: int, target_id: int, copied_files: list[str]
    ) -> None:
        for image in repository.list_fixture_images(self._db, source_id):
            filename = self._images.copy(image.filename)
            copied_files.append(filename)
            repository.create_fixture_image(self._db, target_id, filename)

    def _copy_races(self, source_id: int, target_id: int) -> dict[int, int]:
        """Clone missing races and connect matching copied schedule entries."""
        mapping: dict[int, int] = {}
        for source_race in repository.list_races_for_fixture(self._db, source_id):
            race = repository.get_race_by_name(self._db, target_id, source_race.name)
            if race is None:
                race = repository.create_race(
                    self._db,
                    target_id,
                    source_race.name,
                    display_order=source_race.display_order,
                )
            mapping[source_race.id] = race.id
        return mapping

    def create_fixture(
        self,
        season_id: int,
        form: FixtureForm,
        *,
        geocode_missing: bool = True,
        on_created: Callable[[Fixture], None] | None = None,
    ) -> Fixture:
        """Create a fixture, using supplied coordinates or geocoding its address.

        Raises:
            ValidationError: If the submitted details are invalid.
            InvalidRequestError: If only some what3words words are given.
            ConflictError: If the season is already full.
        """
        fixture = _validated_fixture(form)
        what3words = _what3words(fixture)
        latitude, longitude = self._coordinates(
            fixture, geocode_missing=geocode_missing
        )
        if (
            form.copy_maps or form.copy_races
        ) and form.copy_from_fixture_id is not None:
            self.get_fixture(form.copy_from_fixture_id)
        if form.round_number is not None and not self.get_season(season_id).is_archived:
            raise ValidationError("Explicit round numbers are for historical seasons")
        with self._round_change() as copied_files:
            try:
                created = repository.create_fixture(
                    self._db,
                    season_id=season_id,
                    title=fixture.title,
                    date=str(fixture.date),
                    location_name=fixture.location_name,
                    address=fixture.address,
                    timetable=fixture.timetable,
                    travel_instructions=fixture.travel_instructions,
                    latitude=latitude,
                    longitude=longitude,
                    what3words=what3words,
                    details=fixture.details,
                    round_number=form.round_number,
                )
            except (ValueError, repository.IntegrityError) as exc:
                raise ConflictError(
                    "That round number is already in use or the season is full"
                ) from exc
            if form.copy_maps and form.copy_from_fixture_id is not None:
                self._copy_images(form.copy_from_fixture_id, created.id, copied_files)
            if form.copy_races and form.copy_from_fixture_id is not None:
                mapping = self._copy_races(form.copy_from_fixture_id, created.id)
                repository.replace_timetable_items(
                    self._db,
                    created.id,
                    [
                        e.model_copy(
                            update={
                                "race_id": mapping.get(e.source_race_id)
                                if e.source_race_id
                                else e.race_id
                            }
                        )
                        for e in fixture.timetable
                    ],
                )
            result = self.get_fixture(created.id)
            if on_created is not None:
                on_created(result)
            return result

    def update_fixture(
        self,
        fixture_id: int,
        form: FixtureForm,
        *,
        geocode_missing: bool = True,
    ) -> Fixture:
        """Update a fixture, using supplied coordinates or geocoding its address.

        Raises:
            ValidationError: If the submitted details are invalid.
            InvalidRequestError: If only some what3words words are given.
            NotFoundError: If the fixture does not exist.
        """
        fixture = _validated_fixture(form)
        what3words = _what3words(fixture)
        latitude, longitude = self._coordinates(
            fixture, geocode_missing=geocode_missing
        )
        if (
            form.copy_maps or form.copy_races
        ) and form.copy_from_fixture_id is not None:
            self.get_fixture(form.copy_from_fixture_id)
        if (
            form.round_number is not None
            and not self.get_season(self.get_fixture(fixture_id).season_id).is_archived
        ):
            raise ValidationError("Explicit round numbers are for historical seasons")
        with self._round_change() as copied_files:
            try:
                updated = repository.update_fixture(
                    self._db,
                    fixture_id=fixture_id,
                    title=fixture.title,
                    date=str(fixture.date),
                    location_name=fixture.location_name,
                    address=fixture.address,
                    timetable=fixture.timetable,
                    travel_instructions=fixture.travel_instructions,
                    latitude=latitude,
                    longitude=longitude,
                    what3words=what3words,
                    details=fixture.details,
                    round_number=form.round_number,
                )
            except repository.IntegrityError as exc:
                raise ConflictError("That round number is already in use") from exc
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            updated = found(updated, "Fixture not found")
            if form.copy_maps and form.copy_from_fixture_id is not None:
                self._copy_images(form.copy_from_fixture_id, fixture_id, copied_files)
            if form.copy_races and form.copy_from_fixture_id is not None:
                mapping = self._copy_races(form.copy_from_fixture_id, fixture_id)
                repository.replace_timetable_items(
                    self._db,
                    fixture_id,
                    [
                        e.model_copy(
                            update={
                                "race_id": mapping.get(e.source_race_id)
                                if e.source_race_id
                                else e.race_id
                            }
                        )
                        for e in fixture.timetable
                    ],
                )
            return self.get_fixture(fixture_id)

    def delete_fixture(self, fixture_id: int, confirmed: bool = False) -> None:
        """Delete a round and recalculate its season atomically."""
        fixture = self.get_fixture(fixture_id)
        if repository.fixture_has_results(self._db, fixture_id) and not confirmed:
            raise ConflictError("Confirm deletion of this round and its results.")
        if repository.list_races_for_fixture(self._db, fixture_id):
            raise ConflictError(
                "Deleting a round with races is not yet supported safely."
            )
        if self._db.execute(
            "SELECT 1 FROM legacy_archive_documents WHERE fixture_id = ?", [fixture_id]
        ).fetchone():
            raise ConflictError("This round has published archive sources")
        repository.delete_fixture(self._db, fixture_id)
        recalculate_standings(self._db, fixture.season_id)

    def _gallery(self, fixture: Fixture | None, fixture_id: int) -> FixtureImages:
        return FixtureImages(
            fixture=fixture,
            season=(
                repository.get_season_by_id(self._db, fixture.season_id)
                if fixture
                else None
            ),
            images=repository.list_fixture_images(self._db, fixture_id),
        )

    def add_image(self, fixture_id: int, upload: UploadedFile) -> FixtureImages:
        """Store an uploaded image for a fixture.

        Raises:
            NotFoundError: If the fixture does not exist.
            InvalidRequestError: If the file is not a supported image.
            PayloadTooLargeError: If the image is too large.
        """
        fixture = self.get_fixture(fixture_id)
        filename = self._images.save(upload)
        repository.create_fixture_image(
            self._db, fixture_id=fixture_id, filename=filename
        )
        return self._gallery(fixture, fixture_id)

    def delete_image(self, fixture_id: int, image_id: int) -> FixtureImages:
        """Delete a fixture image record and its file."""
        fixture = repository.get_fixture_by_id(self._db, fixture_id)
        filename = repository.delete_fixture_image(self._db, image_id)
        if filename is not None:
            self._images.delete(filename)
        return self._gallery(fixture, fixture_id)
