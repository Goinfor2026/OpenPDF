from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import fitz

from ..models import FieldDetection
from .common import EPS, dist, segment_hits_rect_interior, segment_touches_rect_boundary, segments_intersect


@dataclass
class Anchor:
    p: fitz.Point
    is_corner: bool


@dataclass
class ArrowCandidate:
    points: list[fitz.Point]
    score: float


def draw_arrows_for_page(
    *,
    page: fitz.Page,
    pairs: list[tuple[FieldDetection, fitz.Rect, fitz.Rect]],
    all_boxes: list[fitz.Rect],
    color: tuple[float, float, float],
    arrow_cfg: dict[str, Any],
) -> tuple[int, list[dict[str, str]], dict[int, list[fitz.Point]]]:
    points_per_edge = int(arrow_cfg.get("anchor_points_per_edge", 5))
    line_w = float(arrow_cfg.get("line_width", 1.0))
    head_len = float(arrow_cfg.get("head_len", 5.0))
    head_angle = float(arrow_cfg.get("head_angle_deg", 18.0))
    eps = float(arrow_cfg.get("eps", 1e-6))
    bonus_start_non_corner = float(arrow_cfg.get("bonus_start_non_corner", 8))
    bonus_end_non_corner = float(arrow_cfg.get("bonus_end_non_corner", 8))
    bonus_both_non_corner = float(arrow_cfg.get("bonus_both_non_corner", 10))
    bonus_final_non_axis = float(arrow_cfg.get("bonus_final_non_axis", 10))
    touch_edge_penalty = float(arrow_cfg.get("touch_edge_penalty", 18))

    placed_segments: list[tuple[fitz.Point, fitz.Point]] = []
    missing: list[dict[str, str]] = []
    arrow_paths_by_item: dict[int, list[fitz.Point]] = {}
    drawn = 0

    for item, target_rect, callout_rect in pairs:
        anchors_a = _anchors_on_rect(target_rect, points_per_edge)
        anchors_b = _anchors_on_rect(callout_rect, points_per_edge)
        avoid_boxes = [r for r in all_boxes if not _same_rect(r, target_rect, eps) and not _same_rect(r, callout_rect, eps)]

        best = _pick_best_arrow(
            anchors_a=anchors_a,
            anchors_b=anchors_b,
            all_boxes=all_boxes,
            avoid_boxes=avoid_boxes,
            placed_segments=placed_segments,
            eps=eps,
            bonus_start_non_corner=bonus_start_non_corner,
            bonus_end_non_corner=bonus_end_non_corner,
            bonus_both_non_corner=bonus_both_non_corner,
            bonus_final_non_axis=bonus_final_non_axis,
            touch_edge_penalty=touch_edge_penalty,
        )
        if best is None:
            missing.append({"label": item.label, "reason": "no_valid_arrow_path"})
            continue

        pts = best.points
        for i in range(len(pts) - 1):
            placed_segments.append((pts[i], pts[i + 1]))
        page.draw_polyline(pts, width=line_w, color=color)
        tip = pts[-1]
        tail = pts[-2]
        head = _arrow_head_points(tip=tip, tail=tail, head_len=head_len, head_angle_deg=head_angle)
        page.draw_polyline(head + [head[0]], width=line_w, color=color, fill=color)
        arrow_paths_by_item[id(item)] = pts
        drawn += 1
    return drawn, missing, arrow_paths_by_item


def _pick_best_arrow(
    *,
    anchors_a: list[Anchor],
    anchors_b: list[Anchor],
    all_boxes: list[fitz.Rect],
    avoid_boxes: list[fitz.Rect],
    placed_segments: list[tuple[fitz.Point, fitz.Point]],
    eps: float,
    bonus_start_non_corner: float,
    bonus_end_non_corner: float,
    bonus_both_non_corner: float,
    bonus_final_non_axis: float,
    touch_edge_penalty: float,
) -> ArrowCandidate | None:
    for level in ("line", "two", "three"):
        candidate = _best_arrow_for_level(
            level=level,
            anchors_a=anchors_a,
            anchors_b=anchors_b,
            all_boxes=all_boxes,
            avoid_boxes=avoid_boxes,
            placed_segments=placed_segments,
            eps=eps,
            bonus_start_non_corner=bonus_start_non_corner,
            bonus_end_non_corner=bonus_end_non_corner,
            bonus_both_non_corner=bonus_both_non_corner,
            bonus_final_non_axis=bonus_final_non_axis,
            touch_edge_penalty=touch_edge_penalty,
        )
        if candidate is not None:
            return candidate
    return None


def _best_arrow_for_level(
    *,
    level: str,
    anchors_a: list[Anchor],
    anchors_b: list[Anchor],
    all_boxes: list[fitz.Rect],
    avoid_boxes: list[fitz.Rect],
    placed_segments: list[tuple[fitz.Point, fitz.Point]],
    eps: float,
    bonus_start_non_corner: float,
    bonus_end_non_corner: float,
    bonus_both_non_corner: float,
    bonus_final_non_axis: float,
    touch_edge_penalty: float,
) -> ArrowCandidate | None:
    cands: list[ArrowCandidate] = []
    for a in anchors_a:
        for b in anchors_b:
            for path in _gen_paths(level=level, a=a.p, b=b.p):
                if not _is_path_valid(path, all_boxes=all_boxes, placed_segments=placed_segments, eps=eps):
                    continue
                score = -_path_length(path)
                if not a.is_corner:
                    score += bonus_start_non_corner
                if not b.is_corner:
                    score += bonus_end_non_corner
                if (not a.is_corner) and (not b.is_corner):
                    score += bonus_both_non_corner
                if not _is_axis_aligned(path[-2], path[-1], eps):
                    score += bonus_final_non_axis
                score -= _count_path_edge_touches(path=path, boxes=avoid_boxes, eps=eps) * touch_edge_penalty
                cands.append(ArrowCandidate(points=path, score=score))
    if not cands:
        return None
    cands.sort(key=lambda x: x.score, reverse=True)
    return cands[0]


