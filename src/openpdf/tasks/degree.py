from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


class DegreeTask(TaskSpec):
    @property
    def name(self) -> str:
        return "degree"

    def build_prompt(self, *, pipe_cfg: dict[str, Any], author_name: str | None, input_pdf: str | None = None) -> str:
        _ = input_pdf
        resolved_author = (author_name or str(pipe_cfg.get("author", ""))).strip()
        if author_name and author_name.strip():
            author_zh_rule_desc = resolved_author if _contains_cjk(resolved_author) else ""
        else:
            author_zh_rule_desc = str(pipe_cfg.get("author_zh_rule_desc", "")).strip()
        prompt_template = str(pipe_cfg["prompt"])
        return (
            prompt_template.replace("{author}", resolved_author)
            .replace("{author_zh_rule_desc}", author_zh_rule_desc)
        )

    def build_callout_text(self, item: FieldDetection) -> str:
        zh = item.text_zh.strip()
        return zh or item.text.strip()
