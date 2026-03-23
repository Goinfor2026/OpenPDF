from __future__ import annotations

import json
from pathlib import Path

import fitz

from src.openpdf.orchestrator import run_journal_folder_end_to_end, run_project_folder_e2e


def _make_sample_pdf(path: Path, *, lines: list[str]) -> None:
    doc = fitz.open()
    for _ in range(2):
        page = doc.new_page(width=595, height=842)
        y = 100
        for line in lines:
            page.insert_text((72, y), line)
            y += 60
    doc.save(str(path))
    doc.close()


def test_project_end_to_end_folder_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "project_inputs"
    output_dir = tmp_path / "project_outputs"
    input_dir.mkdir()
    router_dir = input_dir / "_router_json"
    router_dir.mkdir()
    _make_sample_pdf(input_dir / "project_a（已分流）.pdf", lines=["Alice Zhang", "Project A"])
    _make_sample_pdf(input_dir / "project_b（已分流）.pdf", lines=["Alice Zhang", "Project B"])
    (router_dir / "project_a.router.json").write_text(json.dumps({"project_kind": "paper_project"}, ensure_ascii=False), encoding="utf-8")
    (router_dir / "project_b.router.json").write_text(json.dumps({"project_kind": "paper_project"}, ensure_ascii=False), encoding="utf-8")

    summary = run_journal_folder_end_to_end(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Alice Zhang",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.project.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "end_to_end"
    assert Path(summary["final_pdf"]).exists()
    sorted_dir = next(path for path in output_dir.iterdir() if path.is_dir() and path.name.endswith("已排序）"))
    assert sorted_dir.exists()
    assert (sorted_dir / "ranking.json").exists()
    assert (sorted_dir / "ranking.csv").exists()
    assert (sorted_dir / "项目目录.docx").exists()
    assert (sorted_dir / "项目目录.pdf").exists()
    ranked_pdf = next(path for path in sorted_dir.glob("*.pdf") if "排序1" in path.name)
    ranked_doc = fitz.open(str(ranked_pdf))
    try:
        assert ranked_doc.page_count == 2
    finally:
        ranked_doc.close()
    final_doc = fitz.open(str(summary["final_pdf"]))
    try:
        assert final_doc.page_count == 5
    finally:
        final_doc.close()
    ranking = json.loads((sorted_dir / "ranking.json").read_text(encoding="utf-8"))
    assert [item["start_page"] for item in ranking["items"]] == [2, 4]


def test_project_router_to_end_to_end_with_mock(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "skip")

    input_dir = tmp_path / "project_raw_inputs"
    output_dir = tmp_path / "project_outputs"
    input_dir.mkdir()
    _make_sample_pdf(
        input_dir / "project_a.pdf",
        lines=[
            "Controlling Polymer Morphology in Blade-Coated All-Polymer Solar Cells",
            "Alice Zhang",
            "Acknowledgments",
            "This work was supported by the National Science Foundation under Grant No. 123456",
        ],
    )

    summary = run_project_folder_e2e(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name="Alice Zhang",
        app_config_path=Path("configs/app.yaml"),
        pipeline_config_path=Path("configs/pipeline.project.yaml"),
        router_config_path=Path("configs/pipeline.project.yaml"),
        use_mock=True,
    )

    assert summary["mode"] == "project_e2e"
    assert Path(summary["routed_dir"]).exists()
    assert Path(summary["final_pdf"]).exists()