def _gen_paths(level: str, a: fitz.Point, b: fitz.Point) -> list[list[fitz.Point]]:
    if level == "line":
        return [[a, b]]
    if level == "two":
        out: list[list[fitz.Point]] = []
        for d in (8.0, 14.0, 22.0):
            out.extend(
                [
                    [a, fitz.Point(b.x + d, a.y), b],
                    [a, fitz.Point(b.x - d, a.y), b],
                    [a, fitz.Point(a.x, b.y + d), b],
                    [a, fitz.Point(a.x, b.y - d), b],
                ]
            )
        return out

    out = []
    for step in (12.0, 24.0, 36.0):
        for off in (8.0, 16.0, 24.0):
            for sx in (-1.0, 1.0):
                p1 = fitz.Point(a.x + sx * step, a.y)
                out.append([a, p1, fitz.Point(p1.x, b.y + off), b])
                out.append([a, p1, fitz.Point(p1.x, b.y - off), b])
            for sy in (-1.0, 1.0):
                p1 = fitz.Point(a.x, a.y + sy * step)
                out.append([a, p1, fitz.Point(b.x + off, p1.y), b])
                out.append([a, p1, fitz.Point(b.x - off, p1.y), b])
    return out


def _is_path_valid(
    path: list[fitz.Point],
    *,
    all_boxes: list[fitz.Rect],
    placed_segments: list[tuple[fitz.Point, fitz.Point]],
    eps: float,
) -> bool:
    if len(path) < 2:
        return False
    for i in range(len(path) - 2):
        if not _is_axis_aligned(path[i], path[i + 1], eps):
            return False
    for i in range(len(path) - 1):
        p0, p1 = path[i], path[i + 1]
        if any(segment_hits_rect_interior(p0, p1, r) for r in all_boxes):
            return False
        if any(segments_intersect(p0, p1, q0, q1, eps) for q0, q1 in placed_segments):
            return False
    return True


def _anchors_on_rect(r: fitz.Rect, k: int) -> list[Anchor]:
    k = max(2, int(k))
    pts: list[fitz.Point] = []
    for i in range(k):
        t = i / (k - 1)
        pts.extend(
            [
                fitz.Point(r.x0 + t * (r.x1 - r.x0), r.y0),
                fitz.Point(r.x1, r.y0 + t * (r.y1 - r.y0)),
                fitz.Point(r.x0 + t * (r.x1 - r.x0), r.y1),
                fitz.Point(r.x0, r.y0 + t * (r.y1 - r.y0)),
            ]
        )
    seen: set[tuple[float, float]] = set()
    out: list[Anchor] = []
    for p in pts:
        key = (round(p.x, 6), round(p.y, 6))
        if key in seen:
            continue
        seen.add(key)
        out.append(Anchor(p=p, is_corner=_is_corner_point(p, r)))
    return out


def _is_corner_point(p: fitz.Point, r: fitz.Rect) -> bool:
    return (abs(p.x - r.x0) <= EPS or abs(p.x - r.x1) <= EPS) and (abs(p.y - r.y0) <= EPS or abs(p.y - r.y1) <= EPS)


def _is_axis_aligned(a: fitz.Point, b: fitz.Point, eps: float) -> bool:
    return abs(a.x - b.x) <= eps or abs(a.y - b.y) <= eps


def _same_rect(a: fitz.Rect, b: fitz.Rect, eps: float) -> bool:
    return (
        abs(a.x0 - b.x0) <= eps
        and abs(a.y0 - b.y0) <= eps
        and abs(a.x1 - b.x1) <= eps
        and abs(a.y1 - b.y1) <= eps
    )


def _path_length(path: list[fitz.Point]) -> float:
    return sum(dist(path[i], path[i + 1]) for i in range(len(path) - 1))


def _count_path_edge_touches(path: list[fitz.Point], boxes: list[fitz.Rect], eps: float) -> int:
    touched = 0
    for r in boxes:
        if any(segment_touches_rect_boundary(path[i], path[i + 1], r, eps) for i in range(len(path) - 1)):
            touched += 1
    return touched


def _arrow_head_points(tip: fitz.Point, tail: fitz.Point, head_len: float, head_angle_deg: float) -> list[fitz.Point]:
    dx = tip.x - tail.x
    dy = tip.y - tail.y
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [tip, tip, tip]
    ux, uy = dx / length, dy / length
    bx, by = -ux, -uy
    ang = math.radians(head_angle_deg)
    cos_a, sin_a = math.cos(ang), math.sin(ang)
    p1 = fitz.Point(tip.x + (bx * cos_a - by * sin_a) * head_len, tip.y + (bx * sin_a + by * cos_a) * head_len)
    p2 = fitz.Point(tip.x + (bx * cos_a + by * sin_a) * head_len, tip.y + (-bx * sin_a + by * cos_a) * head_len)
    return [tip, p1, p2]
