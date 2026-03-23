from __future__ import annotations

from src.openpdf import orchestrator
from src.openpdf.models import ExtractionResult, FieldDetection


def test_award_falls_back_to_year_only_date() -> None:
    extraction = ExtractionResult(
        document_type="award",
        items=[
            FieldDetection(label="Award Name", text="Best Paper Award 2025", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Award Date", text="", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Issuing Organization", text="", text_en="", page_index=0, bbox_norm=None),
            FieldDetection(label="Conference Name", text="SIGGRAPH 2025", text_en="SIGGRAPH 2025", page_index=0, bbox_norm=None),
            FieldDetection(label="Authors", text="陈逸晨 1/1", text_en="", page_index=0, bbox_norm=None),
        ],
    )

    orchestrator._normalize_award_extraction(extraction)

    by_label = {item.label: item for item in extraction.items}
    assert by_label["Award Date"].text == "2025年"
