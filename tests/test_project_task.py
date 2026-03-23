from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.models import BoxNorm, ExtractionResult, FieldDetection
from src.openpdf.orchestrator import _normalize_project_extraction, _normalize_project_source_text, run_journal_folder_end_to_end


def test_project_normalize_derives_start_and_end_date() -> None:
    extraction = ExtractionResult(
        document_type="project",
        meta={"project_kind": "paper_project"},
        items=[
            FieldDetection("Authors", "雅各波·扬纳奇 1/1", "Jacopo Iannacci", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="雅各波·扬纳奇"),
            FieldDetection("Project Name", "智能文档抽取项目", "Intelligent Document Extraction Project", 0, BoxNorm(0.1, 0.2, 0.4, 0.24), text_zh="智能文档抽取项目"),
            FieldDetection("Project Source", "国家自然科学基金", "National Natural Science Foundation", 0, BoxNorm(0.1, 0.3, 0.35, 0.34), text_zh="国家自然科学基金"),
            FieldDetection("Time Information", "Accepted 2023-06-15", "Accepted 2023-06-15", 0, BoxNorm(0.1, 0.4, 0.28, 0.44), text_zh="2023年6月15日", enrichment={"time_type": "other"}),
        ],
    )

    _normalize_project_extraction(extraction)

    by_label = {item.label: item for item in extraction.items}
    assert by_label["Start Date"].kind == "floating"
    assert by_label["End Date"].kind == "floating"
    assert by_label["Start Date"].text_zh == "2023年3月15日"
    assert by_label["End Date"].text_zh == "2023年6月15日"


