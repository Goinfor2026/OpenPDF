from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.enrichment import enrich_extraction_jsons_interactive
from src.openpdf.models import BoxNorm, ExtractionResult, FieldDetection
from src.openpdf.orchestrator import (
    _enrich_work_cert_summary_interactive,
    _normalize_work_cert_extraction,
    run_journal_folder_end_to_end,
)
from src.openpdf.sorting import run_work_cert_folder_sort
from src.openpdf.stages import draw_boxes_on_pdf


def test_work_cert_end_to_end_folder_with_mock_derives_missing_end_date(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(AssertionError("should not prompt")))

    input_dir = tmp_path / "work_cert_inputs"
    output_dir = tmp_path / "work_cert_outputs"
    input_dir.mkdir()

    doc = fitz.open()
    page1 = doc.new_page(width=595, height=842)
    page1.insert_text((72, 100), "Zhang San")
    page1.insert_text((72, 160), "Example Technology Co., Ltd.")
    page2 = doc.new_page(width=595, height=842)
    page2.insert_text((72, 100), "Senior R&D Engineer")
    page2.insert_text((72, 160), "2021-03-15")
    page2.insert_text((72, 220), "2 years 3 months")
    doc.save(str(input_dir / "work_cert_a.pdf"))
    doc.close()

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Zhang San",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.work_cert.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert summary["final_pdf"] == ""
    sorted_dir = output_dir / "work_cert_inputs（已排序）"
    assert (sorted_dir / "2021年3月15日至2023年6月15日.pdf").exists()
    assert (sorted_dir / "工作空档期汇总.docx").exists()

    result_json = output_dir / "work_cert_a.extraction.json"
    data = json.loads(result_json.read_text(encoding="utf-8"))
    by_label = {it["label"]: it for it in data["items"] if it["label"] != "Time Information"}
    expected_summary = "2021年3月15日-2023年6月15日，张三在示例科技有限公司担任高级研发工程师"
    assert by_label["Employee Name"]["enrichment"]["work_cert_summary"] == expected_summary
    assert by_label["Employer"]["enrichment"]["work_cert_summary"] == expected_summary
    assert by_label["Job Title"]["enrichment"]["work_cert_summary"] == expected_summary


def test_work_cert_enrichment_prefers_period_without_prompt(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(AssertionError("should not prompt")))

    output_dir = tmp_path / "work_cert_outputs"
    output_dir.mkdir()
    payload = {
        "document_type": "work_cert",
        "items": [
            {"label": "Employee Name", "text": "Zhang San", "text_zh": "张三", "text_en": "Zhang San"},
            {"label": "Employer", "text": "Example Co", "text_zh": "示例公司", "text_en": "Example Co"},
            {"label": "Job Title", "text": "Senior Engineer", "text_zh": "高级工程师", "text_en": "Senior Engineer"},
            {
                "label": "Time Information",
                "text": "dal 28.02.2022 al 30.09.2022",
                "text_zh": "2022年2月28日至2022年9月30日",
                "text_en": "from 28.02.2022 to 30.09.2022",
                "enrichment": {"time_type": "period"},
            },
        ],
    }
    target = output_dir / "sample.extraction.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    stats = enrich_extraction_jsons_interactive(output_dir, app_cfg={})
    assert stats["updated"] == 1

    data = json.loads(target.read_text(encoding="utf-8"))
    employee = next(it for it in data["items"] if it["label"] == "Employee Name")
    assert employee["enrichment"]["work_cert_summary"] == "2022年2月28日至2022年9月30日，张三在示例公司担任高级工程师"


