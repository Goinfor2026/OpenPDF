from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


class JournalTask(TaskSpec):
    @property
    def name(self) -> str:
        return "journal"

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
        if label == "journal name":
            return f"\u671f\u520a\uff1a{item.text.strip()}\n\u5f71\u54cd\u56e0\u5b50\uff1a{str(enrich.get('impact_factor', '')).strip()}"
        if label == "paper title":
            return (
                f"\u9898\u76ee\uff1a{item.text.strip()}\n"
                f"\u5f15\u7528\u6570\uff1a{str(enrich.get('citation_count', '')).strip()}\n"
                f"\u5377\u671f\u5e74\uff1a{str(enrich.get('volume_issue_year', '')).strip()}\n"
                f"\u8d77\u6b62\u9875\u7801\uff1a{str(enrich.get('page_range', '')).strip()}"
            )
        return ""
