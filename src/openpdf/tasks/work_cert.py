from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


class WorkCertTask(TaskSpec):
    @property
    def name(self) -> str:
        return "work_cert"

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
        zh = (item.text_zh or "").strip()
        if zh:
            return zh
        return (item.text_en or "").strip()
