from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.orchestrator import run_journal_pipeline


def _make_sample_pdf(path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Alice Zhang")
    page.insert_text((72, 160), "International Journal of Tests")
    page.insert_text((72, 220), "A Minimal End-to-End PDF Flow")
    doc.save(str(path))
    doc.close()


def test_draw_boxes_with_mock(tmp_path: Path) -> None:
    input_pdf = tmp_path / "sample.pdf"
    output_pdf = tmp_path / "boxed.pdf"
    output_json = tmp_path / "result.json"
    _make_sample_pdf(input_pdf)

    run_journal_pipeline(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        output_json=output_json,
        author_name="Alice Zhang",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.journal.yaml"),
        use_mock=True,
    )

    assert output_pdf.exists()
    data = json.loads(output_json.read_text(encoding="utf-8"))
    assert data["document_type"] == "journal"
    assert len(data["items"]) >= 3
