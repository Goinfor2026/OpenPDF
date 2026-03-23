from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..models import FieldDetection


class TaskSpec(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def build_prompt(self, *, pipe_cfg: dict[str, Any], author_name: str | None, input_pdf: str | None = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def build_callout_text(self, item: FieldDetection) -> str:
        raise NotImplementedError
