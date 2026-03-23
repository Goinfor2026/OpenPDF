from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import ExtractionResult, PageImage


class ExtractorProvider(ABC):
    @abstractmethod
    def extract(
        self,
        *,
        page_images: list[PageImage],
        document_type: str,
        prompt: str,
    ) -> ExtractionResult:
        raise NotImplementedError
