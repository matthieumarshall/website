"""Administration document sections and uploads."""

import logging
import re
from collections.abc import Callable

from website import repository
from website.db import Connection, transaction
from website.errors import InvalidRequestError
from website.models import AdministrationDocument, AdministrationSection
from website.models.forms import AdministrationSectionForm
from website.repository import administration as documents_repo
from website.services._common import found
from website.services.compression import shrink_document
from website.services.uploads import FileStore, UploadedFile

_logger = logging.getLogger(__name__)
_SLUG_PATTERN = re.compile(r"^[a-z0-9-]+$")


class AdministrationService:
    """Manage document sections and the files stored in them."""

    def __init__(self, db: Connection, document_store: FileStore) -> None:
        """Bind the service to a database and the document file store."""
        self._db = db
        self._documents = document_store

    def sections(self) -> list[AdministrationSection]:
        """Return every section with its documents."""
        return repository.list_administration_sections(self._db)

    def create_section(self, form: AdministrationSectionForm) -> AdministrationSection:
        """Add a section at the end of the list.

        Raises:
            InvalidRequestError: If the slug or title is invalid, or the slug
                is already used.
        """
        slug = form.slug.strip().lower()
        if not _SLUG_PATTERN.match(slug):
            raise InvalidRequestError(
                "Slug must contain only lowercase letters, digits, and hyphens."
            )
        title = form.title.strip()
        if not title:
            raise InvalidRequestError("Title is required.")
        try:
            return repository.create_administration_section(
                self._db,
                slug=slug,
                title=title,
                description=form.description.strip(),
                sort_order=len(self.sections()),
            )
        except repository.IntegrityError as exc:
            _logger.exception("Failed to create administration section (slug=%s)", slug)
            raise InvalidRequestError(
                "A section with that slug already exists."
            ) from exc

    def update_section(
        self, section_id: int, title: str | None, description: str | None
    ) -> AdministrationSection:
        """Edit section details while preserving its slug."""
        section = found(
            repository.get_administration_section(self._db, section_id),
            "Section not found",
        )
        title = section.title if title is None else title.strip()
        if not title:
            raise InvalidRequestError("Title is required.")
        description = (
            section.description if description is None else description.strip()
        )
        return documents_repo.update_administration_section(
            self._db, section_id, title, description
        )

    def delete_section(self, section_id: int) -> None:
        """Delete an empty section.

        Raises:
            InvalidRequestError: If the section still has documents.
        """
        try:
            repository.delete_administration_section(self._db, section_id)
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from exc

    def upload_document(
        self,
        section_id: int,
        display_name: str,
        upload: UploadedFile,
        uploaded_by_id: int | None,
        *,
        on_created: Callable[[AdministrationDocument], None] | None = None,
    ) -> AdministrationDocument:
        """Store a document in a section, listed first.

        Raises:
            NotFoundError: If the section does not exist.
            InvalidRequestError: If the name is blank or the file type is not allowed.
            PayloadTooLargeError: If the file is too large.
        """
        section = found(
            repository.get_administration_section(self._db, section_id),
            "Section not found",
        )
        suffix = self._documents.check(upload)
        name = display_name.strip()
        if not name:
            raise InvalidRequestError("Display name is required.")
        filename = self._documents.save_bytes(
            shrink_document(upload.data, suffix), suffix, subdirectory=section.slug
        )
        try:
            with transaction(self._db):
                document = repository.create_administration_document(
                    self._db,
                    section_id=section_id,
                    display_name=name,
                    filename=filename,
                    file_type=suffix.lstrip(".").upper(),
                    sort_order=len(section.documents),
                    uploaded_by_id=uploaded_by_id,
                )
                if on_created is not None:
                    on_created(document)
        except BaseException:
            self._remove_file(filename, section.slug)
            raise
        return document

    def _remove_file(self, filename: str, section_slug: str) -> None:
        try:
            self._documents.delete(filename, subdirectory=section_slug)
        except OSError:
            _logger.exception("Could not clean up administration file %s", filename)

    def document(self, doc_id: int) -> AdministrationDocument:
        """Return the existing document for an API caller."""
        return found(
            documents_repo.get_administration_document(self._db, doc_id),
            "Document not found",
        )

    def update_document(
        self,
        doc_id: int,
        display_name: str | None,
        upload: UploadedFile | None,
        actor_id: int,
    ) -> AdministrationDocument:
        """Rename or replace the file, rolling back to the old document on failure."""
        current = self.document(doc_id)
        section = found(
            repository.get_administration_section(self._db, current.section_id),
            "Section not found",
        )
        name = current.display_name if display_name is None else display_name.strip()
        if not name:
            raise InvalidRequestError("Display name is required.")
        filename, file_type = current.filename, current.file_type
        if upload is not None:
            suffix = self._documents.check(upload)
            filename = self._documents.save_bytes(
                shrink_document(upload.data, suffix), suffix, section.slug
            )
            file_type = suffix.lstrip(".").upper()
        try:
            with transaction(self._db):
                updated = documents_repo.update_administration_document(
                    self._db,
                    current.model_copy(update={"display_name": name}),
                    filename,
                    file_type,
                    actor_id,
                )
        except BaseException:
            if upload is not None:
                self._remove_file(filename, section.slug)
            raise
        if upload is not None:
            self._remove_file(current.filename, section.slug)
        return updated

    def delete_document(self, doc_id: int) -> None:
        """Delete a document record and its file (if any)."""
        deleted = repository.delete_administration_document(self._db, doc_id)
        if deleted is not None:
            self._documents.delete(deleted.filename, subdirectory=deleted.section_slug)
