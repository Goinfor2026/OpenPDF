from __future__ import annotations

import json
import os
from pathlib import Path

import fitz

from src.openpdf.sorting import run_jcp_assemble


def _make_pdf(path: Path, pages: int) -> None:
    doc = fitz.open()
    for _ in range(pages):
        doc.new_page(width=595, height=842)
    doc.save(str(path))
    doc.close()


def test_jcp_assemble_recomputes_global_pages_in_fixed_order(tmp_path: Path) -> None:
    journal_dir = tmp_path / "journal_sorted"
    conference_dir = tmp_path / "conference_sorted"
    patent_dir = tmp_path / "patent_archived"
    output_dir = tmp_path / "assemble_out"
    journal_dir.mkdir()
    conference_dir.mkdir()
    patent_dir.mkdir()

    journal_pdf = journal_dir / "journal_rank_1.pdf"
    conference_pdf = conference_dir / "conference_rank_1.pdf"
    patent_pdf = patent_dir / "patent_archive_1.pdf"
    _make_pdf(journal_pdf, 1)
    _make_pdf(conference_pdf, 2)
    _make_pdf(patent_pdf, 1)

    (journal_dir / "ranking.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "paper_title_en": "J-Item",
                        "paper_title_zh": "",
                        "sorted_pdf_path": str(journal_pdf),
                        "rank": 1,
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (conference_dir / "ranking.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "paper_title_en": "C-Item",
                        "paper_title_zh": "",
                        "sorted_pdf_path": str(conference_pdf),
                        "rank": 1,
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (patent_dir / "archive_manifest.json").write_text(
        json.dumps(
            {
                "task": "patent",
                "label": "专利",
                "items": [
                    {
                        "task": "patent",
                        "rank": 1,
                        "title": "P-Item",
                        "paper_title_en": "P-Item",
                        "paper_title_zh": "",
                        "pdf_path": str(patent_pdf),
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    summary = run_jcp_assemble(
        journal_dir=journal_dir,
        conference_dir=conference_dir,
        patent_dir=patent_dir,
        output_dir=output_dir,
    )

    assert summary["mode"] == "jcp_assemble"
    assert Path(summary["catalog_pdf"]).exists()
    assert Path(summary["merged_pdf"]).exists()
    manifest = json.loads(Path(summary["manifest_json"]).read_text(encoding="utf-8"))
    assert [group["task"] for group in manifest["groups"]] == ["journal", "conference", "patent"]
    catalog_pages = int(manifest["catalog_pages"])
    flat = [item for group in manifest["groups"] for item in group["items"]]
    assert [item["start_page"] for item in flat] == [catalog_pages + 1, catalog_pages + 2, catalog_pages + 4]

    merged = fitz.open(str(summary["merged_pdf"]))
    try:
        assert merged.page_count == catalog_pages + 4
    finally:
        merged.close()


def test_jcp_assemble_accepts_cwd_relative_paths_with_chinese_names(tmp_path: Path) -> None:
    journal_dir = tmp_path / "journal_sorted"
    conference_dir = tmp_path / "conference_sorted"
    patent_dir = tmp_path / "patent_archived"
    output_dir = tmp_path / "assemble_out"
    journal_dir.mkdir()
    conference_dir.mkdir()
    patent_dir.mkdir()

    rel_pdf = Path("runs/demo/会议（已排序）/论文（排序1）.pdf")
    pdf_path = tmp_path / rel_pdf
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    _make_pdf(pdf_path, 1)

    (journal_dir / "ranking.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "paper_title_en": "CN-Path",
                        "paper_title_zh": "中文路径",
                        "sorted_pdf_path": rel_pdf.as_posix(),
                        "rank": 1,
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (conference_dir / "ranking.json").write_text(json.dumps({"items": []}, ensure_ascii=False, indent=2), encoding="utf-8")

    prev_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        summary = run_jcp_assemble(
            journal_dir=journal_dir,
            conference_dir=conference_dir,
            patent_dir=patent_dir,
            output_dir=output_dir,
        )
    finally:
        os.chdir(prev_cwd)

    assert summary["total"] == 1
    assert Path(summary["merged_pdf"]).exists()


def test_jcp_assemble_supports_conference_patent_only(tmp_path: Path) -> None:
    conference_dir = tmp_path / "conference_sorted"
    patent_dir = tmp_path / "patent_archived"
    output_dir = tmp_path / "assemble_out"
    conference_dir.mkdir()
    patent_dir.mkdir()

    conference_pdf = conference_dir / "conference_rank_1.pdf"
    patent_pdf = patent_dir / "patent_archive_1.pdf"
    _make_pdf(conference_pdf, 1)
    _make_pdf(patent_pdf, 1)

    (conference_dir / "ranking.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "paper_title_en": "C-Only",
                        "paper_title_zh": "",
                        "sorted_pdf_path": str(conference_pdf),
                        "rank": 1,
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (patent_dir / "archive_manifest.json").write_text(
        json.dumps(
            {
                "task": "patent",
                "label": "专利",
                "items": [
                    {
                        "task": "patent",
                        "rank": 1,
                        "title": "P-Only",
                        "paper_title_en": "P-Only",
                        "paper_title_zh": "",
                        "pdf_path": str(patent_pdf),
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    summary = run_jcp_assemble(
        journal_dir=None,
        conference_dir=conference_dir,
        patent_dir=patent_dir,
        output_dir=output_dir,
    )

    assert summary["mode"] == "jcp_assemble"
    assert summary["total"] == 2
    assert Path(summary["merged_pdf"]).exists()