def test_work_cert_normalize_formats_time_values_and_enforces_unique_core_types() -> None:
    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection("Employee Name", "", "", 0, BoxNorm(0.1, 0.1, 0.2, 0.2), text_zh=""),
            FieldDetection("Employee Name", "Zhang San", "Zhang San", 1, BoxNorm(0.1, 0.1, 0.2, 0.2), text_zh="张三"),
            FieldDetection("Employer", "Example Co", "Example Co", 1, BoxNorm(0.1, 0.2, 0.3, 0.25), text_zh="示例公司"),
            FieldDetection("Job Title", "Senior Engineer", "Senior Engineer", 3, BoxNorm(0.1, 0.3, 0.25, 0.35), text_zh="高级工程师"),
            FieldDetection(
                "Time Information",
                "2021-03",
                "2021-03",
                0,
                BoxNorm(0.1, 0.4, 0.22, 0.45),
                text_zh="",
                enrichment={"time_type": "entry_date"},
            ),
            FieldDetection(
                "Time Information",
                "2021-04",
                "2021-04",
                1,
                BoxNorm(0.1, 0.46, 0.22, 0.5),
                text_zh="",
                enrichment={"time_type": "entry_date"},
            ),
            FieldDetection(
                "Time Information",
                "from 2021-03-15 to 2022-03-14",
                "from 2021-03-15 to 2022-03-14",
                2,
                BoxNorm(0.1, 0.52, 0.24, 0.56),
                text_zh="",
                enrichment={"time_type": "period"},
            ),
            FieldDetection(
                "Time Information",
                "2 years",
                "2 years",
                3,
                BoxNorm(0.1, 0.58, 0.24, 0.62),
                text_zh="",
                enrichment={"time_type": "duration"},
            ),
            FieldDetection(
                "Time Information",
                "2021/2022",
                "2021/2022",
                4,
                BoxNorm(0.1, 0.64, 0.24, 0.68),
                text_zh="2021/2022学年",
                enrichment={"time_type": "academic_year"},
            ),
        ],
    )

    _normalize_work_cert_extraction(extraction)

    by_label = {item.label: item for item in extraction.items if item.label != "Time Information"}
    time_items = [item for item in extraction.items if item.label == "Time Information"]
    assert len(extraction.items) == 8
    assert by_label["Employee Name"].page_index == 1
    assert by_label["Employer"].page_index == 1
    assert by_label["Job Title"].page_index == 3
    assert [item.page_index for item in time_items] == [0, 1, 2, 3, 4]
    assert [item.text_zh for item in time_items] == [
        "2021年3月",
        "2021年4月",
        "2021年3月15日至2022年3月14日",
        "2年",
        "2021/2022学年",
    ]
    assert [item.enrichment["time_type"] for item in time_items] == [
        "entry_date",
        "other",
        "period",
        "duration",
        "academic_year",
    ]


def test_work_cert_summary_callout_draws_only_on_first_page(tmp_path: Path) -> None:
    input_pdf = tmp_path / "work_cert.pdf"
    output_pdf = tmp_path / "work_cert_annotated.pdf"

    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.new_page(width=595, height=842)
    doc.save(str(input_pdf))
    doc.close()

    summary = "2022年2月28日至2022年9月30日，张三在示例公司担任讲师"
    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection(
                "Employee Name",
                "Zhang San",
                "Zhang San",
                0,
                BoxNorm(0.1, 0.1, 0.2, 0.14),
                text_zh="张三",
                enrichment={"work_cert_summary": summary},
            ),
            FieldDetection(
                "Job Title",
                "Lecturer",
                "Lecturer",
                1,
                BoxNorm(0.1, 0.1, 0.25, 0.14),
                text_zh="讲师",
                enrichment={"work_cert_summary": summary},
            ),
        ],
    )

    _, report = draw_boxes_on_pdf(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        extraction=extraction,
        box_color=(1.0, 0.0, 0.0),
        box_width=1.0,
        text_style={},
        layout_cfg={},
        arrow_cfg={},
        callout_text_builder=lambda item: item.text_zh,
    )

    assert output_pdf.exists()
    assert report["callouts_drawn"] == 3


def test_work_cert_reclassifies_implicit_year_period_to_duration() -> None:
    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection(
                "Time Information",
                "本年度",
                "this year",
                0,
                BoxNorm(0.1, 0.1, 0.2, 0.12),
                text_zh="本年度",
                enrichment={"time_type": "period"},
            ),
        ],
    )

    _normalize_work_cert_extraction(extraction)

    time_item = extraction.items[0]
    assert time_item.enrichment["time_type"] == "duration"
    assert time_item.text_zh == "1年"


def test_work_cert_summary_derives_missing_entry_date_from_end_date_and_duration(monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: (_ for _ in ()).throw(AssertionError("should not prompt")))

    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection("Employee Name", "Zhang San", "Zhang San", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="张三"),
            FieldDetection("Employer", "Example Co", "Example Co", 0, BoxNorm(0.1, 0.2, 0.3, 0.24), text_zh="示例公司"),
            FieldDetection("Job Title", "Engineer", "Engineer", 0, BoxNorm(0.1, 0.3, 0.2, 0.34), text_zh="工程师"),
            FieldDetection(
                "Time Information",
                "2015-12-31",
                "2015-12-31",
                0,
                BoxNorm(0.1, 0.4, 0.2, 0.44),
                text_zh="2015年12月31日",
                enrichment={"time_type": "end_date"},
            ),
            FieldDetection(
                "Time Information",
                "7 months",
                "7 months",
                0,
                BoxNorm(0.1, 0.5, 0.2, 0.54),
                text_zh="7个月",
                enrichment={"time_type": "duration"},
            ),
        ],
    )

    _enrich_work_cert_summary_interactive(extraction)

    employee = next(it for it in extraction.items if it.label == "Employee Name")
    assert employee.enrichment["summary_entry_date"] == "2015年5月31日"
    assert employee.enrichment["summary_end_date"] == "2015年12月31日"
    assert employee.enrichment["work_cert_summary"] == "2015年5月31日-2015年12月31日，张三在示例公司担任工程师"


