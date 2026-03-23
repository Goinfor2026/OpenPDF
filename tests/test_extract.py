from pathlib import Path

from src.openpdf.io.yaml_io import load_yaml


def test_extract_config_loads() -> None:
    cfg = load_yaml(Path("configs/pipeline.journal.yaml"))
    assert cfg.get("document_type") == "journal"
