from __future__ import annotations

from typing import Any


def run_render_one(**kwargs: Any) -> dict[str, Any]:
    from ..orchestrator import run_journal_render_only

    return run_journal_render_only(**kwargs)


def run_render_folder(**kwargs: Any) -> dict[str, Any]:
    from ..orchestrator import run_journal_folder_render

    return run_journal_folder_render(**kwargs)
