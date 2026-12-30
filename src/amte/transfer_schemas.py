"""Schemas for assessment archive exports and bulk imports."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from amte.schemas import AssessmentSpec


class ItemExport(BaseModel):
    amte_export: Literal[1] = 1
    item_id: str
    version: int
    exported_at: str
    spec: AssessmentSpec


class ItemsExport(BaseModel):
    amte_export: Literal[1] = 1
    exported_at: str
    items: list[ItemExport]


class ImportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    spec: AssessmentSpec


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ImportItem] = Field(min_length=1, max_length=200)


class ImportResult(BaseModel):
    created: list[str]
    skipped: list[str]
