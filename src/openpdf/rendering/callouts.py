from __future__ import annotations

import os
from typing import Any

import fitz

from ..models import FieldDetection
from .common import EPS, center, dist, in_page, rect_overlap_area, rect_overlap_positive, segment_hits_rect_interior


def build_callout_text(item: FieldDetection) -> str:
    label = item.label.strip().lower()
    enrich = item.enrichment or {}
    if label == "authors":
        t = item.text.strip()
        for sep in ("\u00b7", "\u2022", "\u30fb", "\u8def"):
            t = t.replace(sep, " \u8def ")
        while "  " in t:
            t = t.replace("  ", " ")
        return t
    if label == "journal name":
        return f"\u671f\u520a\uff1a{item.text.strip()}\n\u5f71\u54cd\u56e0\u5b50\uff1a{str(enrich.get('impact_factor', '')).strip()}"
    if label == "paper title":
        return (
            f"\u9898\u76ee\uff1a{item.text.strip()}\n"
            f"\u5f15\u7528\u6570\uff1a{str(enrich.get('citation_count', '')).strip()}\n"
            f"\u5377\u671f\u5e74\uff1a{str(enrich.get('volume_issue_year', '')).strip()}\n"
            f"\u8d77\u6b62\u9875\u7801\uff1a{str(enrich.get('page_range', '')).strip()}"
        )
    return ""


def draw_callout_text(
    *,
    page: fitz.Page,
    rect: fitz.Rect,
    lines: list[str],
    color: tuple[float, float, float],
    text_style: dict[str, Any],
) -> None:
    font_size = float(text_style.get("font_size", 12))
    font_size_min = float(text_style.get("font_size_min", 8.0))
    font_size_step = float(text_style.get("font_size_step", 0.5))
    padding = float(text_style.get("padding", 4))
    line_height = float(text_style.get("line_height", 1.3))
    font_zh = _resolve_font(str(text_style.get("font_zh", r"C:\Windows\Fonts\simsun.ttc")))
    font_en = _resolve_font(str(text_style.get("font_en", r"C:\Windows\Fonts\times.ttf")))
    zh_font_obj = _safe_font(font_zh)
    en_font_obj = _safe_font(font_en)

    available_w = max(1.0, rect.width - 2.0 * padding)
    available_h = max(1.0, rect.height - 2.0 * padding)
    draw_font_size = font_size
    step = max(0.1, abs(font_size_step))
    while draw_font_size >= font_size_min - EPS:
        too_wide = any(
            _measure_line(line, zh_font=zh_font_obj, en_font=en_font_obj, font_size=draw_font_size) > available_w + EPS
            for line in lines
        )
        need_h = max(draw_font_size, len(lines) * draw_font_size * line_height)
        if (not too_wide) and need_h <= available_h + EPS:
            break
        draw_font_size -= step
    if draw_font_size < font_size_min:
        draw_font_size = font_size_min

    x = rect.x0 + padding
    y = rect.y0 + padding + draw_font_size
    max_y = rect.y1 - padding
    for line in lines:
        if y > max_y:
            break
        fontfile = font_zh if _has_cjk(line) else font_en
        if fontfile:
            page.insert_text((x, y), line, fontsize=draw_font_size, color=color, fontname="f0", fontfile=fontfile)
        else:
            page.insert_text((x, y), line, fontsize=draw_font_size, color=color)
        y += draw_font_size * line_height


