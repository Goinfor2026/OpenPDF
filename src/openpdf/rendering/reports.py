from __future__ import annotations

from typing import TypedDict


class MissingIssue(TypedDict):
    page_index: int
    label: str
    reason: str


class RenderReport(TypedDict):
    total_items: int
    target_boxes_drawn: int
    callouts_drawn: int
    arrows_drawn: int
    missing_callouts: list[MissingIssue]
    missing_arrows: list[MissingIssue]


def init_render_report() -> RenderReport:
    return {
        "total_items": 0,
        "target_boxes_drawn": 0,
        "callouts_drawn": 0,
        "arrows_drawn": 0,
        "missing_callouts": [],
        "missing_arrows": [],
    }
