from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from openai import APIConnectionError, APIError, APITimeoutError, OpenAI

from ..models import BoxNorm, ExtractionResult, FieldDetection, PageImage
from .base import ExtractorProvider


def _build_messages(prompt: str, page_index: int, image_b64: str) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": "You are a precise document parser."},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": f"{prompt}\nCurrent page_index: {page_index}"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
            ],
        },
    ]


def _parse_bbox(raw_bbox: Any, *, page_width: int | None = None, page_height: int | None = None) -> BoxNorm | None:
    if not isinstance(raw_bbox, list) or len(raw_bbox) != 4:
        return None
    try:
        x0 = float(raw_bbox[0])
        y0 = float(raw_bbox[1])
        x1 = float(raw_bbox[2])
        y1 = float(raw_bbox[3])
        if max(x0, y0, x1, y1) > 1.0 and page_width and page_height:
            x0 /= float(page_width)
            x1 /= float(page_width)
            y0 /= float(page_height)
            y1 /= float(page_height)
        return BoxNorm(x0=x0, y0=y0, x1=x1, y1=y1)
    except (TypeError, ValueError):
        return None


def _parse_extraction(
    parsed: dict[str, Any],
    *,
    document_type: str,
    default_page_index: int,
    page_width: int | None = None,
    page_height: int | None = None,
) -> ExtractionResult:
    items: list[FieldDetection] = []
    for it in parsed.get("items", []):
        bbox_norm = _parse_bbox(it.get("bbox_norm"), page_width=page_width, page_height=page_height)
        items.append(
            FieldDetection(
                label=str(it.get("label", "")),
                text=str(it.get("text", "")),
                text_en=str(it.get("text_en", "")),
                page_index=int(it.get("page_index", default_page_index)),
                bbox_norm=bbox_norm,
                text_zh=str(it.get("text_zh", "")),
                kind=str(it.get("kind", "target") or "target"),
                enrichment=dict(it.get("enrichment", {}) or {}),
                layout=dict(it.get("layout", {}) or {}),
            )
        )
    return ExtractionResult(
        document_type=document_type,
        items=items,
        meta=dict(parsed.get("meta", {}) or {}),
    )


