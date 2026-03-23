from __future__ import annotations

import base64
import shutil
from pathlib import Path
from typing import Any, Callable

import fitz

from .models import ExtractionResult, FieldDetection, PageImage
from .rendering.arrows import draw_arrows_for_page
from .rendering.callouts import build_callout_text, draw_callout_text, place_callout_with_fallback, place_summary_callout
from .rendering.common import point_to_norm_list, rect_to_norm_list
from .rendering.reports import RenderReport, init_render_report
from .rendering.targets import sort_items_for_layout, target_rect_from_norm


def _ensure_layout(item: FieldDetection) -> dict[str, Any]:
    if item.layout is None:
        item.layout = {}
    return item.layout


def _degree_summary_text(items: list[FieldDetection]) -> str:
    for item in items:
        if item.label.strip().lower() == "degree type":
            return str(item.enrichment.get("degree_summary", "") if item.enrichment else "").strip()
    return ""


def _work_cert_summary_text(items: list[FieldDetection]) -> str:
    for item in items:
        if item.label.strip().lower() in {"employee name", "employer", "job title", "time information"}:
            return str(item.enrichment.get("work_cert_summary", "") if item.enrichment else "").strip()
    return ""


def _project_time_summary_text(items: list[FieldDetection]) -> str:
    for item in items:
        if item.label.strip().lower() in {"authors", "project name", "project source", "time information"}:
            return str(item.enrichment.get("project_time_summary", "") if item.enrichment else "").strip()
    return ""


def render_pages_to_base64(input_pdf: Path, dpi: int, max_pages: int = 1) -> list[PageImage]:
    doc = fitz.open(str(input_pdf))
    pages: list[PageImage] = []
    for idx, page in enumerate(doc):
        if max_pages > 0 and idx >= max_pages:
            break
        pix = page.get_pixmap(dpi=dpi)
        pages.append(
            PageImage(
                page_index=idx,
                width=pix.width,
                height=pix.height,
                image_b64=base64.b64encode(pix.tobytes("png")).decode("ascii"),
            )
        )
    doc.close()
    return pages


