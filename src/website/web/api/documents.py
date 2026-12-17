"""Staff administration sections and document uploads."""

import hashlib
from collections.abc import Callable
from typing import Annotated, Self

from fastapi import APIRouter, File, Form, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool

from website.models import AdministrationSection
from website.models.forms import AdministrationSectionForm
from website.services._common import found
from website.services.api_uploads import scan_upload
from website.web.api.competition import Input, Partial, Text, Title
from website.web.api.models import Output, Page, Paging
from website.web.api.writes import Create, Documents, write_lock
from website.web.deps import Administration, DocumentStoreDep, SettingsDep
from website.web.uploads import read_upload

router = APIRouter(prefix="/api/v1/staff/administration", tags=["Staff documents"])


class SectionOut(Output):
    """A document section as returned to staff."""

    id: int
    slug: str
    title: str
    description: str
    sort_order: int


class DocumentOut(Output):
    """A document and the URL of its current file."""

    id: int
    section_id: int
    display_name: str
    href: str
    file_type: str
    sort_order: int


class SectionInput(Input):
    """Fields accepted when creating a document section."""

    slug: Annotated[str, Field(pattern=r"^[a-z0-9-]+$", min_length=1, max_length=80)]
    title: Title
    description: Text = ""


class SectionPatch(Partial):
    """Editable text on a document section."""

    title: Title | None = None
    description: Text | None = None

    @model_validator(mode="after")
    def has_values(self) -> Self:
        """Reject explicit null values."""
        if any(value is None for value in self.model_dump(exclude_unset=True).values()):
            raise ValueError("Section fields cannot be null")
        return self


class DocumentPatch(Input):
    """The editable display name of a document."""

    display_name: Title


def _section(section_id: int, service: Administration) -> AdministrationSection:
    return found(
        next(
            (section for section in service.sections() if section.id == section_id),
            None,
        ),
        "Section not found",
    )


@router.get("/sections")
def sections(_: Documents, service: Administration, paging: Paging) -> Page[SectionOut]:
    """List the document sections."""
    return paging.page(
        [SectionOut.model_validate(section) for section in service.sections()]
    )


@router.get("/sections/{section_id}")
def section(section_id: int, _: Documents, service: Administration) -> SectionOut:
    """Read one document section."""
    return SectionOut.model_validate(_section(section_id, service))


@router.post("/sections", status_code=201, response_model=SectionOut)
def create_section(
    data: SectionInput,
    _: Documents,
    service: Administration,
    create: Create,
    response: Response,
) -> SectionOut | JSONResponse:
    """Create a section with a stable slug."""
    return create.create(
        data.model_dump(),
        lambda item: f"/api/v1/staff/administration/sections/{item.id}",
        lambda: SectionOut.model_validate(
            service.create_section(AdministrationSectionForm(**data.model_dump()))
        ),
        response,
    )


@router.patch("/sections/{section_id}")
def update_section(
    section_id: int, data: SectionPatch, _: Documents, service: Administration
) -> SectionOut:
    """Edit a section title or description."""
    with write_lock:
        return SectionOut.model_validate(
            service.update_section(section_id, data.title, data.description)
        )


@router.get("/sections/{section_id}/documents")
def documents(
    section_id: int, _: Documents, service: Administration, paging: Paging
) -> Page[DocumentOut]:
    """List the documents in a section."""
    return paging.page(
        [
            DocumentOut.model_validate(doc)
            for doc in _section(section_id, service).documents
        ]
    )


@router.get("/documents/{document_id}")
def document(document_id: int, _: Documents, service: Administration) -> DocumentOut:
    """Read a document's metadata."""
    return DocumentOut.model_validate(service.document(document_id))


@router.post(
    "/sections/{section_id}/documents", status_code=201, response_model=DocumentOut
)
async def create_document(  # noqa: PLR0913
    section_id: int,
    display_name: Annotated[str, Form(min_length=1, max_length=200)],
    file: Annotated[UploadFile, File()],
    identity: Documents,
    service: Administration,
    store: DocumentStoreDep,
    settings: SettingsDep,
    create: Create,
    response: Response,
) -> DocumentOut | JSONResponse:
    """Scan and publish a document in the specified section."""
    upload = await read_upload(file, store)
    fingerprint = [
        display_name.strip(),
        store.check(upload),
        hashlib.sha256(upload.data).hexdigest(),
    ]

    def apply(remember: Callable[[DocumentOut], None]) -> DocumentOut:
        result = service.upload_document(
            section_id,
            display_name,
            upload,
            identity.user.id,
            on_created=lambda item: remember(DocumentOut.model_validate(item)),
        )
        return DocumentOut.model_validate(result)

    def create_scanned() -> DocumentOut | JSONResponse:
        return create.with_commit_hook(
            fingerprint,
            lambda item: f"/api/v1/staff/administration/documents/{item.id}",
            apply,
            response,
            prepare=lambda: scan_upload(upload, store, settings.api_document_scanner),
        )

    return await run_in_threadpool(create_scanned)


@router.patch("/documents/{document_id}")
def rename_document(
    document_id: int, data: DocumentPatch, identity: Documents, service: Administration
) -> DocumentOut:
    """Edit the display name without replacing the file."""
    with write_lock:
        return DocumentOut.model_validate(
            service.update_document(
                document_id, data.display_name, None, identity.user.id
            )
        )


@router.patch("/documents/{document_id}/file")
async def replace_document(
    document_id: int,
    file: Annotated[UploadFile, File()],
    identity: Documents,
    service: Administration,
    store: DocumentStoreDep,
    settings: SettingsDep,
    display_name: Annotated[str | None, Form(min_length=1, max_length=200)] = None,
) -> DocumentOut:
    """Replace a document file and optionally its display name."""
    upload = await read_upload(file, store)

    def apply() -> DocumentOut:
        scan_upload(upload, store, settings.api_document_scanner)
        with write_lock:
            return DocumentOut.model_validate(
                service.update_document(
                    document_id, display_name, upload, identity.user.id
                )
            )

    return await run_in_threadpool(apply)
