from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.orchestrator import run_journal_folder_end_to_end


def _make_sample_pdf(path: Path, *, lines: list[str]) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    y = 100
    for line in lines:
        page.insert_text((72, y), line)
        y += 60
    doc.save(str(path))
    doc.close()


def _stub_convert_docx_to_pdf_via_word(*, src_docx: Path, dst_pdf: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), f"Catalog for {src_docx.stem}")
    dst_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_pdf))
    doc.close()


def _stub_merge_catalog_and_ranked_pages(*, catalog_pdf: Path, ranked_pdfs: list[Path], out_pdf: Path) -> None:
    out = fitz.open()
    try:
        for pdf in [catalog_pdf, *ranked_pdfs]:
            doc = fitz.open(str(pdf))
            try:
                out.insert_pdf(doc)
            finally:
                doc.close()
        out.save(str(out_pdf))
    finally:
        out.close()


def test_journal_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    from src.openpdf import sorting

    monkeypatch.setattr(sorting, "_convert_docx_to_pdf_via_word", _stub_convert_docx_to_pdf_via_word)
    monkeypatch.setattr(sorting, "_merge_catalog_and_ranked_pages", _stub_merge_catalog_and_ranked_pages)
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "journal_inputs"
    output_dir = tmp_path / "journal_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "paper_a.pdf",
        lines=["Alice Zhang", "Nature", "Minimal Pipeline Demo"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Alice Zhang",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.journal.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert Path(summary["final_pdf"]).exists()
    result_json = output_dir / "paper_a.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "journal"
    assert any(it["label"] == "Journal Name" for it in data["items"])


def test_conference_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    from src.openpdf import sorting

    monkeypatch.setattr(sorting, "_convert_docx_to_pdf_via_word", _stub_convert_docx_to_pdf_via_word)
    monkeypatch.setattr(sorting, "_merge_catalog_and_ranked_pages", _stub_merge_catalog_and_ranked_pages)
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "conference_inputs"
    output_dir = tmp_path / "conference_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "paper_b.pdf",
        lines=["Bob Chen", "AAAI Conference on Artificial Intelligence", "Conference Pipeline Demo"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Bob Chen",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.conference.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert Path(summary["final_pdf"]).exists()
    result_json = output_dir / "paper_b.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "conference"
    assert any(it["label"] == "Conference Name" for it in data["items"])


def test_degree_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "2020.09")

    input_dir = tmp_path / "degree_inputs"
    output_dir = tmp_path / "degree_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "degree_a.pdf",
        lines=["清华大学", "张三", "2023.06", "计算机科学与技术", "硕士"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name=None,
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.degree.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    result_json = output_dir / "degree_a.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "degree"
    by_label = {it["label"]: it for it in data["items"]}
    assert set(by_label) == {"University Name", "Graduate Name", "Graduation Time", "Major", "Degree Type"}
    assert by_label["Degree Type"]["enrichment"]["degree_summary"] == "2020.09-2023年6月，张三硕士毕业于清华大学计算机科学与技术专业"
    assert by_label["Graduate Name"]["text_zh"] == "张三"

def test_patent_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "patent_inputs"
    output_dir = tmp_path / "patent_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "patent_a.pdf",
        lines=["CN202610123456.7", "2026.03.12", "System and Method for Intelligent Document Extraction", "Jacopo Iannacci"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Jacopo Iannacci",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.patent.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert Path(summary["final_pdf"]).exists()
    assert (Path(summary["final_pdf"]).parent / "专利目录.docx").exists()
    result_json = output_dir / "patent_a.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "patent"
    by_label = {it["label"]: it for it in data["items"]}
    assert set(by_label) == {"Patent Name", "Patent Number", "Patent Date", "Authors"}


def test_passport_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "passport_inputs"
    output_dir = tmp_path / "passport_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "passport_a.pdf",
        lines=["PETER YICHEN CHEN", "CHINESE", "12 MAR 1998", "E12345678"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Peter Yichen Chen",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.passport.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert summary["final_pdf"] == ""
    result_json = output_dir / "passport_a.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "passport"
    by_label = {it["label"]: it for it in data["items"]}
    assert set(by_label) == {"Name", "Nationality", "Birth Date", "Passport Number"}
    assert by_label["Birth Date"]["text"] == "1998年3月12日"


def test_award_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "award_inputs"
    output_dir = tmp_path / "award_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "award_a.pdf",
        lines=["Best Paper Award", "12 MAR 2026", "International Association for Artificial Intelligence", "1/1"],
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Peter Yichen Chen",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.award.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert summary["final_pdf"]
    result_json = output_dir / "award_a.extraction.json"
    assert result_json.exists()
    data = json.loads(result_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "award"
    by_label = {it["label"]: it for it in data["items"]}
    assert set(by_label) == {"Award Name", "Award Date", "Issuing Organization", "Authors"}
    assert by_label["Award Date"]["text"] == "2026年3月12日"
    assert by_label["Authors"]["text"] == "陈逸晨 1/1"
    archive_dir = output_dir / "award_inputs（已归档）"
    assert archive_dir.exists()
    assert (archive_dir / "奖项目录.docx").exists()
    assert (archive_dir / "奖项.pdf").exists()