def draw_boxes_on_pdf(
    *,
    input_pdf: Path,
    output_pdf: Path,
    extraction: ExtractionResult,
    box_color: tuple[float, float, float],
    box_width: float,
    text_style: dict[str, Any] | None = None,
    layout_cfg: dict[str, Any] | None = None,
    arrow_cfg: dict[str, Any] | None = None,
    callout_text_builder: Callable[[FieldDetection], str] | None = None,
    draw_callouts: bool = True,
    draw_arrows: bool = True,
) -> tuple[Path, RenderReport]:
    text_style = text_style or {}
    layout_cfg = layout_cfg or {}
    arrow_cfg = arrow_cfg or {}

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(input_pdf, output_pdf)
    doc = fitz.open(str(output_pdf))

    by_page: dict[int, list[FieldDetection]] = {}
    for item in extraction.items:
        if not 0 <= item.page_index < doc.page_count:
            continue
        if item.label.strip().lower() == "time information" and str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower() == "other":
            continue
        if item.bbox_norm is None and item.kind != "floating":
            continue
        by_page.setdefault(item.page_index, []).append(item)

    report = init_render_report()

    for page_idx, items in by_page.items():
        page = doc.load_page(page_idx)
        page_rect = page.rect

        targets: list[tuple[FieldDetection, fitz.Rect]] = []
        for it in items:
            if it.kind == "obstacle":
                continue
            report["total_items"] += 1
            lay = _ensure_layout(it)
            rect = target_rect_from_norm(it, page_rect)
            if rect is None:
                if it.kind == "floating":
                    continue
                lay["render_status"] = "missing_target"
                report["missing_callouts"].append(
                    {"page_index": page_idx, "label": it.label, "reason": "missing_or_invalid_bbox"}
                )
                continue

            targets.append((it, rect))
            lay["target_bbox_norm"] = rect_to_norm_list(rect, page_rect)
            page.draw_rect(rect, color=box_color, width=box_width)
            report["target_boxes_drawn"] += 1

        callouts: list[tuple[FieldDetection, fitz.Rect, fitz.Rect]] = []
        placed_rects: list[fitz.Rect] = []
        all_target_rects = [rect for _, rect in targets]
        soft_obstacle_rects = [
            rect
            for it in items
            if it.kind == "obstacle"
            for rect in [target_rect_from_norm(it, page_rect)]
            if rect is not None
        ]
        paper_title_target_rect = next(
            (rect for item, rect in targets if item.label.strip().lower() == "paper title"),
            None,
        )

        if draw_callouts:
            for it, target_rect in sort_items_for_layout(targets):
                text = callout_text_builder(it) if callout_text_builder is not None else build_callout_text(it)
                if not text:
                    report["missing_callouts"].append(
                        {"page_index": page_idx, "label": it.label, "reason": "empty_callout_text"}
                    )
                    continue

                style_for_item = dict(text_style)
                if it.label.strip().lower() in {"journal name", "conference name"}:
                    journal_max_width = style_for_item.get("journal_max_width")
                    if journal_max_width is not None:
                        try:
                            style_for_item["max_width"] = float(journal_max_width)
                        except (TypeError, ValueError):
                            pass

                placed, lines, resolved_style = place_callout_with_fallback(
                    page_rect=page_rect,
                    target_rect=target_rect,
                    text=text,
                    text_style=style_for_item,
                    placed_callouts=placed_rects,
                    all_targets=all_target_rects,
                    soft_obstacles=soft_obstacle_rects,
                    layout_cfg=layout_cfg,
                    field_label=it.label,
                    paper_title_target_rect=paper_title_target_rect,
                )
                if placed is None:
                    lay = _ensure_layout(it)
                    lay["callout_bbox_norm"] = None
                    lay["arrow"] = {"start_norm": None, "end_norm": None, "polyline_norm": []}
                    lay["render_status"] = "missing_callout"
                    report["missing_callouts"].append(
                        {"page_index": page_idx, "label": it.label, "reason": "no_valid_callout_position"}
                    )
                    continue

                placed_rects.append(placed)
                lay = _ensure_layout(it)
                lay["callout_bbox_norm"] = rect_to_norm_list(placed, page_rect)
                callouts.append((it, target_rect, placed))
                page.draw_rect(placed, color=box_color, width=box_width, fill=(1, 1, 1))
                draw_callout_text(page=page, rect=placed, lines=lines, color=box_color, text_style=resolved_style)
                report["callouts_drawn"] += 1

        arrow_paths_by_item: dict[int, list[fitz.Point]] = {}
        if draw_arrows and callouts:
            arrows_count, missing_arrows, arrow_paths_by_item = draw_arrows_for_page(
                page=page,
                pairs=callouts,
                all_boxes=all_target_rects + [cr for _, _, cr in callouts],
                color=box_color,
                arrow_cfg=arrow_cfg,
            )
            report["arrows_drawn"] += arrows_count
            report["missing_arrows"].extend(
                {"page_index": page_idx, "label": issue["label"], "reason": issue["reason"]} for issue in missing_arrows
            )

        for it, _, _ in callouts:
            lay = _ensure_layout(it)
            pts = arrow_paths_by_item.get(id(it))
            if not pts:
                lay["arrow"] = {"start_norm": None, "end_norm": None, "polyline_norm": []}
                if lay.get("render_status") != "missing_callout":
                    lay["render_status"] = "missing_arrow"
                continue
            lay["arrow"] = {
                "start_norm": point_to_norm_list(pts[0], page_rect),
                "end_norm": point_to_norm_list(pts[-1], page_rect),
                "polyline_norm": [point_to_norm_list(p, page_rect) for p in pts],
            }
            lay["render_status"] = "ok"

        summary_text = _degree_summary_text(items)
        if draw_callouts and extraction.document_type == "degree" and summary_text:
            summary_style = dict(text_style)
            journal_max_width = summary_style.get("journal_max_width")
            if journal_max_width is not None:
                try:
                    summary_style["max_width"] = float(journal_max_width)
                except (TypeError, ValueError):
                    pass
            summary_rect, summary_lines, summary_style = place_summary_callout(
                page_rect=page_rect,
                text=summary_text,
                text_style=summary_style,
                placed_callouts=placed_rects,
                all_targets=all_target_rects,
                layout_cfg=layout_cfg,
            )
            if summary_rect is not None:
                placed_rects.append(summary_rect)
                page.draw_rect(summary_rect, color=box_color, width=box_width, fill=(1, 1, 1))
                draw_callout_text(page=page, rect=summary_rect, lines=summary_lines, color=box_color, text_style=summary_style)
                report["callouts_drawn"] += 1

        work_cert_summary = _work_cert_summary_text(items)
        if draw_callouts and extraction.document_type == "work_cert" and page_idx == 0 and work_cert_summary:
            summary_style = dict(text_style)
            journal_max_width = summary_style.get("journal_max_width")
            if journal_max_width is not None:
                try:
                    summary_style["max_width"] = float(journal_max_width)
                except (TypeError, ValueError):
                    pass
            summary_rect, summary_lines, summary_style = place_summary_callout(
                page_rect=page_rect,
                text=work_cert_summary,
                text_style=summary_style,
                placed_callouts=placed_rects,
                all_targets=all_target_rects,
                layout_cfg=layout_cfg,
            )
            if summary_rect is not None:
                placed_rects.append(summary_rect)
                page.draw_rect(summary_rect, color=box_color, width=box_width, fill=(1, 1, 1))
                draw_callout_text(page=page, rect=summary_rect, lines=summary_lines, color=box_color, text_style=summary_style)
                report["callouts_drawn"] += 1

        project_time_summary = _project_time_summary_text(items)
        if draw_callouts and extraction.document_type == "project" and page_idx == 0 and project_time_summary:
            summary_style = dict(text_style)
            journal_max_width = summary_style.get("journal_max_width")
            if journal_max_width is not None:
                try:
                    summary_style["max_width"] = float(journal_max_width)
                except (TypeError, ValueError):
                    pass
            summary_rect, summary_lines, summary_style = place_summary_callout(
                page_rect=page_rect,
                text=project_time_summary,
                text_style=summary_style,
                placed_callouts=placed_rects,
                all_targets=all_target_rects,
                layout_cfg=layout_cfg,
            )
            if summary_rect is not None:
                placed_rects.append(summary_rect)
                page.draw_rect(summary_rect, color=box_color, width=box_width, fill=(1, 1, 1))
                draw_callout_text(page=page, rect=summary_rect, lines=summary_lines, color=box_color, text_style=summary_style)
                report["callouts_drawn"] += 1

    doc.saveIncr()
    doc.close()
    return output_pdf, report