def place_callout_with_fallback(
    *,
    page_rect: fitz.Rect,
    target_rect: fitz.Rect,
    text: str,
    text_style: dict[str, Any],
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    soft_obstacles: list[fitz.Rect],
    layout_cfg: dict[str, Any],
    field_label: str = "",
    paper_title_target_rect: fitz.Rect | None = None,
) -> tuple[fitz.Rect | None, list[str], dict[str, Any]]:
    base_style = dict(text_style or {})
    base_max_width = float(base_style.get("max_width", 260))
    fallback2_factor = float(layout_cfg.get("fallback2_shrink_factor", 0.8))
    fallback2_steps = int(layout_cfg.get("fallback2_steps", 3))
    fallback3_sizes = layout_cfg.get("fallback3_font_sizes", [12, 10.5, 9])
    if not isinstance(fallback3_sizes, list) or not fallback3_sizes:
        fallback3_sizes = [12, 10.5, 9]

    style_attempts: list[dict[str, Any]] = [dict(base_style)]
    for i in range(1, fallback2_steps + 1):
        s = dict(base_style)
        s["max_width"] = max(float(s.get("min_width", 80)), base_max_width * (fallback2_factor**i))
        style_attempts.append(s)
    for fs in fallback3_sizes:
        s = dict(base_style)
        s["font_size"] = float(fs)
        s["max_width"] = base_max_width
        style_attempts.append(s)

    last_lines: list[str] = []
    best_compact_lines: list[str] = []
    best_compact_style: dict[str, Any] = dict(base_style)
    best_compact_box = (base_max_width, 40.0)
    best_compact_area = float("inf")
    for style in style_attempts:
        lines, box_w, box_h = _prepare_callout_layout(text, style)
        last_lines = lines
        area = box_w * box_h
        if area < best_compact_area:
            best_compact_area = area
            best_compact_box = (box_w, box_h)
            best_compact_lines = list(lines)
            best_compact_style = dict(style)
        placed = _place_callout_rect_candidates(
            page_rect=page_rect,
            target_rect=target_rect,
            box_w=box_w,
            box_h=box_h,
            placed_callouts=placed_callouts,
            all_targets=all_targets,
            soft_obstacles=soft_obstacles,
            layout_cfg=layout_cfg,
            field_label=field_label,
        )
        if placed is not None:
            return placed, lines, dict(style)

    is_name_label = field_label.strip().lower() in {"journal name", "conference name"}
    upper_only = is_name_label and (center(target_rect).y <= (page_rect.y0 + page_rect.height / 2.0))

    if is_name_label and paper_title_target_rect is not None:
        direct = _place_name_between_name_and_title(
            page_rect=page_rect,
            name_target_rect=target_rect,
            title_target_rect=paper_title_target_rect,
            box_w=best_compact_box[0],
            box_h=best_compact_box[1],
            placed_callouts=placed_callouts,
            all_targets=all_targets,
            page_margin=float(layout_cfg.get("page_margin", 12)),
            min_gap=float(layout_cfg.get("min_gap", 14)),
        )
        if direct is not None:
            return direct, (best_compact_lines or last_lines), dict(best_compact_style)

    if is_name_label:
        fallback = _place_journal_half_scan(
            page_rect=page_rect,
            target_rect=target_rect,
            box_w=best_compact_box[0],
            box_h=best_compact_box[1],
            placed_callouts=placed_callouts,
            all_targets=all_targets,
            page_margin=float(layout_cfg.get("page_margin", 12)),
            step=float(layout_cfg.get("safety_step", 8)),
        )
        if fallback is not None:
            return fallback, (best_compact_lines or last_lines), dict(best_compact_style)
        return None, last_lines, dict(base_style)

    safe = _place_in_safety_zone(
        page_rect=page_rect,
        box_w=best_compact_box[0],
        box_h=best_compact_box[1],
        placed_callouts=placed_callouts,
        all_targets=all_targets,
        page_margin=float(layout_cfg.get("page_margin", 12)),
        step=float(layout_cfg.get("safety_step", 8)),
        upper_only=upper_only,
    )
    if safe is not None:
        return safe, (best_compact_lines or last_lines), dict(best_compact_style)
    return None, last_lines, dict(base_style)


def nearest_boundary_point(r: fitz.Rect, p: fitz.Point) -> fitz.Point:
    cands = [
        fitz.Point(max(r.x0, min(r.x1, p.x)), r.y0),
        fitz.Point(r.x1, max(r.y0, min(r.y1, p.y))),
        fitz.Point(max(r.x0, min(r.x1, p.x)), r.y1),
        fitz.Point(r.x0, max(r.y0, min(r.y1, p.y))),
    ]
    cands.sort(key=lambda q: dist(q, p))
    return cands[0]