def test_project_end_to_end_folder_with_mock(tmp_path: Path) -> None:
    input_dir = tmp_path / "project_inputs"
    output_dir = tmp_path / "project_outputs"
    input_dir.mkdir()
    router_dir = input_dir / "_router_json"
    router_dir.mkdir()

    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.new_page(width=595, height=842)
    doc.save(str(input_dir / "project_a（已分流）.pdf"))
    doc.close()
    (router_dir / "project_a.router.json").write_text(
        json.dumps({"project_kind": "paper_project"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Jacopo Iannacci",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.project.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert Path(summary["final_pdf"]).exists()
    result_json = output_dir / "project_a（已分流）.extraction.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    by_label = {it["label"]: it for it in data["items"]}
    assert data["document_type"] == "project"
    assert set(by_label) >= {"Authors", "Project Name", "Project Source", "Start Date", "End Date"}


def test_project_prefers_accepted_over_revised_and_published_for_end_date() -> None:
    extraction = ExtractionResult(
        document_type="project",
        items=[
            FieldDetection("Authors", "雅各波·扬纳奇 1/1", "Jacopo Iannacci", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="雅各波·扬纳奇"),
            FieldDetection("Time Information", "Published online 2024-08-01", "Published online 2024-08-01", 0, BoxNorm(0.1, 0.2, 0.3, 0.24), text_zh="2024年8月1日", enrichment={"time_type": "other"}),
            FieldDetection("Time Information", "Revised 2024-09-10", "Revised 2024-09-10", 0, BoxNorm(0.1, 0.3, 0.3, 0.34), text_zh="2024年9月10日", enrichment={"time_type": "other"}),
            FieldDetection("Time Information", "Accepted 2024-10-20", "Accepted 2024-10-20", 0, BoxNorm(0.1, 0.4, 0.3, 0.44), text_zh="2024年10月20日", enrichment={"time_type": "other"}),
        ],
    )

    _normalize_project_extraction(extraction)

    by_label = {item.label: item for item in extraction.items}
    assert by_label["End Date"].text_zh == "2024年10月20日"
    assert by_label["Start Date"].text_zh == "2024年7月20日"
    author_item = next(item for item in extraction.items if item.label == "Authors")
    assert author_item.enrichment["project_time_summary"] == "2024年7月20日至2024年10月20日"


def test_project_falls_back_to_year_only_and_generates_bounded_month_day() -> None:
    extraction = ExtractionResult(
        document_type="project",
        items=[
            FieldDetection("Authors", "雅各波·扬纳奇 1/1", "Jacopo Iannacci", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="雅各波·扬纳奇"),
            FieldDetection("Time Information", "2016", "2016", 0, BoxNorm(0.1, 0.2, 0.2, 0.24), text_zh="2016年", enrichment={"time_type": "other"}),
        ],
    )

    _normalize_project_extraction(extraction)

    by_label = {item.label: item for item in extraction.items}
    assert by_label["End Date"].text_zh
    assert by_label["End Date"].text_zh.startswith("2016年")
    assert "月" in by_label["End Date"].text_zh
    assert "日" in by_label["End Date"].text_zh
    assert by_label["Start Date"].text_zh


def test_project_source_removes_download_provider_clause() -> None:
    raw = "Downloaded by Shanghai Jiao Tong University; Provided by Wiley Online Library"
    assert _normalize_project_source_text(raw) == ""


def test_project_source_prefers_funding_clause_over_affiliation_clause() -> None:
    raw = (
        "Department of Chemical Engineering, Stanford University; "
        "This work was supported by the National Science Foundation under Grant No. 123456"
    )
    normalized = _normalize_project_source_text(raw)
    assert "supported by" in normalized.lower()
    assert "Department of Chemical Engineering" not in normalized


def test_project_source_keeps_single_best_candidate_after_salvage() -> None:
    extraction = ExtractionResult(
        document_type="project",
        meta={"project_kind": "paper_project", "author_name": "Alice Smith"},
        items=[
            FieldDetection("Authors", "Alice Smith 1/1", "Alice Smith", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="爱丽丝 1/1"),
            FieldDetection("Project Name", "项目名", "Paper Title", 0, BoxNorm(0.1, 0.2, 0.3, 0.24), text_zh="项目名"),
            FieldDetection("Project Source", "Downloaded by Shanghai Jiao Tong University", "Downloaded by Shanghai Jiao Tong University", 0, BoxNorm(0.1, 0.3, 0.4, 0.34), text_zh="由上海交通大学下载"),
            FieldDetection("Project Source", "This work was supported by the National Science Foundation under Grant No. 123456", "This work was supported by the National Science Foundation under Grant No. 123456", 0, BoxNorm(0.1, 0.35, 0.6, 0.39), text_zh="本研究受国家自然科学基金资助，项目编号123456"),
            FieldDetection("Project Source", "Alice Smith, Department of Chemical Engineering, Stanford University", "Alice Smith, Department of Chemical Engineering, Stanford University", 0, BoxNorm(0.1, 0.4, 0.5, 0.44), text_zh="Alice Smith，斯坦福大学化学工程系"),
            FieldDetection("Time Information", "Accepted 2024-10-20", "Accepted 2024-10-20", 0, BoxNorm(0.1, 0.5, 0.3, 0.54), text_zh="2024年10月20日", enrichment={"time_type": "other"}),
        ],
    )

    _normalize_project_extraction(extraction)

    project_sources = [item for item in extraction.items if item.label == "Project Source"]
    assert len(project_sources) == 1
    assert "downloaded by" not in (project_sources[0].text_en or project_sources[0].text).lower()
    assert "supported by" in (project_sources[0].text_en or project_sources[0].text).lower()


def test_project_source_prefers_author_related_candidate_when_no_funding() -> None:
    extraction = ExtractionResult(
        document_type="project",
        meta={"project_kind": "paper_project", "author_name": "Alice Smith"},
        items=[
            FieldDetection("Authors", "Alice Smith 1/1", "Alice Smith", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="爱丽丝 1/1"),
            FieldDetection("Project Name", "项目名", "Paper Title", 0, BoxNorm(0.1, 0.2, 0.3, 0.24), text_zh="项目名"),
            FieldDetection("Project Source", "Collaborative Center for Energy Materials", "Collaborative Center for Energy Materials", 1, BoxNorm(0.1, 0.3, 0.4, 0.34), text_zh="能源材料协同中心"),
            FieldDetection("Project Source", "Alice Smith, Department of Chemical Engineering, Stanford University", "Alice Smith, Department of Chemical Engineering, Stanford University", 0, BoxNorm(0.1, 0.35, 0.5, 0.39), text_zh="Alice Smith，斯坦福大学化学工程系"),
        ],
    )

    _normalize_project_extraction(extraction)

    project_sources = [item for item in extraction.items if item.label == "Project Source"]
    assert len(project_sources) == 1
    assert "Alice Smith" in (project_sources[0].text_en or project_sources[0].text)
