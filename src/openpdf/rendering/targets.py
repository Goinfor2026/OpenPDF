from __future__ import annotations

import fitz

from ..models import FieldDetection


def target_rect_from_norm(item: FieldDetection, page_rect: fitz.Rect) -> fitz.Rect | None:
    if item.bbox_norm is None:
        return None
    x0 = max(0.0, min(page_rect.width, item.bbox_norm.x0 * page_rect.width))
    y0 = max(0.0, min(page_rect.height, item.bbox_norm.y0 * page_rect.height))
    x1 = max(0.0, min(page_rect.width, item.bbox_norm.x1 * page_rect.width))
    y1 = max(0.0, min(page_rect.height, item.bbox_norm.y1 * page_rect.height))
    if x1 <= x0 or y1 <= y0:
        return None
    return fitz.Rect(x0, y0, x1, y1)


def sort_items_for_layout(items: list[tuple[FieldDetection, fitz.Rect]]) -> list[tuple[FieldDetection, fitz.Rect]]:
    pri = {"journal name": 0, "conference name": 0, "authors": 1, "paper title": 2}
    return sorted(items, key=lambda x: pri.get(x[0].label.strip().lower(), 99))
