from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import fitz
from openai import OpenAI

from .models import PageImage
from .stages import render_pages_to_base64
from .yaml_io import load_yaml


def _load_router_cfg(path: str | Path) -> dict[str, Any]:
    raw = load_yaml(path)
    router_cfg = dict(raw.get("router", {}) or {})
    return router_cfg if router_cfg else raw


def _router_output_root(output_dir_arg: str | None) -> Path:
    if output_dir_arg:
        return Path(output_dir_arg)
    return Path("runs") / "project" / "inbox"


def _resolve_auto_output_dir(*, input_dir: Path, base_output_dir: Path) -> Path:
    return base_output_dir / (input_dir.name if input_dir.name.endswith("_results") else f"{input_dir.name}_results")


def _build_router_prompt(template: str, pages: list[PageImage]) -> str:
    page_numbers = ", ".join(str(page.page_index + 1) for page in pages)
    return template.replace("{page_numbers}", page_numbers)


def _build_router_messages(prompt: str, pages: list[PageImage]) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for page in pages:
        content.append({"type": "text", "text": f"Page {page.page_index + 1}"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{page.image_b64}"}})
    return [
        {"role": "system", "content": "You are a precise PDF routing assistant."},
        {"role": "user", "content": content},
    ]


def _normalize_role(value: str) -> str:
    normalized = re.sub(r"[^a-z_]", "", (value or "").strip().lower())
    mapping = {
        "titlepage": "title",
        "papertitle": "title",
        "author": "authors",
        "authorspage": "authors",
        "acknowledgment": "acknowledgments",
        "acknowledgements": "acknowledgments",
        "acknowledgmentsection": "acknowledgments",
        "acknowledgementssection": "acknowledgments",
        "fundings": "funding",
        "fundingsection": "funding",
    }
    normalized = mapping.get(normalized, normalized)
    return normalized if normalized in {"title", "authors", "acknowledgments", "funding"} else ""


def _normalize_project_kind(value: str) -> str:
    normalized = re.sub(r"[^a-z_]", "", (value or "").strip().lower())
    if normalized in {"paper", "paperproject", "academicpaper", "paper_project"}:
        return "paper_project"
    return "uncertain"


def _parse_router_batch_response(raw: dict[str, Any], *, pages: list[PageImage]) -> dict[str, Any]:
    valid_pages = {page.page_index + 1 for page in pages}
    batch_kind = _normalize_project_kind(str(raw.get("project_kind", "")))
    parsed_pages: list[dict[str, Any]] = []
    for item in list(raw.get("pages", []) or []):
        try:
            page_no = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if page_no not in valid_pages:
            continue
        roles = []
        for role in list(item.get("roles", []) or []):
            normalized = _normalize_role(str(role))
            if normalized and normalized not in roles:
                roles.append(normalized)
        parsed_pages.append({"page": page_no, "roles": roles})
    seen = {item["page"] for item in parsed_pages}
    for page_no in sorted(valid_pages):
        if page_no not in seen:
            parsed_pages.append({"page": page_no, "roles": []})
    parsed_pages.sort(key=lambda item: item["page"])
    return {"project_kind": batch_kind, "pages": parsed_pages}


def _page_roles_from_text(text: str) -> list[str]:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not s:
        return []
    roles: list[str] = []
    if re.search(r"\backnowledg(e)?ments?\b|致谢", s):
        roles.append("acknowledgments")
    if re.search(r"\bfunding\b|\bfunded by\b|\bsupported by\b|\bgrant\b|\bfinancial support\b|基金|资助|项目支持", s):
        roles.append("funding")
    if re.search(r"\btitle\b", s) or (len(s) < 1200 and re.search(r"\babstract\b", s) and re.search(r"\breferences\b", s) is None):
        roles.append("title")
    if re.search(r"\bauthors?\b|\bcorresponding author\b|作者", s):
        roles.append("authors")
    return list(dict.fromkeys(roles))


def _looks_like_paper_text(text: str) -> bool:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not s:
        return False
    academic_signals = [
        r"\babstract\b",
        r"\bintroduction\b",
        r"\breferences\b",
        r"\bkeywords\b",
        r"\bmethodology\b",
        r"\bexperiment(s)?\b",
        r"\bconclusion\b",
        r"\bdoi\b",
        r"\backnowledg(e)?ments?\b",
    ]
    return any(re.search(pattern, s) for pattern in academic_signals)


def _route_pdf_mock(*, input_pdf: Path) -> dict[str, Any]:
    doc = fitz.open(str(input_pdf))
    try:
        page_roles: list[dict[str, Any]] = []
        for idx, page in enumerate(doc, start=1):
            text = page.get_text("text")
            roles = _page_roles_from_text(text)
            page_roles.append({"page": idx, "roles": roles})
        return _merge_router_results(results=[{"project_kind": "paper_project", "pages": page_roles}], total_pages=doc.page_count)
    finally:
        doc.close()


def _call_router_batch(
    *,
    client: OpenAI,
    model: str,
    temperature: float,
    prompt_template: str,
    pages: list[PageImage],
) -> dict[str, Any]:
    prompt = _build_router_prompt(prompt_template, pages)
    resp = client.chat.completions.create(
        model=model,
        messages=_build_router_messages(prompt, pages),
        response_format={"type": "json_object"},
        temperature=temperature,
    )
    content = (resp.choices[0].message.content or "").strip()
    parsed = json.loads(content)
    return _parse_router_batch_response(parsed, pages=pages)


def _call_router_batches(
    *,
    pages: list[PageImage],
    cfg: dict[str, Any],
    app_cfg: dict[str, Any],
) -> dict[str, Any]:
    llm_cfg = dict(app_cfg.get("llm", {}) or {})
    llm_cfg.update(dict(cfg.get("llm", {}) or {}))
    api_key_env = str(llm_cfg["api_key_env"])
    api_key = os.getenv(api_key_env)
    if not api_key:
        raise RuntimeError(f"Missing API key env: {api_key_env}")
    client = OpenAI(
        api_key=api_key,
        base_url=str(llm_cfg["base_url"]),
        timeout=int(llm_cfg.get("timeout_seconds", 120)),
    )
    model = str(llm_cfg["model"])
    temperature = float(llm_cfg.get("temperature", 0))
    prompt_template = str(cfg["prompt"])
    batch_size = max(1, int(cfg.get("batch_size", 5)))
    max_workers = max(1, int(cfg.get("concurrency", 5)))
    batches = [pages[idx : idx + batch_size] for idx in range(0, len(pages), batch_size)]
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(
                _call_router_batch,
                client=client,
                model=model,
                temperature=temperature,
                prompt_template=prompt_template,
                pages=batch,
            ): index
            for index, batch in enumerate(batches)
        }
        ordered: dict[int, dict[str, Any]] = {}
        for future in as_completed(future_map):
            ordered[future_map[future]] = future.result()
        for index in range(len(batches)):
            results.append(ordered[index])
    return _merge_router_results(results=results, total_pages=len(pages))


def _merge_router_results(*, results: list[dict[str, Any]], total_pages: int) -> dict[str, Any]:
    role_map: dict[int, list[str]] = {page_no: [] for page_no in range(1, total_pages + 1)}
    for result in results:
        for item in list(result.get("pages", []) or []):
            page_no = int(item["page"])
            current = role_map.setdefault(page_no, [])
            for role in list(item.get("roles", []) or []):
                normalized = _normalize_role(str(role))
                if normalized and normalized not in current:
                    current.append(normalized)
    kept_pages = sorted(page_no for page_no, roles in role_map.items() if roles)
    if not kept_pages:
        kept_pages = list(range(1, total_pages + 1))
    page_roles = [{"page": page_no, "roles": role_map.get(page_no, [])} for page_no in range(1, total_pages + 1)]
    return {
        "document_type": "project_router",
        "project_kind": "paper_project",
        "keep_all_pages": False,
        "kept_pages": kept_pages,
        "page_roles": page_roles,
    }


def _save_selected_pages(*, input_pdf: Path, output_pdf: Path, kept_pages: list[int]) -> None:
    src = fitz.open(str(input_pdf))
    try:
        out = fitz.open()
        try:
            for page_no in kept_pages:
                zero_based = page_no - 1
                if 0 <= zero_based < src.page_count:
                    out.insert_pdf(src, from_page=zero_based, to_page=zero_based)
            output_pdf.parent.mkdir(parents=True, exist_ok=True)
            out.save(str(output_pdf))
        finally:
            out.close()
    finally:
        src.close()


def route_project_pdf(
    *,
    input_pdf: str | Path,
    output_pdf: str | Path,
    output_json: str | Path,
    app_config_path: str | Path = "configs/app.yaml",
    router_config_path: str | Path = "configs/pipeline.project.yaml",
    use_mock: bool = False,
) -> dict[str, Any]:
    input_pdf = Path(input_pdf)
    output_pdf = Path(output_pdf)
    output_json = Path(output_json)
    if not input_pdf.exists():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf}")

    app_cfg = load_yaml(app_config_path)
    router_cfg = _load_router_cfg(router_config_path)
    dpi = int(router_cfg.get("render", {}).get("dpi", 120))
    pages = render_pages_to_base64(input_pdf=input_pdf, dpi=dpi, max_pages=-1)
    if not pages:
        raise ValueError(f"PDF has no pages: {input_pdf}")

    result = _route_pdf_mock(input_pdf=input_pdf) if use_mock else _call_router_batches(pages=pages, cfg=router_cfg, app_cfg=app_cfg)
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _save_selected_pages(input_pdf=input_pdf, output_pdf=output_pdf, kept_pages=list(result["kept_pages"]))
    return result


