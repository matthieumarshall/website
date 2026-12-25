"""Public content managed by staff: external links, divisions and winners."""

from pydantic import BaseModel, ConfigDict


class ExternalLink(BaseModel):
    """A curated link to an external website."""

    model_config = ConfigDict(frozen=True)

    id: int
    title: str
    url: str
    category: str
    description: str | None
    sort_order: int
    is_active: bool


class DivisionAssignment(BaseModel):
    """A club placed in a division for a season and gender."""

    model_config = ConfigDict(frozen=True)

    id: int
    season_id: int
    season_name: str
    club_id: int
    club_name: str
    gender: str
    division: int


class DivisionMember(BaseModel):
    """A club as displayed inside a division table."""

    model_config = ConfigDict(frozen=True)

    assignment_id: int
    club_id: int
    name: str
    website_url: str | None


# Preserve distinct combined junior awards and the original junior/senior split.
_WINNER_LABELS = {
    "SM": "Senior Men",
    "SW": "Senior Women",
    "U13 Boys": "U13B",
    "U13 Girls": "U13G",
    "U15 Boys": "U15B",
    "U15 Girls": "U15G",
    "U17 Boys": "U17M",
    "U17 Girls": "U17W",
    "U17 Men": "U17M",
    "U17 Women": "U17W",
    "U17B": "U17M",
    "U17G": "U17W",
    "U13/U15 Girls": "U13G/U15G",
    "U15/U17 Boys": "U15B/U17M",
    "U15/U17 Girls": "U15G/U17W",
    "U15 & U17 Boys": "U15B/U17M",
    "U15 & U17 Girls": "U15G/U17W",
    "MensOverall": "Men's Overall",
    "WomensOverall": "Women's Overall",
    "Mens Overall": "Men's Overall",
    "Womens Overall": "Women's Overall",
    "Overall Men": "Men's Overall",
    "Overall Women": "Women's Overall",
    "Men's Teams - Division 1": "Division 1 Men",
    "Women's Teams - Division 1": "Division 1 Women",
    "Men ? First Division": "Division 1 Men",
    "Men ? Second Division": "Division 2 Men",
}


# The prize lists and final standings sometimes use different labels for
# the same age band. The older women's bands start at 35, the newer at 40.
_AGE_BANDS = {
    "V1 (40-49) Men": "Men 40-49",
    "V2 (50-59) Men": "Men 50-59",
    "V3 (60-69) Men": "Men 60-69",
    "V4 (70+) Men": "Men 70+",
    "V1 (35-44) Women": "Women 35-44",
    "V2 (45-54) Women": "Women 45-54",
    "V3 (55-64) Women": "Women 55-64",
    "V4 (65+) Women": "Women 65+",
    "Vet 35 Women": "Women 35-44",
    "Vet 45 Women": "Women 45-54",
    "MV40": "Men 40-49",
    "MV50": "Men 50-59",
    "MV60": "Men 60-69",
    "MV70": "Men 70+",
    "WV40": "Women 40-49",
    "WV50": "Women 50-59",
    "WV60": "Women 60-69",
    "WV70": "Women 70+",
    "V40M": "Men 40-49",
    "V50M": "Men 50-59",
    "V60M": "Men 60-69",
    "V70M": "Men 70+",
    "V35W": "Women 35-44",
    "V45W": "Women 45-54",
    "V55W": "Women 55-64",
    "V65W": "Women 65+",
}


class _Winner(BaseModel):
    """Fields shared by published winners and staff records."""

    model_config = ConfigDict(frozen=True)

    season_id: int
    season_name: str
    winner_type: str
    category: str
    winner_name: str
    club: str | None
    total_score: int | None
    note: str | None

    @property
    def display_category(self) -> str:
        """Use consistent Past Winners labels and keep the source key for editing."""
        if self.category.startswith(("SM Division ", "SW Division ")):
            code, division = self.category.split(" ", 1)
            return f"{_WINNER_LABELS[code]} {division}"
        if self.category in _WINNER_LABELS:
            return _WINNER_LABELS[self.category]
        if self.winner_type == "team":
            return self.category
        category = self.category.replace("(V", "(")
        # Early final tables end at MV60. They give no upper age for it.
        if category == "MV60" and self.season_name[:4] < "2019":
            return self.category
        return _AGE_BANDS.get(category, self.category)


class WinnerOverride(_Winner):
    """An administrative correction or addition to the published winners."""

    id: int
    mode: str
    is_active: bool
    updated_by_id: int | None


class PublicWinner(_Winner):
    """A category winner as shown on the public Past Winners page."""

    is_override: bool = False
    override_id: int | None = None
    note: str | None = None
