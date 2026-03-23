from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


class ConferenceTask(TaskSpec):
    @property
    def name(self) -> str:
        return "conference"

    def build_prompt(self, *, pipe_cfg: dict[str, Any], author_name: str | None, input_pdf: str | None = None) -> str:
        _ = input_pdf
        resolved_author = (author_name or str(pipe_cfg.get("author", ""))).strip()
        author_zh_rule_desc = str(pipe_cfg.get("author_zh_rule_desc", "")).strip()
        prompt_template = str(pipe_cfg["prompt"])
        return (
            prompt_template.replace("{author}", resolved_author)
            .replace("{author_zh_rule_desc}", author_zh_rule_desc)
        )

    def build_callout_text(self, item: FieldDetection) -> str:
        label = item.label.strip().lower()
        enrich = item.enrichment or {}
        if label == "authors":
            return item.text.strip()
        if label == "conference name":
            return (
                f"会议：{item.text.strip()}\n"
                f"时间：{str(enrich.get('conference_time', '')).strip()}\n"
                f"地点：{str(enrich.get('conference_location', '')).strip()}"
            )
        if label == "paper title":
            return f"题目：{item.text.strip()}"
        return ""
