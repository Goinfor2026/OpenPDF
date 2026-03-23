from __future__ import annotations

from typing import Any


def run_extract_one(**kwargs: Any) -> dict[str, Any]:
    from ..orchestrator import run_journal_extract_only

    return run_journal_extract_only(**kwargs)


def run_extract_folder_realtime(**kwargs: Any) -> dict[str, Any]:
    from ..orchestrator import run_journal_folder_extract_realtime

    return run_journal_folder_extract_realtime(**kwargs)