class OpenAICompatibleProvider(ExtractorProvider):
    def __init__(
        self,
        *,
        api_key_env: str,
        model: str,
        base_url: str,
        temperature: float = 0.1,
        max_retries: int = 3,
        timeout_seconds: int = 120,
        page_concurrency: int = 1,
    ) -> None:
        self.api_key_env = api_key_env
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.max_retries = max_retries
        self.timeout_seconds = timeout_seconds
        self.page_concurrency = max(1, int(page_concurrency))

    def extract(
        self,
        *,
        page_images: list[PageImage],
        document_type: str,
        prompt: str,
    ) -> ExtractionResult:
        api_key = os.getenv(self.api_key_env)
        if not api_key:
            raise RuntimeError(f"Missing API key env: {self.api_key_env}")
        # Disable SDK internal retries to avoid multiplying with our explicit retry loop.
        client = OpenAI(api_key=api_key, base_url=self.base_url, timeout=self.timeout_seconds, max_retries=0)

        merged_items = self._extract_pages(
            client=client,
            page_images=page_images,
            document_type=document_type,
            prompt=prompt,
        )
        return ExtractionResult(document_type=document_type, items=merged_items)

    def _extract_pages(
        self,
        *,
        client: OpenAI,
        page_images: list[PageImage],
        document_type: str,
        prompt: str,
    ) -> list[FieldDetection]:
        if len(page_images) > 1:
            configured_workers = self._configured_page_workers(document_type=document_type, total_pages=len(page_images))
            if configured_workers > 1:
                return self._extract_pages_concurrent(
                    client=client,
                    page_images=page_images,
                    document_type=document_type,
                    prompt=prompt,
                    max_workers=configured_workers,
                )

        merged_items: list[FieldDetection] = []
        for page in page_images:
            merged_items.extend(
                self._extract_single_page(
                    client=client,
                    page=page,
                    document_type=document_type,
                    prompt=prompt,
                )
            )
        return merged_items

    def _extract_pages_concurrent(
        self,
        *,
        client: OpenAI,
        page_images: list[PageImage],
        document_type: str,
        prompt: str,
        max_workers: int,
    ) -> list[FieldDetection]:
        page_results: dict[int, list[FieldDetection]] = {}

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {
                executor.submit(
                    self._extract_single_page,
                    client=client,
                    page=page,
                    document_type=document_type,
                    prompt=prompt,
                ): page.page_index
                for page in page_images
            }
            for future in as_completed(future_map):
                page_results[future_map[future]] = future.result()

        merged_items: list[FieldDetection] = []
        for page in sorted(page_images, key=lambda item: item.page_index):
            merged_items.extend(page_results.get(page.page_index, []))
        return merged_items

    def _configured_page_workers(self, *, document_type: str, total_pages: int) -> int:
        if self.page_concurrency > 1:
            return min(self.page_concurrency, total_pages)
        if document_type.strip().lower() != "work_cert":
            return 1
        raw = os.getenv("OPENPDF_WORK_CERT_PAGE_CONCURRENCY", "").strip()
        if not raw:
            return min(3, total_pages)
        try:
            value = int(raw)
        except ValueError:
            return min(3, total_pages)
        return max(1, min(value, total_pages))

    def _extract_single_page(
        self,
        *,
        client: OpenAI,
        page: PageImage,
        document_type: str,
        prompt: str,
    ) -> list[FieldDetection]:
        parsed = self._call_json_with_retry(
            client=client,
            prompt=prompt,
            page_index=page.page_index,
            image_b64=page.image_b64,
        )
        res = _parse_extraction(
            parsed,
            document_type=document_type,
            default_page_index=page.page_index,
            page_width=page.width,
            page_height=page.height,
        )
        return res.items

    def _call_json_with_retry(
        self,
        *,
        client: OpenAI,
        prompt: str,
        page_index: int,
        image_b64: str,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = client.chat.completions.create(
                    model=self.model,
                    messages=_build_messages(prompt, page_index, image_b64),
                    response_format={"type": "json_object"},
                    temperature=self.temperature,
                )
                content = (resp.choices[0].message.content or "").strip()
                return json.loads(content)
            except (APIConnectionError, APITimeoutError) as exc:
                last_exc = exc
                if attempt == self.max_retries:
                    break
                time.sleep(2 ** (attempt - 1))
            except APIError:
                raise
        raise RuntimeError(f"OpenAI-compatible request failed after {self.max_retries} attempts: {last_exc}")


class OpenAICompatibleBatchProvider:
    def __init__(
        self,
        *,
        api_key_env: str,
        model: str,
        base_url: str,
        temperature: float = 0.1,
        timeout_seconds: int = 120,
        completion_window: str = "24h",
        poll_interval_seconds: int = 10,
    ) -> None:
        self.api_key_env = api_key_env
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds
        self.completion_window = completion_window
        self.poll_interval_seconds = poll_interval_seconds

    def extract_many(
        self,
        *,
        requests: dict[str, PageImage],
        source_names: dict[str, str],
        document_type: str,
        prompt: str,
        workspace_dir: Path,
    ) -> dict[str, ExtractionResult]:
        api_key = os.getenv(self.api_key_env)
        if not api_key:
            raise RuntimeError(f"Missing API key env: {self.api_key_env}")
        client = OpenAI(api_key=api_key, base_url=self.base_url, timeout=self.timeout_seconds, max_retries=0)

        workspace_dir.mkdir(parents=True, exist_ok=True)
        req_path = workspace_dir / "batch_requests.jsonl"
        self._write_requests_jsonl(
            req_path=req_path,
            requests=requests,
            source_names=source_names,
            prompt=prompt,
            workspace_dir=workspace_dir,
        )

        with req_path.open("rb") as f:
            batch_file = client.files.create(file=f, purpose="batch")
        batch = client.batches.create(
            input_file_id=batch_file.id,
            endpoint="/v1/chat/completions",
            completion_window=self.completion_window,
        )
        print(f"[batch] submitted batch_id={batch.id}")
        batch = self._wait_batch(client=client, batch_id=batch.id)

        if batch.status != "completed":
            raise RuntimeError(f"Batch not completed. status={batch.status}")
        output_id = getattr(batch, "output_file_id", None)
        if not output_id:
            raise RuntimeError("Batch completed but output_file_id is empty")

        content = client.files.content(output_id).text
        out_map: dict[str, ExtractionResult] = {}
        for line in content.splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            custom_id = str(rec.get("custom_id", ""))
            source_name = source_names.get(custom_id, custom_id)
            body = rec.get("response", {}).get("body", {})
            msg = body.get("choices", [{}])[0].get("message", {})
            msg_content = (msg.get("content") or "").strip()
            parsed = json.loads(msg_content)
            page = requests[custom_id]
            (workspace_dir / f"{source_name}.batch.response.json").write_text(
                json.dumps(parsed, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            out_map[custom_id] = _parse_extraction(
                parsed,
                document_type=document_type,
                default_page_index=page.page_index,
                page_width=page.width,
                page_height=page.height,
            )
        return out_map

    def _wait_batch(self, *, client: OpenAI, batch_id: str):
        while True:
            batch = client.batches.retrieve(batch_id)
            status = str(getattr(batch, "status", "unknown"))
            print(f"[batch] status={status}")
            if status in ("completed", "failed", "expired", "cancelled"):
                return batch
            time.sleep(self.poll_interval_seconds)

    def _write_requests_jsonl(
        self,
        *,
        req_path: Path,
        requests: dict[str, PageImage],
        source_names: dict[str, str],
        prompt: str,
        workspace_dir: Path,
    ) -> None:
        lines: list[str] = []
        for custom_id, page in requests.items():
            body = {
                "model": self.model,
                "messages": _build_messages(prompt, page.page_index, page.image_b64),
                "response_format": {"type": "json_object"},
                "temperature": self.temperature,
            }
            row = {
                "custom_id": custom_id,
                "method": "POST",
                "url": "/v1/chat/completions",
                "body": body,
            }
            lines.append(json.dumps(row, ensure_ascii=False))
            source_name = source_names.get(custom_id, custom_id)
            (workspace_dir / f"{source_name}.batch.request.json").write_text(
                json.dumps(row, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        req_path.write_text("\n".join(lines), encoding="utf-8")


QwenProvider = OpenAICompatibleProvider
