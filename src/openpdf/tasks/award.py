from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


class AwardTask(TaskSpec):
    @property
    def name(self) -> str:
        return "award"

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
        if label == "award name":
            return f"\u5956\u9879\u540d\u79f0\uff1a{item.text.strip()}"
        if label == "award date":
            return f"\u65f6\u95f4\uff1a{item.text.strip()}"
        if label == "issuing organization":
            return f"\u9881\u53d1\u673a\u6784\uff1a{item.text.strip()}"
        if label == "authors":
            return item.text.strip()
        return ""
