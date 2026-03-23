from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.project_router import route_project_pdf


def _make_pdf(path: Path, *, pages: list[list[str]]) -> None:
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page(width=595, height=842)
        y = 100
        for line in lines:
            page.insert_text((72, y), line)
            y += 36
    doc.save(str(path))
    doc.close()


def test_project_router_mock_keeps_only_target_pages_for_paper_project(tmp_path: Path) -> None:
    input_pdf = tmp_path / "paper_project.pdf"
    output_pdf = tmp_path / "paper_project_filtered.pdf"
    output_json = tmp_path / "paper_project.router.json"
    _make_pdf(
        input_pdf,
        pages=[
            ["Title", "Authors", "A Great Research Paper"],
            ["Introduction", "This is body text."],
            ["Acknowledgments", "Supported by National Science Foundation grant 123"],
        ],
    )

    result = route_project_pdf(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        output_json=output_json,
        use_mock=True,
    )

    assert result["project_kind"] == "paper_project"
    assert result["keep_all_pages"] is False
    assert result["kept_pages"] == [1, 3]
    data = json.loads(output_json.read_text(encoding="utf-8"))
    assert data["kept_pages"] == [1, 3]

    doc = fitz.open(str(output_pdf))
    try:
        assert doc.page_count == 2
    finally:
        doc.close()


def test_project_router_mock_falls_back_to_keep_all_pages_when_no_target_page_hit(tmp_path: Path) -> None:
    input_pdf = tmp_path / "paper_project_without_hits.pdf"
    output_pdf = tmp_path / "paper_project_without_hits_filtered.pdf"
    output_json = tmp_path / "paper_project_without_hits.router.json"
    _make_pdf(
        input_pdf,
        pages=[
            ["Project Approval Form", "Budget", "Milestone"],
            ["Implementation Schedule", "Deliverables"],
        ],
    )

    result = route_project_pdf(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        output_json=output_json,
        use_mock=True,
    )

    assert result["project_kind"] == "paper_project"
    assert result["keep_all_pages"] is False
    assert result["kept_pages"] == [1, 2]

    doc = fitz.open(str(output_pdf))
    try:
        assert doc.page_count == 2
    finally:
        doc.close()
