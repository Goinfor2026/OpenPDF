from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BoxNorm:
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class FieldDetection:
    label: str
    text: str
    text_en: str
    page_index: int
    bbox_norm: BoxNorm | None
    text_zh: str = ""
    kind: str = "target"
    enrichment: dict[str, Any] = field(default_factory=dict)
    layout: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtractionResult:
    document_type: str
    items: list[FieldDetection]
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PageImage:
    page_index: int
    width: int
    height: int
    image_b64: str