def test_work_cert_downgrades_document_valid_until_to_other() -> None:
    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection(
                "Time Information",
                "Documento valido fino al 02/08/2023",
                "Document valid until 02/08/2023",
                0,
                BoxNorm(0.1, 0.1, 0.2, 0.12),
                text_zh="2023年8月2日",
                enrichment={"time_type": "end_date"},
            ),
        ],
    )

    _normalize_work_cert_extraction(extraction)

    time_item = extraction.items[0]
    assert time_item.enrichment["time_type"] == "other"


def test_work_cert_prompts_for_outlier_time_and_downgrades_when_rejected(monkeypatch) -> None:
    prompts: list[str] = []

    def _fake_input(prompt: str) -> str:
        prompts.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", _fake_input)

    extraction = ExtractionResult(
        document_type="work_cert",
        items=[
            FieldDetection("Employee Name", "Zhang San", "Zhang San", 0, BoxNorm(0.1, 0.1, 0.2, 0.12), text_zh="张三"),
            FieldDetection("Employer", "Example Co", "Example Co", 0, BoxNorm(0.1, 0.2, 0.3, 0.24), text_zh="示例公司"),
            FieldDetection("Job Title", "Engineer", "Engineer", 0, BoxNorm(0.1, 0.3, 0.2, 0.34), text_zh="工程师"),
            FieldDetection(
                "Time Information",
                "2015-06-01",
                "2015-06-01",
                0,
                BoxNorm(0.1, 0.4, 0.2, 0.44),
                text_zh="2015年6月1日",
                enrichment={"time_type": "entry_date"},
            ),
            FieldDetection(
                "Time Information",
                "1 year",
                "1 year",
                0,
                BoxNorm(0.1, 0.5, 0.2, 0.54),
                text_zh="1年",
                enrichment={"time_type": "duration"},
            ),
            FieldDetection(
                "Time Information",
                "2023-08-02",
                "2023-08-02",
                2,
                BoxNorm(0.1, 0.6, 0.2, 0.64),
                text_zh="2023年8月2日",
                enrichment={"time_type": "end_date"},
            ),
        ],
    )

    _enrich_work_cert_summary_interactive(extraction)

    outlier = next(it for it in extraction.items if it.page_index == 2)
    employee = next(it for it in extraction.items if it.label == "Employee Name")
    assert len(prompts) == 1
    assert "page=3" in prompts[0]
    assert "text=2023-08-02" in prompts[0]
    assert outlier.enrichment["time_type"] == "other"
    assert employee.enrichment["summary_end_date"] == "2016年6月1日"


def test_work_cert_sort_renames_by_date_and_generates_gap_docx(tmp_path: Path) -> None:
    input_dir = tmp_path / "inputs"
    output_dir = tmp_path / "outputs"
    json_dir = output_dir
    annotated_dir = output_dir / "inputs（已标注）"
    sorted_dir = output_dir / "inputs（已排序）"
    input_dir.mkdir()
    output_dir.mkdir()
    annotated_dir.mkdir()

    for stem in ("a", "b"):
        doc = fitz.open()
        doc.new_page(width=595, height=842)
        doc.save(str(input_dir / f"{stem}.pdf"))
        doc.save(str(annotated_dir / f"{stem}（已标注）.pdf"))
        doc.close()

    payloads = {
        "a": ("2003年3月3日", "2005年3月3日"),
        "b": ("2005年7月5日", "2006年7月5日"),
    }
    for stem, (entry_date, end_date) in payloads.items():
        data = {
            "document_type": "work_cert",
            "items": [
                {
                    "label": "Employee Name",
                    "text": "Zhang San",
                    "text_en": "Zhang San",
                    "text_zh": "张三",
                    "enrichment": {
                        "summary_entry_date": entry_date,
                        "summary_end_date": end_date,
                        "work_cert_summary": f"{entry_date}-{end_date}，张三在示例公司担任工程师",
                    },
                }
            ],
        }
        (json_dir / f"{stem}.extraction.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = run_work_cert_folder_sort(
        input_dir=input_dir,
        json_dir=json_dir,
        output_dir=output_dir,
        app_config_path=Path("configs/app.yaml"),
    )

    assert summary["mode"] == "work_cert_sort"
    assert (sorted_dir / "2003年3月3日至2005年3月3日.pdf").exists()
    assert (sorted_dir / "2005年7月5日至2006年7月5日.pdf").exists()
    gap_docx = sorted_dir / "工作空档期汇总.docx"
    assert gap_docx.exists()
