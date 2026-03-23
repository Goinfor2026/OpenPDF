from __future__ import annotations

from typing import Any

from ..models import FieldDetection
from .base import TaskSpec


class ProjectTask(TaskSpec):
    @property
    def name(self) -> str:
        return "project"

    def build_prompt(self, *, pipe_cfg: dict[str, Any], author_name: str | None, input_pdf: str | None = None) -> str:
        _ = input_pdf
        resolved_author = (author_name or str(pipe_cfg.get("author", ""))).strip()
        author_zh_rule_desc = str(pipe_cfg.get("author_zh_rule_desc", "")).strip()
        prompt_template = self._resolve_prompt_template(pipe_cfg=pipe_cfg)
        return (
            prompt_template.replace("{author}", resolved_author)
            .replace("{author_zh_rule_desc}", author_zh_rule_desc)
        )

    def build_callout_text(self, item: FieldDetection) -> str:
        label = item.label.strip().lower()
        if label == "authors":
            return item.text.strip()
        if label == "project name":
            return item.text.strip()
        if label == "project source":
            return f"项目来源：{item.text.strip()}"
        if label in {"start date", "end date", "time information"}:
            return item.text_zh.strip() or item.text.strip()
        return ""

    @staticmethod
    def _resolve_prompt_template(*, pipe_cfg: dict[str, Any]) -> str:
        return str(pipe_cfg.get("prompt") or "")
