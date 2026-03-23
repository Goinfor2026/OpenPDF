from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf import orchestrator
from src.openpdf.models import ExtractionResult, FieldDetection


def _make_sample_pdf(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Best Paper Award")
    doc.save(str(path))
    doc.close()


def test_award_extract_report_allows_missing_date_bbox(tmp_path: Path, monkeypatch) -> None:
    class _StubProvider:
        def extract(self, **kwargs):
            _ = self
            _ = kwargs
            return ExtractionResult(
                document_type="award",
                items=[
                    FieldDetection(label="Award Name", text="Best Paper Award", text_en="", page_index=0, bbox_norm=None),
                    FieldDetection(label="Award Date", text="", text_en="", page_index=0, bbox_norm=None),
                    FieldDetection(label="Issuing Organization", text="AAAI", text_en="", page_index=0, bbox_norm=None),
                    FieldDetection(label="Authors", text="陈逸晨 1/1", text_en="", page_index=0, bbox_norm=None),
                ],
            )

    monkeypatch.setattr(orchestrator, "_build_realtime_provider", lambda **kwargs: _StubProvider())

    input_dir = tmp_path / "award_inputs_missing"
    output_dir = tmp_path / "award_outputs_missing"
    input_dir.mkdir()
    _make_sample_pdf(input_dir / "award_missing_date.pdf")

    summary = orchestrator.run_journal_folder_extract_realtime(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Peter Yichen Chen",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.award.yaml"),
        use_mock=False,
    )

    assert summary["done"] == 1
    report_path = output_dir / "_workspace" / "missing_report.extract.json"
    assert report_path.exists()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(report) == 1
    assert report[0]["pdf"] == "award_missing_date.pdf"
    labels = {entry["label"]: entry["reason"] for entry in report[0]["missing_fields"]}
    assert labels["Award Date"] == "missing_text,missing_bbox"


def test_award_falls_back_to_source_name_for_issuing_org() -> None:
    extraction = ExtractionResult(
        document_type="award",
        items=[
            FieldDetection(label="Award Name", text="Best Paper Award", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Award Date", text="2026-03", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Issuing Organization", text="", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Conference Name", text="AAAI会议", text_en="AAAI Conference on Artificial Intelligence", page_index=0, bbox_norm=None),
            FieldDetection(label="Authors", text="陈逸晨 1/1", text_en="", page_index=0, bbox_norm=None),
        ],
    )

    orchestrator._normalize_award_extraction(extraction)

    by_label = {item.label: item for item in extraction.items}
    assert by_label["Award Date"].text
    assert by_label["Issuing Organization"].text == "AAAI会议"
    assert by_label["Issuing Organization"].text_en == "AAAI Conference on Artificial Intelligence"
