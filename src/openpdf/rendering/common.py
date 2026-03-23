from __future__ import annotations

import math

import fitz


EPS = 1e-6


def rect_to_norm_list(rect: fitz.Rect, page_rect: fitz.Rect) -> list[float]:
    return [
        (rect.x0 - page_rect.x0) / max(page_rect.width, EPS),
        (rect.y0 - page_rect.y0) / max(page_rect.height, EPS),
        (rect.x1 - page_rect.x0) / max(page_rect.width, EPS),
        (rect.y1 - page_rect.y0) / max(page_rect.height, EPS),
    ]


def point_to_norm_list(point: fitz.Point, page_rect: fitz.Rect) -> list[float]:
    return [
        (point.x - page_rect.x0) / max(page_rect.width, EPS),
        (point.y - page_rect.y0) / max(page_rect.height, EPS),
    ]


def rect_overlap_positive(a: fitz.Rect, b: fitz.Rect) -> bool:
    inter = a & b
    return bool(inter) and inter.width > EPS and inter.height > EPS


def rect_overlap_area(a: fitz.Rect, b: fitz.Rect) -> float:
    inter = a & b
    if not bool(inter) or inter.width <= EPS or inter.height <= EPS:
        return 0.0
    return float(inter.width * inter.height)


def in_page(rect: fitz.Rect, page_rect: fitz.Rect, margin: float) -> bool:
    return (
        rect.x0 >= page_rect.x0 + margin - EPS
        and rect.y0 >= page_rect.y0 + margin - EPS
        and rect.x1 <= page_rect.x1 - margin + EPS
        and rect.y1 <= page_rect.y1 - margin + EPS
    )


def center(r: fitz.Rect) -> fitz.Point:
    return fitz.Point((r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0)


def dist(a: fitz.Point, b: fitz.Point) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def point_in_rect(p: fitz.Point, r: fitz.Rect) -> bool:
    return r.x0 <= p.x <= r.x1 and r.y0 <= p.y <= r.y1


def orient(a: fitz.Point, b: fitz.Point, c: fitz.Point, eps: float) -> int:
    v = (b.y - a.y) * (c.x - b.x) - (b.x - a.x) * (c.y - b.y)
    if abs(v) <= eps:
        return 0
    return 1 if v > 0 else 2


def on_seg(a: fitz.Point, b: fitz.Point, c: fitz.Point, eps: float) -> bool:
    return min(a.x, c.x) - eps <= b.x <= max(a.x, c.x) + eps and min(a.y, c.y) - eps <= b.y <= max(a.y, c.y) + eps


def segments_intersect(a1: fitz.Point, a2: fitz.Point, b1: fitz.Point, b2: fitz.Point, eps: float) -> bool:
    o1 = orient(a1, a2, b1, eps)
    o2 = orient(a1, a2, b2, eps)
    o3 = orient(b1, b2, a1, eps)
    o4 = orient(b1, b2, a2, eps)
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and on_seg(a1, b1, a2, eps):
        return True
    if o2 == 0 and on_seg(a1, b2, a2, eps):
        return True
    if o3 == 0 and on_seg(b1, a1, b2, eps):
        return True
    if o4 == 0 and on_seg(b1, a2, b2, eps):
        return True
    return False


def segment_hits_rect_interior(a: fitz.Point, b: fitz.Point, r: fitz.Rect) -> bool:
    inner = fitz.Rect(r.x0 + EPS, r.y0 + EPS, r.x1 - EPS, r.y1 - EPS)
    if inner.x1 <= inner.x0 or inner.y1 <= inner.y0:
        return False
    if point_in_rect(a, inner) or point_in_rect(b, inner):
        return True
    edges = [
        (fitz.Point(inner.x0, inner.y0), fitz.Point(inner.x1, inner.y0)),
        (fitz.Point(inner.x1, inner.y0), fitz.Point(inner.x1, inner.y1)),
        (fitz.Point(inner.x1, inner.y1), fitz.Point(inner.x0, inner.y1)),
        (fitz.Point(inner.x0, inner.y1), fitz.Point(inner.x0, inner.y0)),
    ]
    return any(segments_intersect(a, b, e0, e1, EPS) for e0, e1 in edges)


def segment_touches_rect_boundary(a: fitz.Point, b: fitz.Point, r: fitz.Rect, eps: float) -> bool:
    edges = [
        (fitz.Point(r.x0, r.y0), fitz.Point(r.x1, r.y0)),
        (fitz.Point(r.x1, r.y0), fitz.Point(r.x1, r.y1)),
        (fitz.Point(r.x1, r.y1), fitz.Point(r.x0, r.y1)),
        (fitz.Point(r.x0, r.y1), fitz.Point(r.x0, r.y0)),
    ]
    return any(segments_intersect(a, b, e0, e1, eps) for e0, e1 in edges)
