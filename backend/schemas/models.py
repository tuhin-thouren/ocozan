"""Strict Pydantic v2 request schemas."""
import re
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from ..auth.security import is_valid_email, normalize_email

_SAFE_IMAGE_RE = re.compile(r"^(https?://|/api/media/\d+$)", re.IGNORECASE)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, str_strip_whitespace=True)


class SignupRequest(_StrictModel):
    full_name: str = Field(min_length=2, max_length=120, validation_alias=AliasChoices("full_name", "name"))
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    confirm_password: str | None = Field(default=None, max_length=256)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        email = normalize_email(v)
        if not is_valid_email(email):
            raise ValueError("Please provide a valid email address.")
        return email


class LoginRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return normalize_email(v)


def _validate_images(items: list[str]) -> list[str]:
    cleaned = []
    for url in items:
        u = (url or "").strip()
        if not u:
            continue
        if not _SAFE_IMAGE_RE.match(u):
            raise ValueError("Images must be http(s) URLs or uploaded Ocozan media paths.")
        cleaned.append(u)
    return cleaned


class PropertyCreate(_StrictModel):
    title: str = Field(min_length=2, max_length=180)
    city: str = Field(min_length=2, max_length=100)
    neighborhood: str = Field(default="", max_length=120)
    property_type: str = Field(default="apartment", max_length=50)
    price: float = Field(gt=0, le=1_000_000_000)
    bedrooms: int = Field(ge=0, le=50)
    bathrooms: float = Field(ge=0, le=50)
    area_sqft: float = Field(gt=0, le=5_000_000, validation_alias=AliasChoices("area_sqft", "sqft"))
    status: Literal["available", "reserved", "sold"] = "available"
    description: str = Field(default="", max_length=5000)
    amenities: list[str] = Field(default_factory=list, max_length=50)
    images: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("images")
    @classmethod
    def check_images(cls, items: list[str]) -> list[str]:
        return _validate_images(items)


class PropertyUpdate(_StrictModel):
    title: str | None = Field(default=None, min_length=2, max_length=180)
    city: str | None = Field(default=None, min_length=2, max_length=100)
    neighborhood: str | None = Field(default=None, max_length=120)
    property_type: str | None = Field(default=None, max_length=50)
    price: float | None = Field(default=None, gt=0, le=1_000_000_000)
    bedrooms: int | None = Field(default=None, ge=0, le=50)
    bathrooms: float | None = Field(default=None, ge=0, le=50)
    area_sqft: float | None = Field(default=None, gt=0, le=5_000_000, validation_alias=AliasChoices("area_sqft", "sqft"))
    status: Literal["available", "reserved", "sold"] | None = None
    description: str | None = Field(default=None, max_length=5000)
    amenities: list[str] | None = Field(default=None, max_length=50)
    images: list[str] | None = Field(default=None, max_length=20)

    @field_validator("images")
    @classmethod
    def check_images(cls, items: list[str] | None) -> list[str] | None:
        return None if items is None else _validate_images(items)


class MediaUploadRequest(_StrictModel):
    filename: str = Field(min_length=1, max_length=180)
    data_base64: str = Field(min_length=10, max_length=4_500_000)


class InquiryCreate(_StrictModel):
    full_name: str = Field(min_length=2, max_length=120, validation_alias=AliasChoices("full_name", "name"))
    email: str = Field(min_length=3, max_length=254)
    phone: str | None = Field(default=None, max_length=40)
    inquiry_type: str = Field(default="general", max_length=60)
    message: str = Field(min_length=3, max_length=3000)
    property_id: int | None = Field(default=None, ge=1)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        email = normalize_email(v)
        if not is_valid_email(email):
            raise ValueError("Please provide a valid email address.")
        return email


class InquiryStatusUpdate(_StrictModel):
    status: Literal["new", "contacted", "scheduled", "closed"]


class UserUpdateRequest(_StrictModel):
    is_active: bool | None = None
    role: Literal["user", "staff"] | None = None


class AIChatRequest(_StrictModel):
    message: str = Field(min_length=1, max_length=1500)
    session_id: str = Field(default="default", min_length=1, max_length=120)


class AISettingsUpdate(_StrictModel):
    system_prompt: str | None = Field(default=None, min_length=10, max_length=4000)
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100_000)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=600)
