from __future__ import annotations

from pathlib import Path

import fitz

from src.openpdf.sorting import _stamp_pdf_pages


def _make_pdf(path: Path, *, obstacle_builder) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    obstacle_builder(page)
    doc.save(str(path))
    doc.close()


def test_stamp_avoids_arrow_and_uses_next_corner(tmp_path: Path) -> None:
    pdf_path = tmp_path / "arrow.pdf"

    def build(page: fitz.Page) -> None:
        page.draw_line(fitz.Point(0, 18), fitz.Point(220, 18), color=(1, 0, 0), width=2)

    _make_pdf(pdf_path, obstacle_builder=build)
    _stamp_pdf_pages(pdf_path=pdf_path, stamp_text="项目1", task_name="project", box_color=(1, 0, 0))

    doc = fitz.open(str(pdf_path))
    try:
        page = doc[0]
        hits = page.search_for("项目1")
        assert hits
        rect = hits[0]
        assert rect.x0 > page.rect.width / 2
        assert rect.y0 < 80
    finally:
        doc.close()


def test_stamp_falls_back_to_top_edge_after_all_corners_blocked(tmp_path: Path) -> None:
    pdf_path = tmp_path / "edge.pdf"

    def build(page: fitz.Page) -> None:
        page.draw_rect(fitz.Rect(8, 8, 170, 70), color=(1, 0, 0), width=2)
        page.draw_rect(fitz.Rect(425, 8, 587, 70), color=(1, 0, 0), width=2)
        page.draw_rect(fitz.Rect(8, 772, 170, 834), color=(1, 0, 0), width=2)
        page.draw_rect(fitz.Rect(425, 772, 587, 834), color=(1, 0, 0), width=2)

    _make_pdf(pdf_path, obstacle_builder=build)
    _stamp_pdf_pages(pdf_path=pdf_path, stamp_text="项目1", task_name="project", box_color=(1, 0, 0))

    doc = fitz.open(str(pdf_path))
    try:
        page = doc[0]
        hits = page.search_for("项目1")
        assert hits
        rect = hits[0]
        assert rect.y0 < 80
        assert 170 <= rect.x0 <= 425
    finally:
        doc.close()
