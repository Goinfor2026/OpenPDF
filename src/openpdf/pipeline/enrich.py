from __future__ import annotations

from pathlib import Path
from typing import Any

from ..enrichment import enrich_extraction_jsons_interactive


def enrich_interactive(output_dir: str | Path, app_cfg: dict[str, Any]):
    return enrich_extraction_jsons_interactive(output_dir, app_cfg)
