"""Staff rich-text and external link routes."""

from typing import Annotated, Self

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from website.content import ADMIN_GUIDES, RULES_PAGE_SLUG
from website.models.forms import LinkForm
from website.services.content import get_guide
from website.web.api.competition import Input, Markup, Order, Partial, Text, Title
from website.web.api.models import Output, Page, Paging
from website.web.api.writes import Content, Create, write_lock
from website.web.deps import Links, Pages

router = APIRouter(prefix="/api/v1/staff", tags=["Staff content"])


class RichText(Input):
    """HTML content edited by staff."""

    content: Markup


class GuideOut(Output):
    """An existing administration guide."""

    slug: str
    title: str


class LinkOut(Output):
    """An external link as returned to staff."""

    id: int
    title: str
    url: str
    category: str
    description: str | None
    sort_order: int
    is_active: bool


class LinkInput(Input):
    """Fields accepted when creating a link."""

    title: Title
    url: Annotated[str, Field(min_length=1, max_length=2048)]
    category: Annotated[str, Field(min_length=1, max_length=48)]
    description: Text = ""
    sort_order: Order = 0
    is_active: bool = False


class LinkPatch(Partial):
    """Editable external link fields."""

    title: Title | None = None
    url: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    category: Annotated[str, Field(min_length=1, max_length=48)] | None = None
    description: Text | None = None
    sort_order: Order | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def has_values(self) -> Self:
        """Reject explicit null values."""
        if any(value is None for value in self.model_dump(exclude_unset=True).values()):
            raise ValueError("Link fields cannot be null")
        return self


@router.get("/rules-and-constitution")
def rules(_: Content, pages: Pages) -> RichText:
    """Read the current Rules and Constitution content."""
    return RichText(content=pages.rules())


@router.patch("/rules-and-constitution")
def update_rules(data: RichText, identity: Content, pages: Pages) -> RichText:
    """Update the league's existing Rules and Constitution."""
    with write_lock:
        pages.save_rules(data.content, identity.user.id)
        return RichText(content=pages.content(RULES_PAGE_SLUG))


@router.get("/administration/guides")
def guides(_: Content, paging: Paging) -> Page[GuideOut]:
    """List existing editable guides and their stable slugs."""
    return paging.page(
        [GuideOut.model_validate(guide) for guide in ADMIN_GUIDES.values()]
    )


@router.get("/administration/guides/{slug}")
def guide(slug: str, _: Content, pages: Pages) -> RichText:
    """Read the current guide content."""
    get_guide(slug)
    return RichText(content=pages.content(slug))


@router.patch("/administration/guides/{slug}")
def update_guide(
    slug: str, data: RichText, identity: Content, pages: Pages
) -> RichText:
    """Update an existing Administration guide."""
    get_guide(slug)
    with write_lock:
        pages.save(slug, data.content, identity.user.id)
        return RichText(content=pages.content(slug))


@router.get("/links")
def links(_: Content, service: Links, paging: Paging) -> Page[LinkOut]:
    """List active and inactive links for editing."""
    return paging.page(
        [
            LinkOut.model_validate(row)
            for row in sorted(service.list_links(), key=lambda row: row.id)
        ]
    )


@router.get("/links/{link_id}")
def link(link_id: int, _: Content, service: Links) -> LinkOut:
    """Get a link by its stable identifier."""
    return LinkOut.model_validate(service.get(link_id))


@router.post("/links", status_code=201, response_model=LinkOut)
def create_link(
    data: LinkInput, _: Content, service: Links, create: Create, response: Response
) -> LinkOut | JSONResponse:
    """Create an external link."""
    return create.create(
        data.model_dump(),
        lambda item: f"/api/v1/staff/links/{item.id}",
        lambda: LinkOut.model_validate(
            service.create(LinkForm(**data.model_dump()), honour_active_flag=True)
        ),
        response,
    )


@router.patch("/links/{link_id}")
def update_link(link_id: int, data: LinkPatch, _: Content, service: Links) -> LinkOut:
    """Update only the provided link fields."""
    with write_lock:
        current = LinkOut.model_validate(service.get(link_id)).model_dump(
            exclude={"id"}
        )
        current["description"] = current["description"] or ""
        form = LinkForm(**{**current, **data.model_dump(exclude_unset=True)})
        return LinkOut.model_validate(service.update(link_id, form))