def line_clear(a: fitz.Point, b: fitz.Point, obstacles: list[fitz.Rect]) -> bool:
    return not any(segment_hits_rect_interior(a, b, r) for r in obstacles)


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _resolve_font(path: str) -> str | None:
    p = (path or "").strip()
    if p and os.path.exists(p):
        return p
    return None


def _safe_font(fontfile: str | None) -> fitz.Font:
    try:
        if fontfile:
            return fitz.Font(fontfile=fontfile)
    except Exception:
        pass
    return fitz.Font(fontname="helv")


def _measure_line(line: str, *, zh_font: fitz.Font, en_font: fitz.Font, font_size: float) -> float:
    return float((zh_font if _has_cjk(line) else en_font).text_length(line, font_size))


def _wrap_line(line: str, *, zh_font: fitz.Font, en_font: fitz.Font, font_size: float, max_width: float) -> list[str]:
    line = line.strip()
    if not line:
        return [""]
    if _measure_line(line, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
        return [line]
    if _has_cjk(line):
        out: list[str] = []
        cur = ""
        for ch in line:
            test = cur + ch
            if not cur or _measure_line(test, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
                cur = test
            else:
                out.append(cur)
                cur = ch
        if cur:
            out.append(cur)
        return out

    out = []
    cur = ""
    for word in line.split(" "):
        test = (cur + " " + word).strip() if cur else word
        if not cur or _measure_line(test, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
            cur = test
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return out


def _prepare_callout_layout(text: str, text_style: dict[str, Any]) -> tuple[list[str], float, float]:
    font_size = float(text_style.get("font_size", 12))
    padding = float(text_style.get("padding", 4))
    line_height = float(text_style.get("line_height", 1.3))
    max_width = float(text_style.get("max_width", 260))
    min_width = float(text_style.get("min_width", 100))
    font_zh = _safe_font(_resolve_font(str(text_style.get("font_zh", r"C:\Windows\Fonts\simsun.ttc"))))
    font_en = _safe_font(_resolve_font(str(text_style.get("font_en", r"C:\Windows\Fonts\times.ttf"))))
    lines: list[str] = []
    for raw in text.splitlines():
        lines.extend(_wrap_line(raw, zh_font=font_zh, en_font=font_en, font_size=font_size, max_width=max_width))
    if not lines:
        lines = [""]
    widths = [_measure_line(line, zh_font=font_zh, en_font=font_en, font_size=font_size) for line in lines]
    box_w = min(max_width + 2 * padding, max(min_width, max(widths, default=min_width)) + 2 * padding)
    box_h = max(font_size + 2 * padding, len(lines) * font_size * line_height + 2 * padding)
    return lines, box_w, box_h


def _place_callout_rect_candidates(
    *,
    page_rect: fitz.Rect,
    target_rect: fitz.Rect,
    box_w: float,
    box_h: float,
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    soft_obstacles: list[fitz.Rect],
    layout_cfg: dict[str, Any],
    field_label: str,
) -> fitz.Rect | None:
    min_gap = float(layout_cfg.get("min_gap", 14))
    page_margin = float(layout_cfg.get("page_margin", 12))
    max_distance = float(layout_cfg.get("max_distance", max(page_rect.width, page_rect.height) * 0.5))
    gap_levels = _build_gap_levels(page_rect=page_rect, layout_cfg=layout_cfg, min_gap=min_gap)
    candidates: list[tuple[fitz.Rect, float]] = []
    for gap in gap_levels:
        for cand, tag in _generate_candidates(target_rect=target_rect, box_w=box_w, box_h=box_h, gap=gap):
            if not _allow_candidate_for_field(field_label=field_label, page_rect=page_rect, target_rect=target_rect, candidate_tag=tag):
                continue
            if not in_page(cand, page_rect, page_margin):
                continue
            if any(rect_overlap_positive(cand, rect) for rect in all_targets):
                continue
            if any(rect_overlap_positive(cand, rect) for rect in placed_callouts):
                continue
            if dist(center(cand), center(target_rect)) > max_distance:
                continue
            candidates.append(
                (
                    cand,
                    _score_candidate(
                        cand,
                        target_rect,
                        page_rect,
                        min_gap=min_gap,
                        max_distance=max_distance,
                        obstacles=all_targets + placed_callouts,
                        soft_obstacles=soft_obstacles,
                        field_label=field_label,
                        candidate_tag=tag,
                        layout_cfg=layout_cfg,
                    ),
                )
            )
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[1], reverse=True)
    return candidates[0][0]


def _build_gap_levels(*, page_rect: fitz.Rect, layout_cfg: dict[str, Any], min_gap: float) -> list[float]:
    levels = [float(x) for x in layout_cfg.get("gap_levels", [min_gap, min_gap + 10, min_gap + 20, min_gap + 35])]
    max_radius = float(layout_cfg.get("max_radius", page_rect.width * float(layout_cfg.get("max_radius_ratio", 0.5))))
    step = float(layout_cfg.get("radius_step", 24))
    cur = max(levels) if levels else min_gap
    while cur + step <= max_radius + EPS:
        cur += step
        levels.append(cur)
    return sorted({round(v, 6) for v in levels})


def _generate_candidates(*, target_rect: fitz.Rect, box_w: float, box_h: float, gap: float) -> list[tuple[fitz.Rect, str]]:
    tcx = (target_rect.x0 + target_rect.x1) / 2.0
    tcy = (target_rect.y0 + target_rect.y1) / 2.0
    return [
        (fitz.Rect(target_rect.x1 + gap, target_rect.y0, target_rect.x1 + gap + box_w, target_rect.y0 + box_h), "right_top"),
        (fitz.Rect(target_rect.x1 + gap, tcy - box_h / 2.0, target_rect.x1 + gap + box_w, tcy + box_h / 2.0), "right_mid"),
        (fitz.Rect(target_rect.x1 + gap, target_rect.y1 - box_h, target_rect.x1 + gap + box_w, target_rect.y1), "right_bottom"),
        (fitz.Rect(target_rect.x0 - gap - box_w, target_rect.y0, target_rect.x0 - gap, target_rect.y0 + box_h), "left_top"),
        (fitz.Rect(target_rect.x0 - gap - box_w, tcy - box_h / 2.0, target_rect.x0 - gap, tcy + box_h / 2.0), "left_mid"),
        (fitz.Rect(target_rect.x0 - gap - box_w, target_rect.y1 - box_h, target_rect.x0 - gap, target_rect.y1), "left_bottom"),
        (fitz.Rect(target_rect.x0, target_rect.y0 - gap - box_h, target_rect.x0 + box_w, target_rect.y0 - gap), "top_left"),
        (fitz.Rect(tcx - box_w / 2.0, target_rect.y0 - gap - box_h, tcx + box_w / 2.0, target_rect.y0 - gap), "top_mid"),
        (fitz.Rect(target_rect.x1 - box_w, target_rect.y0 - gap - box_h, target_rect.x1, target_rect.y0 - gap), "top_right"),
        (fitz.Rect(target_rect.x0, target_rect.y1 + gap, target_rect.x0 + box_w, target_rect.y1 + gap + box_h), "bottom_left"),
        (fitz.Rect(tcx - box_w / 2.0, target_rect.y1 + gap, tcx + box_w / 2.0, target_rect.y1 + gap + box_h), "bottom_mid"),
        (fitz.Rect(target_rect.x1 - box_w, target_rect.y1 + gap, target_rect.x1, target_rect.y1 + gap + box_h), "bottom_right"),
        (fitz.Rect(target_rect.x1 + gap, target_rect.y0 - gap - box_h, target_rect.x1 + gap + box_w, target_rect.y0 - gap), "corner_right_top"),
        (fitz.Rect(target_rect.x0 - gap - box_w, target_rect.y0 - gap - box_h, target_rect.x0 - gap, target_rect.y0 - gap), "corner_left_top"),
        (fitz.Rect(target_rect.x1 + gap, target_rect.y1 + gap, target_rect.x1 + gap + box_w, target_rect.y1 + gap + box_h), "corner_right_bottom"),
        (fitz.Rect(target_rect.x0 - gap - box_w, target_rect.y1 + gap, target_rect.x0 - gap, target_rect.y1 + gap + box_h), "corner_left_bottom"),
    ]


def _allow_candidate_for_field(*, field_label: str, page_rect: fitz.Rect, target_rect: fitz.Rect, candidate_tag: str) -> bool:
    label = field_label.strip().lower()
    if label not in {"journal name", "conference name"}:
        return True
    if center(target_rect).y > (page_rect.y0 + page_rect.height / 2.0):
        return True
    return candidate_tag in {
        "left_top",
        "left_mid",
        "right_top",
        "right_mid",
        "top_left",
        "top_mid",
        "top_right",
        "corner_left_top",
        "corner_right_top",
    }


def _score_candidate(
    cand: fitz.Rect,
    target: fitz.Rect,
    page_rect: fitz.Rect,
    *,
    min_gap: float,
    max_distance: float,
    obstacles: list[fitz.Rect],
    soft_obstacles: list[fitz.Rect],
    field_label: str,
    candidate_tag: str,
    layout_cfg: dict[str, Any],
) -> float:
    d_eff = max(0.0, dist(center(cand), center(target)) - min_gap)
    s_dist = 12.0 * (1.0 - min(d_eff / max(1.0, max_distance), 1.0))
    disable_discrete_bonus = bool(layout_cfg.get("disable_discrete_position_bonus", False)) if isinstance(layout_cfg, dict) else False
    disable_edge_bonus = bool(layout_cfg.get("disable_edge_bonus", False)) if isinstance(layout_cfg, dict) else False
    edge = min(cand.x0 - page_rect.x0, page_rect.x1 - cand.x1, cand.y0 - page_rect.y0, page_rect.y1 - cand.y1)
    s_margin = -18.0 + 24.0 * min(max(edge, 0.0) / 28.0, 1.0)
    edge_ref = max(20.0, min(page_rect.width, page_rect.height) * 0.25)
    s_edge = 0.0 if disable_edge_bonus else 32.0 * (1.0 - min(max(edge, 0.0) / edge_ref, 1.0))

    a = nearest_boundary_point(target, center(cand))
    b = nearest_boundary_point(cand, center(target))
    s_los = 15.0 if line_clear(a, b, obstacles) else 0.0
    soft_penalty_weight = float(layout_cfg.get("soft_text_overlap_penalty", 0.0))
    overlap_ratio = 0.0
    cand_area = max(cand.width * cand.height, EPS)
    if soft_penalty_weight > 0.0 and soft_obstacles:
        overlap_ratio = min(1.0, sum(rect_overlap_area(cand, rect) for rect in soft_obstacles) / cand_area)
    s_soft_overlap = -soft_penalty_weight * overlap_ratio
    s_author_bias = 0.0
    if (not disable_discrete_bonus) and field_label.strip().lower() == "authors":
        side_left = center(target).x <= (page_rect.x0 + page_rect.width / 2.0)
        if candidate_tag == "bottom_mid":
            s_author_bias = 22.0
        elif side_left and candidate_tag in {"bottom_left", "corner_left_bottom"}:
            s_author_bias = 15.0
        elif (not side_left) and candidate_tag in {"bottom_right", "corner_right_bottom"}:
            s_author_bias = 15.0
    return s_dist + s_margin + s_edge + s_los + s_soft_overlap + s_author_bias


def place_summary_callout(
    *,
    page_rect: fitz.Rect,
    text: str,
    text_style: dict[str, Any],
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    layout_cfg: dict[str, Any],
) -> tuple[fitz.Rect | None, list[str], dict[str, Any]]:
    lines, box_w, box_h = _prepare_callout_layout(text, text_style)
    page_margin = float(layout_cfg.get("page_margin", 12))
    step = float(layout_cfg.get("safety_step", 8))
    if step <= 0:
        step = 8.0

    priorities = [
        "left_top",
        "right_top",
        "top_edge",
        "left_edge",
        "right_edge",
        "left_bottom",
        "right_bottom",
        "bottom_edge",
    ]

    for tag in priorities:
        for cand in _summary_candidates_for_anchor(
            page_rect=page_rect,
            box_w=box_w,
            box_h=box_h,
            page_margin=page_margin,
            step=step,
            anchor=tag,
        ):
            if not in_page(cand, page_rect, page_margin):
                continue
            if any(rect_overlap_positive(cand, rect) for rect in all_targets):
                continue
            if any(rect_overlap_positive(cand, rect) for rect in placed_callouts):
                continue
            return cand, lines, dict(text_style)
    return None, lines, dict(text_style)


def _summary_candidates_for_anchor(
    *,
    page_rect: fitz.Rect,
    box_w: float,
    box_h: float,
    page_margin: float,
    step: float,
    anchor: str,
) -> list[fitz.Rect]:
    x_left = page_rect.x0 + page_margin
    x_right = page_rect.x1 - page_margin - box_w
    x_center = page_rect.x0 + (page_rect.width - box_w) / 2.0
    y_top = page_rect.y0 + page_margin
    y_bottom = page_rect.y1 - page_margin - box_h
    y_middle = page_rect.y0 + (page_rect.height - box_h) / 2.0

    if anchor == "left_top":
        bases = [(x_left, y_top)]
        offsets = [(0.0, 0.0), (step, 0.0), (0.0, step), (step, step)]
    elif anchor == "right_top":
        bases = [(x_right, y_top)]
        offsets = [(0.0, 0.0), (-step, 0.0), (0.0, step), (-step, step)]
    elif anchor == "top_edge":
        bases = [(x_center, y_top)]
        offsets = [(0.0, 0.0), (-step, 0.0), (step, 0.0), (0.0, step)]
    elif anchor == "left_edge":
        bases = [(x_left, y_middle)]
        offsets = [(0.0, 0.0), (0.0, -step), (0.0, step), (step, 0.0)]
    elif anchor == "right_edge":
        bases = [(x_right, y_middle)]
        offsets = [(0.0, 0.0), (0.0, -step), (0.0, step), (-step, 0.0)]
    elif anchor == "left_bottom":
        bases = [(x_left, y_bottom)]
        offsets = [(0.0, 0.0), (step, 0.0), (0.0, -step), (step, -step)]
    elif anchor == "right_bottom":
        bases = [(x_right, y_bottom)]
        offsets = [(0.0, 0.0), (-step, 0.0), (0.0, -step), (-step, -step)]
    else:
        bases = [(x_center, y_bottom)]
        offsets = [(0.0, 0.0), (-step, 0.0), (step, 0.0), (0.0, -step)]

    out: list[fitz.Rect] = []
    for bx, by in bases:
        for dx, dy in offsets:
            out.append(fitz.Rect(bx + dx, by + dy, bx + dx + box_w, by + dy + box_h))
    return out


def _place_journal_half_scan(
    *,
    page_rect: fitz.Rect,
    target_rect: fitz.Rect,
    box_w: float,
    box_h: float,
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    page_margin: float,
    step: float,
) -> fitz.Rect | None:
    x0 = page_rect.x0 + page_margin
    y0 = page_rect.y0 + page_margin
    x1 = page_rect.x1 - page_margin - box_w
    y1 = page_rect.y1 - page_margin - box_h
    if x1 < x0 or y1 < y0:
        return None
    fixed_x = x0 if center(target_rect).x <= (page_rect.x0 + page_rect.width / 2.0) else x1
    step = max(2.0, step)

    def legal(rect: fitz.Rect) -> bool:
        return (
            in_page(rect, page_rect, page_margin)
            and not any(rect_overlap_positive(rect, t) for t in all_targets)
            and not any(rect_overlap_positive(rect, c) for c in placed_callouts)
        )

    if center(target_rect).y <= (page_rect.y0 + page_rect.height / 2.0):
        y = max(y0, min(y1, page_rect.y0 + page_rect.height / 2.0))
        while y <= y1 + EPS:
            rect = fitz.Rect(fixed_x, y, fixed_x + box_w, y + box_h)
            if legal(rect):
                return rect
            y += step
    else:
        y = y1
        while y >= y0 - EPS:
            rect = fitz.Rect(fixed_x, y, fixed_x + box_w, y + box_h)
            if legal(rect):
                return rect
            y -= step
    return None


def _place_name_between_name_and_title(
    *,
    page_rect: fitz.Rect,
    name_target_rect: fitz.Rect,
    title_target_rect: fitz.Rect,
    box_w: float,
    box_h: float,
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    page_margin: float,
    min_gap: float,
) -> fitz.Rect | None:
    if title_target_rect.y0 <= name_target_rect.y1:
        return None
    gap = title_target_rect.y0 - name_target_rect.y1
    if gap <= box_h:
        return None
    x0 = page_rect.x0 + page_margin
    x1 = page_rect.x1 - page_margin - box_w
    y0 = page_rect.y0 + page_margin
    y1 = page_rect.y1 - page_margin - box_h
    if x1 < x0 or y1 < y0:
        return None
    x = x0 if center(name_target_rect).x <= (page_rect.x0 + page_rect.width / 2.0) else x1
    y = max(y0, min(y1, name_target_rect.y1 + (gap - box_h) / 2.0))
    cand = fitz.Rect(x, y, x + box_w, y + box_h)
    if not in_page(cand, page_rect, page_margin):
        return None
    if any(rect_overlap_positive(cand, rect) for rect in all_targets):
        return None
    if any(rect_overlap_positive(cand, rect) for rect in placed_callouts):
        return None
    if dist(center(cand), center(name_target_rect)) < min_gap:
        return None
    return cand


def _place_in_safety_zone(
    *,
    page_rect: fitz.Rect,
    box_w: float,
    box_h: float,
    placed_callouts: list[fitz.Rect],
    all_targets: list[fitz.Rect],
    page_margin: float,
    step: float,
    upper_only: bool,
) -> fitz.Rect | None:
    x0 = page_rect.x0 + page_margin
    y0 = page_rect.y0 + page_margin
    x1 = page_rect.x1 - page_margin - box_w
    y1 = page_rect.y1 - page_margin - box_h
    if x1 < x0 or y1 < y0:
        return None
    step = max(2.0, step)

    def legal(rect: fitz.Rect) -> bool:
        return (
            in_page(rect, page_rect, page_margin)
            and not any(rect_overlap_positive(rect, t) for t in all_targets)
            and not any(rect_overlap_positive(rect, c) for c in placed_callouts)
        )

    x = x0
    while x <= x1 + EPS:
        rect = fitz.Rect(x, y0, x + box_w, y0 + box_h)
        if legal(rect):
            return rect
        x += step
    y_cap = min(y1, (page_rect.y0 + page_rect.height / 2.0) - box_h) if upper_only else y1
    y = y0
    while y <= y_cap + EPS:
        rect = fitz.Rect(x1, y, x1 + box_w, y + box_h)
        if legal(rect):
            return rect
        y += step
    if upper_only:
        return None
    x = x1
    while x >= x0 - EPS:
        rect = fitz.Rect(x, y1, x + box_w, y1 + box_h)
        if legal(rect):
            return rect
        x -= step
    y = y1
    while y >= y0 - EPS:
        rect = fitz.Rect(x0, y, x0 + box_w, y + box_h)
        if legal(rect):
            return rect
        y -= step
    return None