def route_project_folder(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path = "configs/app.yaml",
    router_config_path: str | Path = "configs/pipeline.project.yaml",
    use_mock: bool = False,
) -> dict[str, Any]:
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    if not input_dir.exists():
        raise FileNotFoundError(f"Input folder not found: {input_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir = output_dir / f"{input_dir.name}（已分流）"
    filtered_dir.mkdir(parents=True, exist_ok=True)
    router_json_dir = filtered_dir / "_router_json"
    router_json_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(input_dir.glob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found in folder: {input_dir}")

    done = 0
    failed = 0
    for idx, pdf in enumerate(pdf_files, start=1):
        try:
            result = route_project_pdf(
                input_pdf=pdf,
                output_pdf=filtered_dir / f"{pdf.stem}（已分流）.pdf",
                output_json=router_json_dir / f"{pdf.stem}.router.json",
                app_config_path=app_config_path,
                router_config_path=router_config_path,
                use_mock=use_mock,
            )
            done += 1
            print(
                f"[route {idx}/{len(pdf_files)}] OK   {pdf.name} -> kind={result['project_kind']} kept={len(result['kept_pages'])}"
            )
        except Exception as exc:
            failed += 1
            print(f"[route {idx}/{len(pdf_files)}] FAIL {pdf.name} -> {exc}")
    return {"mode": "project_router", "total": len(pdf_files), "done": done, "failed": failed, "output_dir": str(output_dir)}


def run_project_router_cli(
    *,
    input_pdf: str | None,
    input_dir: str | None,
    output_dir: str | None,
    output_pdf: str | None,
    output_json: str | None,
    app_config_path: str | Path,
    router_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    output_root = _router_output_root(output_dir)
    if input_pdf:
        input_path = Path(input_pdf)
        out_dir = output_root
        out_dir.mkdir(parents=True, exist_ok=True)
        result = route_project_pdf(
            input_pdf=input_path,
            output_pdf=Path(output_pdf) if output_pdf else out_dir / f"{input_path.stem}（已分流）.pdf",
            output_json=Path(output_json) if output_json else out_dir / f"{input_path.stem}.router.json",
            app_config_path=app_config_path,
            router_config_path=router_config_path,
            use_mock=use_mock,
        )
        print(f"done. kind={result['project_kind']} kept_pages={result['kept_pages']}")
        print(f"json: {Path(output_json) if output_json else out_dir / f'{input_path.stem}.router.json'}")
        return result

    input_folder = Path(str(input_dir))
    auto_output_dir = output_root if output_dir else _resolve_auto_output_dir(input_dir=input_folder, base_output_dir=output_root)
    summary = route_project_folder(
        input_dir=input_folder,
        output_dir=auto_output_dir,
        app_config_path=app_config_path,
        router_config_path=router_config_path,
        use_mock=use_mock,
    )
    print(f"done. mode={summary['mode']} total={summary['total']} done={summary['done']}")
    print(f"output_dir: {summary['output_dir']}")
    return summary
