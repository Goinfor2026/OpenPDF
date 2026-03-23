import fitz

from src.openpdf.enrichment import _journal_page_range_fallback
from src.openpdf.models import BoxNorm, ExtractionResult, FieldDetection
from src.openpdf.orchestrator import _missing_extraction_items
from src.openpdf.providers.openai_compatible import _parse_extraction
from src.openpdf.rendering.callouts import _score_candidate


def test_parse_extraction_preserves_obstacle_items() -> None:
    parsed = {
        "items": [
            {"label": "Paper Title", "bbox_norm": [0.1, 0.1, 0.4, 0.2], "text": "title"},
            {"label": "Text Obstacle", "kind": "obstacle", "bbox_norm": [0.45, 0.45, 0.8, 0.8]},
        ]
    }

    result = _parse_extraction(parsed, document_type="journal", default_page_index=0)

    assert len(result.items) == 2
    assert result.items[1].label == "Text Obstacle"
    assert result.items[1].kind == "obstacle"
    assert result.items[1].bbox_norm is not None


def test_soft_obstacle_penalty_reduces_candidate_score() -> None:
    page_rect = fitz.Rect(0, 0, 600, 800)
    target_rect = fitz.Rect(100, 100, 180, 140)
    candidate_rect = fitz.Rect(220, 100, 340, 150)
    obstacle_rect = fitz.Rect(230, 105, 335, 145)
    layout_cfg = {"soft_text_overlap_penalty": 120}

    base_score = _score_candidate(
        candidate_rect,
        target_rect,
        page_rect,
        min_gap=14,
        max_distance=400,
        obstacles=[],
        soft_obstacles=[],
        field_label="Paper Title",
        candidate_tag="right_top",
        layout_cfg=layout_cfg,
    )
    penalized_score = _score_candidate(
        candidate_rect,
        target_rect,
        page_rect,
        min_gap=14,
        max_distance=400,
        obstacles=[],
        soft_obstacles=[obstacle_rect],
        field_label="Paper Title",
        candidate_tag="right_top",
        layout_cfg=layout_cfg,
    )

    assert penalized_score < base_score


def test_journal_page_range_fallback_uses_pdf_page_count(tmp_path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    for _ in range(12):
        doc.new_page()
    doc.save(pdf_path)
    doc.close()

    value = _journal_page_range_fallback({"meta": {"source_pdf_path": str(pdf_path)}})

    assert value == "1-12"


def test_missing_extraction_items_ignores_obstacles() -> None:
    extraction = ExtractionResult(
        document_type="journal",
        items=[
            FieldDetection("Paper Title", "", "", 0, None),
            FieldDetection("Text Obstacle", "", "", 0, BoxNorm(0.1, 0.1, 0.2, 0.2), kind="obstacle"),
        ],
    )

    missing = _missing_extraction_items(extraction)

    assert len(missing) == 1
    assert missing[0]["label"] == "Paper Title"
