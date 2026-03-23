from __future__ import annotations

import csv
import json
import math
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import fitz
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml.ns import qn
from docx.shared import Pt

from .rendering.common import rect_overlap_positive, segment_hits_rect_interior, segment_touches_rect_boundary
from .yaml_io import load_yaml

ANNOTATED_SUFFIX_DEFAULT = "\uFF08\u5DF2\u6807\u6CE8\uFF09"
SORTED_SUFFIX_DEFAULT = "\uFF08\u5DF2\u6392\u5E8F\uFF09"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _resolve_annotated_dir(*, output_dir: Path, input_dir: Path, app_cfg: dict[str, Any]) -> Path:
    suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    d = output_dir / f"{input_dir.name}{suffix}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_sorted_dir(*, output_dir: Path, input_dir: Path, app_cfg: dict[str, Any]) -> Path:
    suffix = str(app_cfg.get("output", {}).get("sorted_dir_suffix", SORTED_SUFFIX_DEFAULT))
    d = output_dir / f"{input_dir.name}{suffix}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_patent_archive_dir(*, output_dir: Path, input_dir: Path, app_cfg: dict[str, Any]) -> Path:
    suffix = str(app_cfg.get("output", {}).get("archive_dir_suffix", "\uFF08\u5DF2\u5F52\u6863\uFF09"))
    d = output_dir / f"{input_dir.name}{suffix}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _find_item_by_label(items: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    for it in items:
        if str(it.get("label", "")).strip().lower() == label.strip().lower():
            return it
    return None


def _norm_text(s: str) -> str:
    s = (s or "").strip().lower()
    return re.sub(r"\s+", " ", s)


def _sim(a: str, b: str) -> float:
    na = _norm_text(a)
    nb = _norm_text(b)
    if not na or not nb:
        return 0.0
    return float(SequenceMatcher(None, na, nb).ratio())


def _normalize_journal_name(text: str) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _load_ncs_rules(path: Path) -> dict[str, Any]:
    cfg = load_yaml(path)
    return {
        "main_exact": {_normalize_journal_name(x) for x in cfg.get("main_exact", [])},
        "sub_exact": {_normalize_journal_name(x) for x in cfg.get("sub_exact", [])},
        "sub_prefix": [_normalize_journal_name(x) for x in cfg.get("sub_prefix", [])],
        "manual_overrides": {str(_normalize_journal_name(k)): str(v).strip().lower() for k, v in dict(cfg.get("manual_overrides", {})).items()},
    }


def _classify_ncs(journal_name: str, rules: dict[str, Any]) -> tuple[int, int, str]:
    name = _normalize_journal_name(journal_name)
    if not name:
        return 0, 0, "empty"
    override = rules["manual_overrides"].get(name)
    if override == "main":
        return 1, 0, "manual_override"
    if override == "sub":
        return 0, 1, "manual_override"
    if override == "none":
        return 0, 0, "manual_override"
    if name in rules["main_exact"]:
        return 1, 0, "main_exact"
    if name in rules["sub_exact"]:
        return 0, 1, "sub_exact"
    for prefix in rules["sub_prefix"]:
        if prefix and (name == prefix or name.startswith(f"{prefix} ")):
            return 0, 1, "sub_prefix"
    return 0, 0, "no_match"


def _normalize_venue_name(text: str) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _load_ccf_rules(path: Path) -> dict[str, Any]:
    cfg = load_yaml(path)
    tiers = dict(cfg.get("tiers", {}) or {})

    def _entries_for(tier: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for it in list(tiers.get(tier, []) or []):
            if not isinstance(it, dict):
                continue
            short = _normalize_venue_name(str(it.get("short", "")))
            full = _normalize_venue_name(str(it.get("full", "")))
            if not short and not full:
                continue
            out.append({"short": short, "full": full})
        return out

    return {"A": _entries_for("A"), "B": _entries_for("B"), "C": _entries_for("C")}


def _classify_ccf_tier(venue_name: str, rules: dict[str, Any]) -> tuple[str, str]:
    name = _normalize_venue_name(venue_name)
    if not name:
        return "", "empty"
    for tier in ("A", "B", "C"):
        for it in rules.get(tier, []):
            short = str(it.get("short", "")).strip()
            full = str(it.get("full", "")).strip()
            if short and name == short:
                return tier, f"{tier}_short_exact"
            if full and name == full:
                return tier, f"{tier}_full_exact"
    for tier in ("A", "B", "C"):
        for it in rules.get(tier, []):
            short = str(it.get("short", "")).strip()
            full = str(it.get("full", "")).strip()
            if short and (f" {short} " in f" {name} "):
                return tier, f"{tier}_short_contains"
            if full and (f" {full} " in f" {name} "):
                return tier, f"{tier}_full_contains"
    best_tier = ""
    best_score = -1.0
    for tier in ("A", "B", "C"):
        for it in rules.get(tier, []):
            short = str(it.get("short", "")).strip()
            full = str(it.get("full", "")).strip()
            score = max(_sim(name, short) if short else 0.0, _sim(name, full) if full else 0.0)
            if score > best_score:
                best_score = score
                best_tier = tier
    if best_tier and best_score >= 0.88:
        return best_tier, f"{best_tier}_fuzzy_{best_score:.2f}"
    return "", "no_match"


def _extract_year_from_text(text: str) -> int:
    years = [int(x) for x in re.findall(r"(19\d{2}|20\d{2}|21\d{2})", (text or "").strip())]
    return max(years) if years else 0


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        m = re.search(r"[-+]?\d+(\.\d+)?", str(v).strip())
        return float(m.group(0)) if m else default
    except Exception:
        return default


def _parse_author_rank(text: str) -> tuple[int, int]:
    m = re.search(r"(\d+)\s*/\s*(\d+)", (text or "").strip())
    if not m:
        return 999, 999
    rank = int(m.group(1))
    total = int(m.group(2))
    return rank, total if total > 0 else 999


def _author_score(rank: int, total: int) -> float:
    _ = total
    if rank <= 1:
        return 100.0
    if rank == 2:
        return 55.0
    if rank == 3:
        return 35.0
    if rank == 4:
        return 22.0
    if 5 <= rank < 999:
        return max(10.0, 22.0 - 3.0 * (rank - 4))
    return 0.0


def _minmax(values: list[float], cur: float) -> float:
    if not values:
        return 0.0
    lo = min(values)
    hi = max(values)
    if hi - lo <= 1e-12:
        return 100.0 if cur > 0 else 0.0
    return max(0.0, min(100.0, (cur - lo) / (hi - lo) * 100.0))


def _save_first_page_pdf(*, src_pdf: Path, dst_pdf: Path) -> None:
    src = fitz.open(str(src_pdf))
    try:
        if src.page_count <= 0:
            raise ValueError(f"PDF has no pages: {src_pdf}")
        out = fitz.open()
        try:
            out.insert_pdf(src, from_page=0, to_page=0)
            dst_pdf.parent.mkdir(parents=True, exist_ok=True)
            out.save(str(dst_pdf))
        finally:
            out.close()
    finally:
        src.close()


def _pick_catalog_fontfile() -> str | None:
    for p in (r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(p).exists():
            return p
    return None


def _is_cjk_char(ch: str) -> bool:
    return ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf") or ch in "（）【】《》、，。；：？！“”‘’"


def _append_mixed_runs(paragraph, text: str, size_pt: float) -> None:
    if not text:
        return
    buf = ""
    cur_cjk = _is_cjk_char(text[0])
    for ch in text:
        is_cjk = _is_cjk_char(ch)
        if is_cjk != cur_cjk and buf:
            run = paragraph.add_run(buf)
            _apply_run_font(run, size_pt=size_pt, east_asia_font="SimSun" if cur_cjk else None, latin_font="Times New Roman" if not cur_cjk else "SimSun")
            buf = ch
            cur_cjk = is_cjk
        else:
            buf += ch
            cur_cjk = is_cjk
    if buf:
        run = paragraph.add_run(buf)
        _apply_run_font(run, size_pt=size_pt, east_asia_font="SimSun" if cur_cjk else None, latin_font="Times New Roman" if not cur_cjk else "SimSun")


def _apply_run_font(run, *, size_pt: float, east_asia_font: str | None = None, latin_font: str | None = None) -> None:
    run.font.size = Pt(size_pt)
    if latin_font:
        run.font.name = latin_font
    if east_asia_font:
        run.font.name = east_asia_font
        # noinspection PyProtectedMember
        run._element.rPr.rFonts.set(qn("w:eastAsia"), east_asia_font)


def _to_cn_num(n: int) -> str:
    digits = "零一二三四五六七八九"
    if n <= 0:
        return "零"
    if n < 10:
        return digits[n]
    if n < 20:
        return "十" + (digits[n % 10] if n % 10 else "")
    if n < 100:
        return digits[n // 10] + "十" + (digits[n % 10] if n % 10 else "")
    if n < 1000:
        h, rem = divmod(n, 100)
        if rem == 0:
            return digits[h] + "百"
        if rem < 10:
            return digits[h] + "百零" + digits[rem]
        return digits[h] + "百" + _to_cn_num(rem)
    q, rem = divmod(n, 1000)
    if rem == 0:
        return digits[q] + "千"
    if rem < 100:
        return digits[q] + "千零" + _to_cn_num(rem)
    return digits[q] + "千" + _to_cn_num(rem)


def _catalog_line(row: dict[str, Any]) -> str:
    en = str(row.get("paper_title_en", "")).strip()
    zh = str(row.get("paper_title_zh", "")).strip()
    if en and zh:
        return f"{en}（{zh}）"
    return en or zh or str(row.get("stem", ""))


def _make_catalog_docx_with_subtitle(*, rows: list[dict[str, Any]], dst_docx: Path, subtitle_text: str) -> None:
    doc = Document()
    section = doc.sections[0]
    section.left_margin = Pt(56)
    section.right_margin = Pt(56)
    section.top_margin = Pt(56)
    section.bottom_margin = Pt(56)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run("目录")
    _apply_run_font(tr, size_pt=26, east_asia_font="SimSun")

    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.LEFT
    sr = subtitle.add_run(subtitle_text)
    _apply_run_font(sr, size_pt=14, east_asia_font="SimSun")
    subtitle.paragraph_format.space_after = Pt(6)

    for i, row in enumerate(rows, start=1):
        p = doc.add_paragraph()
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.tab_stops.add_tab_stop(section.page_width - section.left_margin - section.right_margin, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)

        prefix = f"{_to_cn_num(i)}、"
        pr = p.add_run(prefix)
        _apply_run_font(pr, size_pt=14, east_asia_font="SimSun")
        _append_mixed_runs(p, _catalog_line(row), 14)
        page_no = str(row.get("start_page", "")).strip()
        if page_no:
            tr = p.add_run(f"\t{page_no}")
            _apply_run_font(tr, size_pt=14, east_asia_font="SimSun", latin_font="Times New Roman")

    dst_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_docx))


def _catalog_pdf_wrap_line(*, text: str, font: fitz.Font, font_size: float, max_width: float) -> list[str]:
    text = text.strip()
    if not text:
        return [""]
    if font.text_length(text, font_size) <= max_width:
        return [text]
    chunks: list[str] = []
    current = ""
    for ch in text:
        probe = current + ch
        if not current or font.text_length(probe, font_size) <= max_width:
            current = probe
        else:
            chunks.append(current)
            current = ch
    if current:
        chunks.append(current)
    return chunks


def _make_catalog_pdf_with_subtitle(*, rows: list[dict[str, Any]], dst_pdf: Path, subtitle_text: str) -> int:
    doc = fitz.open()
    page_width = 595.0
    page_height = 842.0
    margin_left = 56.0
    margin_right = 56.0
    margin_top = 56.0
    margin_bottom = 56.0
    title_size = 26.0
    subtitle_size = 14.0
    body_size = 14.0
    line_height = body_size * 1.5
    dot_gap = 8.0
    page_number_width = 36.0
    fontfile = _pick_catalog_fontfile()
    body_font = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font(fontname="helv")

    def insert(page: fitz.Page, point: tuple[float, float], text: str, size: float) -> None:
        kwargs: dict[str, Any] = {"fontsize": size}
        if fontfile:
            kwargs.update({"fontname": "f0", "fontfile": fontfile})
        page.insert_text(point, text, **kwargs)

    def new_page() -> tuple[fitz.Page, float]:
        page = doc.new_page(width=page_width, height=page_height)
        title_width = body_font.text_length("目录", title_size)
        insert(page, ((page_width - title_width) / 2.0, margin_top + title_size), "目录", title_size)
        insert(page, (margin_left, margin_top + title_size + 30.0), subtitle_text, subtitle_size)
        return page, margin_top + title_size + 54.0

    page, y = new_page()
    available_width = page_width - margin_left - margin_right
    text_max_width = available_width - page_number_width - dot_gap

    for i, row in enumerate(rows, start=1):
        prefix = f"{_to_cn_num(i)}、"
        page_no = str(row.get("start_page", "")).strip()
        text = prefix + _catalog_line(row)
        wrapped = _catalog_pdf_wrap_line(text=text, font=body_font, font_size=body_size, max_width=text_max_width)
        needed_height = max(line_height, len(wrapped) * line_height)
        if y + needed_height > page_height - margin_bottom:
            page, y = new_page()
        for line_idx, line in enumerate(wrapped):
            insert(page, (margin_left, y + body_size), line, body_size)
            if line_idx == 0 and page_no:
                number_width = body_font.text_length(page_no, body_size)
                insert(page, (page_width - margin_right - number_width, y + body_size), page_no, body_size)
                line_width = body_font.text_length(line, body_size)
                dots_start = margin_left + line_width + 6.0
                dots_end = page_width - margin_right - number_width - 6.0
                cur_x = dots_start
                while cur_x + 4.0 < dots_end:
                    insert(page, (cur_x, y + body_size), ".", body_size)
                    cur_x += 6.0
            y += line_height
    dst_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_pdf))
    page_count_value = doc.page_count
    doc.close()
    return page_count_value


def _pdf_page_count(pdf_path: Path) -> int:
    doc = fitz.open(str(pdf_path))
    try:
        return doc.page_count
    finally:
        doc.close()


def _assign_catalog_start_pages(*, rows: list[dict[str, Any]], pdf_paths: list[Path], catalog_pages: int) -> None:
    current = int(catalog_pages) + 1
    for row, pdf_path in zip(rows, pdf_paths):
        row["start_page"] = current
        current += _pdf_page_count(pdf_path)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _resolve_path_from_record(base_dir: Path, value: Any) -> Path:
    raw = str(value or "").strip().strip('"').strip("'")
    p = Path(raw)
    if p.is_absolute():
        return p
    candidates = [base_dir / p, PROJECT_ROOT / p, Path.cwd() / p]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return base_dir / p


def _make_grouped_catalog_docx(*, groups: list[dict[str, Any]], dst_docx: Path, title_text: str) -> None:
    doc = Document()
    section = doc.sections[0]
    section.left_margin = Pt(56)
    section.right_margin = Pt(56)
    section.top_margin = Pt(56)
    section.bottom_margin = Pt(56)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run(title_text)
    _apply_run_font(tr, size_pt=26, east_asia_font="SimSun")

    for group_idx, group in enumerate(groups, start=1):
        heading = doc.add_paragraph()
        heading.paragraph_format.space_after = Pt(6)
        hr = heading.add_run(f"{_to_cn_num(group_idx)}、{group['label']}")
        _apply_run_font(hr, size_pt=16, east_asia_font="SimSun")
        for item_idx, row in enumerate(list(group.get("items", [])), start=1):
            p = doc.add_paragraph()
            p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.tab_stops.add_tab_stop(section.page_width - section.left_margin - section.right_margin, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
            prefix = f"{item_idx}. "
            pr = p.add_run(prefix)
            _apply_run_font(pr, size_pt=14, east_asia_font="SimSun", latin_font="Times New Roman")
            _append_mixed_runs(p, _catalog_line(row), 14)
            page_no = str(row.get("start_page", "")).strip()
            if page_no:
                trp = p.add_run(f"\t{page_no}")
                _apply_run_font(trp, size_pt=14, east_asia_font="SimSun", latin_font="Times New Roman")
    dst_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_docx))


def _make_grouped_catalog_pdf(*, groups: list[dict[str, Any]], dst_pdf: Path, title_text: str) -> int:
    doc = fitz.open()
    page_width = 595.0
    page_height = 842.0
    margin_left = 56.0
    margin_right = 56.0
    margin_top = 56.0
    margin_bottom = 56.0
    title_size = 26.0
    heading_size = 16.0
    body_size = 14.0
    heading_gap = 12.0
    line_height = body_size * 1.5
    page_number_width = 36.0
    fontfile = _pick_catalog_fontfile()
    body_font = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font(fontname="helv")

    def insert(page: fitz.Page, point: tuple[float, float], text: str, size: float) -> None:
        kwargs: dict[str, Any] = {"fontsize": size}
        if fontfile:
            kwargs.update({"fontname": "f0", "fontfile": fontfile})
        page.insert_text(point, text, **kwargs)

    def new_page() -> tuple[fitz.Page, float]:
        page = doc.new_page(width=page_width, height=page_height)
        title_width = body_font.text_length(title_text, title_size)
        insert(page, ((page_width - title_width) / 2.0, margin_top + title_size), title_text, title_size)
        return page, margin_top + title_size + 30.0

    def wrap(text: str, max_width: float) -> list[str]:
        return _catalog_pdf_wrap_line(text=text, font=body_font, font_size=body_size, max_width=max_width)

    page, y = new_page()
    available_width = page_width - margin_left - margin_right
    text_max_width = available_width - page_number_width - 8.0
    for group_idx, group in enumerate(groups, start=1):
        heading = f"{_to_cn_num(group_idx)}、{group['label']}"
        if y + heading_size + heading_gap > page_height - margin_bottom:
            page, y = new_page()
        insert(page, (margin_left, y + heading_size), heading, heading_size)
        y += heading_size + heading_gap
        for item_idx, row in enumerate(list(group.get("items", [])), start=1):
            text = f"{item_idx}. {_catalog_line(row)}"
            wrapped = wrap(text, text_max_width)
            needed_height = len(wrapped) * line_height
            if y + needed_height > page_height - margin_bottom:
                page, y = new_page()
            for line_idx, line in enumerate(wrapped):
                insert(page, (margin_left, y + body_size), line, body_size)
                if line_idx == 0 and str(row.get("start_page", "")).strip():
                    page_no = str(row.get("start_page"))
                    number_width = body_font.text_length(page_no, body_size)
                    insert(page, (page_width - margin_right - number_width, y + body_size), page_no, body_size)
                    line_width = body_font.text_length(line, body_size)
                    cur_x = margin_left + line_width + 6.0
                    dots_end = page_width - margin_right - number_width - 6.0
                    while cur_x + 4.0 < dots_end:
                        insert(page, (cur_x, y + body_size), ".", body_size)
                        cur_x += 6.0
                y += line_height
        y += 4.0
    dst_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_pdf))
    count = doc.page_count
    doc.close()
    return count


def _journal_manifest_from_dir(results_dir: Path) -> dict[str, Any]:
    ranking_path = results_dir / "ranking.json"
    if not ranking_path.exists():
        raise FileNotFoundError(f"Journal ranking.json not found: {ranking_path}")
    data = json.loads(ranking_path.read_text(encoding="utf-8"))
    items = []
    for row in list(data.get("items", [])):
        pdf_path = _resolve_path_from_record(results_dir, row.get("sorted_pdf_path", ""))
        if not pdf_path.exists():
            continue
        items.append(
            {
                "task": "journal",
                "title": _catalog_line(row),
                "pdf_path": str(pdf_path),
                "paper_title_en": row.get("paper_title_en", ""),
                "paper_title_zh": row.get("paper_title_zh", ""),
                "rank": row.get("rank", len(items) + 1),
            }
        )
    return {"task": "journal", "label": "期刊", "items": items}


def _conference_manifest_from_dir(results_dir: Path) -> dict[str, Any]:
    ranking_path = results_dir / "ranking.json"
    if not ranking_path.exists():
        raise FileNotFoundError(f"Conference ranking.json not found: {ranking_path}")
    data = json.loads(ranking_path.read_text(encoding="utf-8"))
    items = []
    for row in list(data.get("items", [])):
        pdf_path = _resolve_path_from_record(results_dir, row.get("sorted_pdf_path", ""))
        if not pdf_path.exists():
            continue
        items.append(
            {
                "task": "conference",
                "title": _catalog_line(row),
                "pdf_path": str(pdf_path),
                "paper_title_en": row.get("paper_title_en", ""),
                "paper_title_zh": row.get("paper_title_zh", ""),
                "rank": row.get("rank", len(items) + 1),
            }
        )
    return {"task": "conference", "label": "会议", "items": items}


def _patent_manifest_from_dir(results_dir: Path) -> dict[str, Any]:
    manifest_path = results_dir / "archive_manifest.json"
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    items = []
    for idx, pdf_path in enumerate(sorted(results_dir.glob("*归档*.pdf")), start=1):
        if pdf_path.name.endswith("目录.pdf") or pdf_path.name == "专利.pdf":
            continue
        title = pdf_path.stem
        items.append(
            {
                "task": "patent",
                "title": title,
                "pdf_path": str(pdf_path),
                "paper_title_en": title,
                "paper_title_zh": title,
                "rank": idx,
            }
        )
    return {"task": "patent", "label": "专利", "items": items}


def run_jcp_assemble(
    *,
    journal_dir: str | Path | None,
    conference_dir: str | Path | None,
    patent_dir: str | Path | None,
    output_dir: str | Path,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    groups: list[dict[str, Any]] = []
    group_specs: list[tuple[str, str | Path | None, Any]] = [
        ("journal", journal_dir, _journal_manifest_from_dir),
        ("conference", conference_dir, _conference_manifest_from_dir),
        ("patent", patent_dir, _patent_manifest_from_dir),
    ]
    for label, dir_value, loader in group_specs:
        if dir_value is None:
            continue
        results_dir = Path(dir_value)
        if not results_dir.exists():
            raise FileNotFoundError(f"{label.capitalize()} results dir not found: {results_dir}")
        group = loader(results_dir)
        if list(group.get("items", [])):
            groups.append(group)
    if not groups:
        raise ValueError("No assemble items found in provided assemble result dirs.")

    all_rows: list[dict[str, Any]] = []
    all_paths: list[Path] = []
    for group in groups:
        for row in list(group.get("items", [])):
            pdf_path = Path(str(row["pdf_path"]))
            row["pdf_path"] = str(pdf_path)
            row["paper_title_en"] = row.get("paper_title_en", "") or row.get("title", "")
            row["paper_title_zh"] = row.get("paper_title_zh", "") or row.get("title", "")
            all_rows.append(row)
            all_paths.append(pdf_path)

    catalog_docx = output_dir / "总目录.docx"
    catalog_pdf = output_dir / "总目录.pdf"
    merged_pdf = output_dir / "汇编.pdf"
    manifest_path = output_dir / "assemble_manifest.json"

    temp_catalog_pages = _make_grouped_catalog_pdf(groups=groups, dst_pdf=catalog_pdf, title_text="总目录")
    _assign_catalog_start_pages(rows=all_rows, pdf_paths=all_paths, catalog_pages=temp_catalog_pages)
    row_index = 0
    for group in groups:
        items = list(group.get("items", []))
        for idx in range(len(items)):
            items[idx] = all_rows[row_index]
            row_index += 1
        group["items"] = items

    _make_grouped_catalog_docx(groups=groups, dst_docx=catalog_docx, title_text="总目录")
    final_catalog_pages = _make_grouped_catalog_pdf(groups=groups, dst_pdf=catalog_pdf, title_text="总目录")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=all_paths, out_pdf=merged_pdf)

    manifest_payload = {
        "mode": "jcp_assemble",
        "catalog_pages": final_catalog_pages,
        "groups": groups,
        "merged_pdf": str(merged_pdf),
        "catalog_docx": str(catalog_docx),
        "catalog_pdf": str(catalog_pdf),
    }
    _write_json(manifest_path, manifest_payload)
    return {
        "mode": "jcp_assemble",
        "total": len(all_rows),
        "done": len(all_rows),
        "output_dir": str(output_dir),
        "catalog_docx": str(catalog_docx),
        "catalog_pdf": str(catalog_pdf),
        "merged_pdf": str(merged_pdf),
        "manifest_json": str(manifest_path),
    }


def _convert_docx_to_pdf_via_word(*, src_docx: Path, dst_pdf: Path) -> None:
    ps = (
        "$ErrorActionPreference='Stop';"
        "$word=New-Object -ComObject Word.Application;"
        "$word.Visible=$false;"
        "$doc=$word.Documents.Open('" + str(src_docx.resolve()).replace("'", "''") + "');"
        "$doc.SaveAs([ref]('" + str(dst_pdf.resolve()).replace("'", "''") + "'), [ref]17);"
        "$doc.Close();"
        "$word.Quit();"
    )
    dst_pdf.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if proc.returncode != 0 or not dst_pdf.exists():
        raise RuntimeError(
            "DOCX->PDF conversion failed. Ensure Microsoft Word is installed. "
            f"stderr={proc.stderr.strip()}"
        )


def _merge_catalog_and_ranked_pages(*, catalog_pdf: Path, ranked_pdfs: list[Path], out_pdf: Path) -> None:
    out = fitz.open()
    try:
        c = fitz.open(str(catalog_pdf))
        try:
            out.insert_pdf(c)
        finally:
            c.close()
        for pdf in ranked_pdfs:
            d = fitz.open(str(pdf))
            try:
                out.insert_pdf(d)
            finally:
                d.close()
        out.save(str(out_pdf))
    finally:
        out.close()


def _merge_pdfs(*, pdfs: list[Path], out_pdf: Path) -> None:
    out = fitz.open()
    try:
        for pdf in pdfs:
            d = fitz.open(str(pdf))
            try:
                out.insert_pdf(d)
            finally:
                d.close()
        out.save(str(out_pdf))
    finally:
        out.close()


def _resolve_stamp_text_style(task_name: str) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "font_size": 12.0,
        "font_size_min": 8.0,
        "padding": 4.0,
        "line_height": 1.0,
        "font_zh": r"C:\Windows\Fonts\simsun.ttc",
        "font_en": r"C:\Windows\Fonts\times.ttf",
    }
    cfg_path = Path("configs") / f"pipeline.{task_name}.yaml"
    if not cfg_path.exists():
        return defaults
    try:
        pipe_cfg = load_yaml(cfg_path)
    except Exception:
        return defaults
    style = dict(pipe_cfg.get("text_box_style", {}) or {})
    resolved = dict(defaults)
    resolved.update(style)
    return resolved


def _resolve_fontfile(path: Any) -> str | None:
    p = str(path or "").strip()
    return p if p and Path(p).exists() else None


def _safe_font(*, fontfile: str | None, fallback_name: str) -> fitz.Font:
    try:
        if fontfile:
            return fitz.Font(fontfile=fontfile)
    except Exception:
        pass
    return fitz.Font(fontname=fallback_name)


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _measure_stamp_line(line: str, *, zh_font: fitz.Font, en_font: fitz.Font, font_size: float) -> float:
    return float((zh_font if _has_cjk(line) else en_font).text_length(line, font_size))


def _wrap_stamp_line(line: str, *, zh_font: fitz.Font, en_font: fitz.Font, font_size: float, max_width: float) -> list[str]:
    text = line.strip()
    if not text:
        return [""]
    if _measure_stamp_line(text, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
        return [text]
    if _has_cjk(text):
        out: list[str] = []
        cur = ""
        for ch in text:
            test = cur + ch
            if not cur or _measure_stamp_line(test, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
                cur = test
            else:
                out.append(cur)
                cur = ch
        if cur:
            out.append(cur)
        return out
    out = []
    cur = ""
    for word in text.split(" "):
        test = f"{cur} {word}".strip() if cur else word
        if not cur or _measure_stamp_line(test, zh_font=zh_font, en_font=en_font, font_size=font_size) <= max_width:
            cur = test
        else:
            out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return out


def _prepare_stamp_layout(*, text: str, text_style: dict[str, Any], page_rect: fitz.Rect, width_ratio: float) -> tuple[list[str], float, float, float]:
    font_size = float(text_style.get("font_size", 12))
    padding = float(text_style.get("padding", 2))
    line_height = float(text_style.get("line_height", 1.0))
    font_zh = _safe_font(fontfile=_resolve_fontfile(text_style.get("font_zh")), fallback_name="helv")
    font_en = _safe_font(fontfile=_resolve_fontfile(text_style.get("font_en")), fallback_name="helv")
    max_width = max(60.0, page_rect.width * width_ratio)
    lines = _wrap_stamp_line(text, zh_font=font_zh, en_font=font_en, font_size=font_size, max_width=max_width)
    if len(lines) > 2:
        head = " ".join(part.strip() for part in lines[:-1] if part.strip())
        tail = lines[-1]
        lines = _wrap_stamp_line(f"{head} {tail}".strip(), zh_font=font_zh, en_font=font_en, font_size=font_size, max_width=max_width)
        if len(lines) > 2:
            lines = [lines[0], "".join(lines[1:])]
    widths = [_measure_stamp_line(line, zh_font=font_zh, en_font=font_en, font_size=font_size) for line in lines]
    box_w = min(max_width + 2 * padding, max(widths, default=0.0) + 2 * padding)
    box_h = max(font_size + 2 * padding + font_size * 0.45, len(lines) * font_size * line_height + 2 * padding + font_size * 0.45)
    return lines, box_w, box_h, font_size


def _drawings_as_obstacles(page: fitz.Page) -> tuple[list[fitz.Rect], list[tuple[fitz.Point, fitz.Point]]]:
    rects: list[fitz.Rect] = []
    segments: list[tuple[fitz.Point, fitz.Point]] = []
    for drawing in page.get_drawings():
        for item in drawing.get("items", []):
            code = item[0]
            if code == "re":
                rect = item[1]
                if isinstance(rect, fitz.Rect) and rect.width > 0 and rect.height > 0:
                    rects.append(rect)
            elif code == "l":
                p0 = item[1]
                p1 = item[2]
                if isinstance(p0, fitz.Point) and isinstance(p1, fitz.Point):
                    segments.append((p0, p1))
    return rects, segments


def _stamp_hits_segments(rect: fitz.Rect, segments: list[tuple[fitz.Point, fitz.Point]], eps: float = 1e-6) -> bool:
    return any(segment_hits_rect_interior(p0, p1, rect) or segment_touches_rect_boundary(p0, p1, rect, eps) for p0, p1 in segments)


def _candidate_stamp_rects(*, page_rect: fitz.Rect, box_w: float, box_h: float, margin: float, step: float) -> list[fitz.Rect]:
    left = page_rect.x0 + margin
    top = page_rect.y0 + margin
    right = page_rect.x1 - margin - box_w
    bottom = page_rect.y1 - margin - box_h
    candidates: list[fitz.Rect] = []
    corners = [
        fitz.Rect(left, top, left + box_w, top + box_h),
        fitz.Rect(right, top, right + box_w, top + box_h),
        fitz.Rect(left, bottom, left + box_w, bottom + box_h),
        fitz.Rect(right, bottom, right + box_w, bottom + box_h),
    ]
    candidates.extend(corners)
    if step <= 0:
        step = 8.0
    x = left
    while x <= right + 1e-6:
        candidates.append(fitz.Rect(x, top, x + box_w, top + box_h))
        x += step
    x = left
    while x <= right + 1e-6:
        candidates.append(fitz.Rect(x, bottom, x + box_w, bottom + box_h))
        x += step
    y = top
    while y <= bottom + 1e-6:
        candidates.append(fitz.Rect(left, y, left + box_w, y + box_h))
        y += step
    y = top
    while y <= bottom + 1e-6:
        candidates.append(fitz.Rect(right, y, right + box_w, y + box_h))
        y += step
    deduped: list[fitz.Rect] = []
    seen: set[tuple[float, float, float, float]] = set()
    for rect in candidates:
        key = (round(rect.x0, 3), round(rect.y0, 3), round(rect.x1, 3), round(rect.y1, 3))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(rect)
    return deduped


def _find_stamp_rect(*, page: fitz.Page, box_w: float, box_h: float, margin: float, step: float) -> fitz.Rect | None:
    page_rect = page.rect
    obstacle_rects, obstacle_segments = _drawings_as_obstacles(page)
    for rect in _candidate_stamp_rects(page_rect=page_rect, box_w=box_w, box_h=box_h, margin=margin, step=step):
        if rect.x0 < page_rect.x0 or rect.y0 < page_rect.y0 or rect.x1 > page_rect.x1 or rect.y1 > page_rect.y1:
            continue
        if any(rect_overlap_positive(rect, obstacle) for obstacle in obstacle_rects):
            continue
        if _stamp_hits_segments(rect, obstacle_segments):
            continue
        return rect
    return None


def _draw_stamp_text(
    *,
    page: fitz.Page,
    rect: fitz.Rect,
    lines: list[str],
    text_style: dict[str, Any],
    font_size: float,
    color: tuple[float, float, float],
) -> None:
    padding = float(text_style.get("padding", 2))
    line_height = float(text_style.get("line_height", 1.0))
    font_zh = _resolve_fontfile(text_style.get("font_zh"))
    font_en = _resolve_fontfile(text_style.get("font_en"))
    page.draw_rect(rect, color=color, fill=(1, 1, 1), width=0.6)
    x = rect.x0 + padding
    y = rect.y0 + padding + font_size * 0.95
    for line in lines:
        fontfile = font_zh if _has_cjk(line) else font_en
        if fontfile:
            page.insert_text((x, y), line, fontsize=font_size, color=color, fontname="f0", fontfile=fontfile)
        else:
            page.insert_text((x, y), line, fontsize=font_size, color=color)
        y += font_size * line_height


def _task_label_zh(task_name: str) -> str:
    mapping = {
        "journal": "期刊",
        "conference": "会议",
        "project": "项目",
        "work_cert": "工作证明",
        "award": "奖项",
        "patent": "专利",
    }
    return mapping.get(task_name, task_name)


def _stamp_pdf_pages(*, pdf_path: Path, stamp_text: str, task_name: str, box_color: tuple[float, float, float]) -> None:
    text_style = _resolve_stamp_text_style(task_name)
    margin = 12.0
    step = 8.0
    attempts = [
        {"width_ratio": 0.22, "font_size": float(text_style.get("font_size", 12))},
        {"width_ratio": 0.18, "font_size": float(text_style.get("font_size", 12))},
        {"width_ratio": 0.18, "font_size": max(float(text_style.get("font_size_min", 8)), float(text_style.get("font_size", 12)) - 1.5)},
        {"width_ratio": 0.16, "font_size": float(text_style.get("font_size_min", 8))},
    ]
    doc = fitz.open(str(pdf_path))
    try:
        for page in doc:
            placed = False
            for attempt in attempts:
                style = dict(text_style)
                style["font_size"] = attempt["font_size"]
                lines, box_w, box_h, font_size = _prepare_stamp_layout(
                    text=stamp_text,
                    text_style=style,
                    page_rect=page.rect,
                    width_ratio=float(attempt["width_ratio"]),
                )
                rect = _find_stamp_rect(page=page, box_w=box_w, box_h=box_h, margin=margin, step=step)
                if rect is None:
                    continue
                _draw_stamp_text(page=page, rect=rect, lines=lines, text_style=style, font_size=font_size, color=box_color)
                placed = True
                break
            if not placed:
                print(f"[stamp] WARN unable to place stamp on page {page.number + 1}: {pdf_path.name}")
        doc.saveIncr()
    finally:
        doc.close()


def _parse_cn_precise_date(text: str) -> date | None:
    match = re.search(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})年(\d{1,2})月(\d{1,2})日(?!\d)", (text or "").strip())
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _format_cn_date(value: date) -> str:
    return f"{value.year}年{value.month}月{value.day}日"


def _normalize_cn_precise_date_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    parsed = _parse_cn_precise_date(raw)
    if parsed is not None:
        return _format_cn_date(parsed)
    match = re.search(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", raw)
    if not match:
        return ""
    try:
        return _format_cn_date(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
    except ValueError:
        return ""


def _extract_two_precise_dates_from_text(text: str) -> tuple[str, str]:
    s = (text or "").strip()
    if not s:
        return "", ""
    exact: list[str] = []
    pattern = r"(?<!\d)(?:19\d{2}|20\d{2}|21\d{2})[年./-]\d{1,2}[月./-]\d{1,2}日?(?!\d)"
    for m in re.finditer(pattern, s):
        normalized = _normalize_cn_precise_date_text(m.group(0))
        if normalized and normalized not in exact:
            exact.append(normalized)
        if len(exact) >= 2:
            break
    if len(exact) >= 2:
        return exact[0], exact[1]
    return "", ""


def _work_cert_name_with_dedup(name: str, seen: dict[str, int]) -> str:
    index = seen.get(name, 0) + 1
    seen[name] = index
    return f"{name}_{index}" if index > 1 else name


def _extract_work_cert_dates(items: list[dict[str, Any]]) -> tuple[str, str]:
    # Prefer explicit structured fields if present.
    for item in items:
        if not isinstance(item, dict):
            continue
        enrich = dict(item.get("enrichment", {}) or {})
        entry = _normalize_cn_precise_date_text(str(enrich.get("summary_entry_date", "")).strip())
        end = _normalize_cn_precise_date_text(str(enrich.get("summary_end_date", "")).strip())
        if entry and end:
            return entry, end

    # Fallback to parsing summary text from any item.
    for item in items:
        if not isinstance(item, dict):
            continue
        enrich = dict(item.get("enrichment", {}) or {})
        summary = str(enrich.get("work_cert_summary", "")).strip()
        entry, end = _extract_two_precise_dates_from_text(summary)
        if entry and end:
            return entry, end

    # Fallback to time fields.
    entry_date = ""
    end_date = ""
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("label", "")).strip().lower() != "time information":
            continue
        enrich = dict(item.get("enrichment", {}) or {})
        time_type = str(enrich.get("time_type", "")).strip().lower()
        text_raw = str(item.get("text_zh") or item.get("text") or item.get("text_en") or "").strip()
        if time_type == "entry_date":
            entry_date = entry_date or _normalize_cn_precise_date_text(text_raw)
        elif time_type == "end_date":
            end_date = end_date or _normalize_cn_precise_date_text(text_raw)
        elif time_type == "period":
            p_entry, p_end = _extract_two_precise_dates_from_text(text_raw)
            if p_entry and not entry_date:
                entry_date = p_entry
            if p_end and not end_date:
                end_date = p_end
    if entry_date and end_date:
        return entry_date, end_date

    # Last fallback: scan all visible text for two precise dates.
    corpus = []
    for item in items:
        if not isinstance(item, dict):
            continue
        corpus.append(str(item.get("text_zh") or item.get("text") or item.get("text_en") or ""))
        enrich = dict(item.get("enrichment", {}) or {})
        corpus.append(str(enrich.get("work_cert_summary", "") or ""))
    entry, end = _extract_two_precise_dates_from_text("\n".join(corpus))
    if entry and end:
        return entry, end
    return "", ""


def _days_to_gap_text(days: int) -> str:
    months = days // 30
    remain = days % 30
    parts: list[str] = []
    if months:
        parts.append(f"{months}个月")
    if remain:
        parts.append(f"{remain}天")
    return "".join(parts) or "0天"


def _make_work_cert_gap_docx(*, rows: list[dict[str, Any]], dst_docx: Path) -> None:
    doc = Document()
    section = doc.sections[0]
    section.left_margin = Pt(56)
    section.right_margin = Pt(56)
    section.top_margin = Pt(56)
    section.bottom_margin = Pt(56)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run("工作空档期汇总")
    _apply_run_font(tr, size_pt=20, east_asia_font="SimSun")

    valid_rows = [row for row in rows if isinstance(row.get("entry_date_obj"), date) and isinstance(row.get("end_date_obj"), date)]
    valid_rows.sort(key=lambda row: (row["entry_date_obj"], row["end_date_obj"]))
    merged_ranges: list[tuple[date, date]] = []
    for row in valid_rows:
        start = row["entry_date_obj"]
        end = row["end_date_obj"]
        if not merged_ranges:
            merged_ranges.append((start, end))
            continue
        last_start, last_end = merged_ranges[-1]
        if start <= last_end + timedelta(days=1):
            merged_ranges[-1] = (last_start, max(last_end, end))
        else:
            merged_ranges.append((start, end))

    gaps: list[str] = []
    for current, nxt in zip(merged_ranges, merged_ranges[1:]):
        current_end = current[1]
        next_start = nxt[0]
        if next_start <= current_end:
            continue
        gap_start = current_end + timedelta(days=1)
        gap_end = next_start - timedelta(days=1)
        gap_days = (gap_end - gap_start).days + 1
        if gap_days <= 90:
            continue
        gaps.append(f"{_format_cn_date(gap_start)}至{_format_cn_date(gap_end)}，空白{_days_to_gap_text(gap_days)}")

    if not gaps:
        p = doc.add_paragraph()
        _append_mixed_runs(p, "未发现超过3个月的工作空白期。", 12)
    else:
        for idx, text in enumerate(gaps, start=1):
            p = doc.add_paragraph()
            p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
            _append_mixed_runs(p, f"{idx}. {text}", 12)

    dst_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst_docx))


def run_patent_folder_finalize(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    archive_dir = _resolve_patent_archive_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    rows: list[dict[str, Any]] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        name_item = _find_item_by_label(items, "Patent Name")
        title_zh = str((name_item or {}).get("text", "")).strip()
        title_en = str((name_item or {}).get("text_en", "")).strip()
        rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "paper_title_en": title_en,
                "paper_title_zh": title_zh,
            }
        )

    if not rows:
        raise ValueError(f"No valid patent extraction rows found in: {json_dir}")

    catalog_docx = archive_dir / "\u4e13\u5229\u76ee\u5f55.docx"
    catalog_pdf = archive_dir / "\u4e13\u5229\u76ee\u5f55.pdf"
    merged_pdf = archive_dir / "\u4e13\u5229.pdf"

    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    first_page_pdfs: list[Path] = []
    successful_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        stem = str(row.get("stem", "")).strip()
        if not stem:
            continue
        src = next(
            (
                p
                for p in [
                    annotated_dir / f"{stem}{annotated_suffix}.pdf",
                    annotated_dir / f"{stem}.boxed.pdf",
                    annotated_dir / f"{stem}.pdf",
                ]
                if p.exists()
            ),
            None,
        )
        if src is None:
            continue
        dst = archive_dir / f"{stem}\uFF08\u5F52\u6863{idx}\uFF09.pdf"
        _save_first_page_pdf(src_pdf=src, dst_pdf=dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('patent')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="patent", box_color=box_color)
        successful_rows.append(row)
        first_page_pdfs.append(dst)

    if not first_page_pdfs:
        raise FileNotFoundError(f"No annotated PDF files found in: {annotated_dir}")
    rows = successful_rows
    temp_catalog_pages = _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="\u4e13\u5229")
    _assign_catalog_start_pages(rows=rows, pdf_paths=first_page_pdfs, catalog_pages=temp_catalog_pages)
    _make_catalog_docx_with_subtitle(rows=rows, dst_docx=catalog_docx, subtitle_text="\u4e13\u5229")
    _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="\u4e13\u5229")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=first_page_pdfs, out_pdf=merged_pdf)
    _write_json(
        archive_dir / "archive_manifest.json",
        {
            "task": "patent",
            "label": "专利",
            "items": [
                {
                    "task": "patent",
                    "rank": row.get("rank", idx + 1),
                    "title": _catalog_line(row),
                    "paper_title_en": row.get("paper_title_en", ""),
                    "paper_title_zh": row.get("paper_title_zh", ""),
                    "pdf_path": str(first_page_pdfs[idx]),
                    "start_page": row.get("start_page", ""),
                }
                for idx, row in enumerate(rows)
            ],
        },
    )

    print(f"[patent] done. catalog_docx={catalog_docx}")
    print(f"[patent] done. merged={merged_pdf}")
    print(f"[patent] merged first-page pdfs: {len(first_page_pdfs)}")
    return {
        "mode": "patent_finalize",
        "total": len(rows),
        "done": len(rows),
        "copied": len(first_page_pdfs),
        "output_dir": str(archive_dir),
        "catalog_docx": str(catalog_docx),
        "catalog_pdf": str(catalog_pdf),
        "merged_pdf": str(merged_pdf),
    }


def run_award_folder_finalize(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    archive_dir = _resolve_patent_archive_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    rows: list[dict[str, Any]] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        name_item = _find_item_by_label(items, "Award Name")
        title_zh = str((name_item or {}).get("text", "")).strip()
        title_en = str((name_item or {}).get("text_en", "")).strip()
        rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "paper_title_en": title_en,
                "paper_title_zh": title_zh,
            }
        )

    if not rows:
        raise ValueError(f"No valid award extraction rows found in: {json_dir}")

    catalog_docx = archive_dir / "奖项目录.docx"
    catalog_pdf = archive_dir / "奖项目录.pdf"
    merged_pdf = archive_dir / "奖项.pdf"

    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    first_page_pdfs: list[Path] = []
    for idx, row in enumerate(rows, start=1):
        stem = str(row.get("stem", "")).strip()
        if not stem:
            continue
        src = next(
            (
                p
                for p in [
                    annotated_dir / f"{stem}{annotated_suffix}.pdf",
                    annotated_dir / f"{stem}.boxed.pdf",
                    annotated_dir / f"{stem}.pdf",
                ]
                if p.exists()
            ),
            None,
        )
        if src is None:
            continue
        dst = archive_dir / f"{stem}（归档{idx}）.pdf"
        _save_first_page_pdf(src_pdf=src, dst_pdf=dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('award')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="award", box_color=box_color)
        first_page_pdfs.append(dst)

    if not first_page_pdfs:
        raise FileNotFoundError(f"No annotated PDF files found in: {annotated_dir}")
    temp_catalog_pages = _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="奖项")
    _assign_catalog_start_pages(rows=rows, pdf_paths=first_page_pdfs, catalog_pages=temp_catalog_pages)
    _make_catalog_docx_with_subtitle(rows=rows, dst_docx=catalog_docx, subtitle_text="奖项")
    _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="奖项")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=first_page_pdfs, out_pdf=merged_pdf)

    print(f"[award] done. catalog_docx={catalog_docx}")
    print(f"[award] done. merged={merged_pdf}")
    print(f"[award] merged first-page pdfs: {len(first_page_pdfs)}")
    return {
        "mode": "award_finalize",
        "total": len(rows),
        "done": len(rows),
        "copied": len(first_page_pdfs),
        "output_dir": str(archive_dir),
        "catalog_docx": str(catalog_docx),
        "catalog_pdf": str(catalog_pdf),
        "merged_pdf": str(merged_pdf),
    }


def run_work_cert_folder_sort(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    sorted_dir = _resolve_sorted_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        entry_date, end_date = _extract_work_cert_dates(items)
        entry_obj = _parse_cn_precise_date(entry_date)
        end_obj = _parse_cn_precise_date(end_date)
        if entry_obj is None or end_obj is None:
            skipped.append(
                {
                    "json_file": jf.name,
                    "reason": f"missing precise summary dates: entry={entry_date!r} end={end_date!r}",
                }
            )
            print(f"[work_cert sort] WARN skip {jf.name}: entry={entry_date!r} end={end_date!r}")
            continue
        rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "entry_date": entry_date,
                "end_date": end_date,
                "entry_date_obj": entry_obj,
                "end_date_obj": end_obj,
            }
        )

    rows.sort(key=lambda row: (row["entry_date_obj"], row["end_date_obj"]))

    copied = 0
    seen_names: dict[str, int] = {}
    for idx, row in enumerate(rows, start=1):
        stem = str(row["stem"]).strip()
        src = next(
            (
                path
                for path in [
                    annotated_dir / f"{stem}{annotated_suffix}.pdf",
                    annotated_dir / f"{stem}.boxed.pdf",
                    annotated_dir / f"{stem}.pdf",
                ]
                if path.exists()
            ),
            None,
        )
        if src is None:
            row["sorted_pdf_path"] = ""
            continue
        base_name = f"{row['entry_date']}至{row['end_date']}"
        final_name = _work_cert_name_with_dedup(base_name, seen_names)
        dst = sorted_dir / f"{final_name}.pdf"
        shutil.copyfile(src, dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('work_cert')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="work_cert", box_color=box_color)
        row["sorted_pdf_path"] = str(dst.resolve())
        copied += 1

    ranking_json = sorted_dir / "work_cert_ranking.json"
    ranking_json.write_text(
        json.dumps({"items": rows, "skipped": skipped}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    gap_docx = sorted_dir / "工作空档期汇总.docx"
    _make_work_cert_gap_docx(rows=rows, dst_docx=gap_docx)

    print(f"[work_cert sort] done. json={ranking_json}")
    print(f"[work_cert sort] done. gap_docx={gap_docx}")
    print(f"[work_cert sort] copied renamed pdfs: {copied}")
    if skipped:
        print(f"[work_cert sort] skipped files: {len(skipped)}")
    return {
        "mode": "work_cert_sort",
        "total": len(rows),
        "done": len(rows),
        "copied": copied,
        "output_dir": str(sorted_dir),
        "ranking_json": str(ranking_json),
        "gap_docx": str(gap_docx),
        "skipped": skipped,
    }


def run_journal_folder_sort(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
    ncs_config_path: str | Path | None = None,
    ccf_config_path: str | Path | None = None,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    sorted_dir = _resolve_sorted_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    ncs_cfg_path = Path(ncs_config_path or str(app_cfg.get("sort", {}).get("ncs_config", "configs/ncs_journals.yaml")))
    ncs_rules = _load_ncs_rules(ncs_cfg_path)
    ccf_cfg_path = Path(ccf_config_path or str(app_cfg.get("sort", {}).get("ccf_journal_config", "configs/ccf_journal.yaml")))
    ccf_rules = _load_ccf_rules(ccf_cfg_path)

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    raw_rows: list[dict[str, Any]] = []
    if_values: list[float] = []
    cite_values: list[float] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        journal_item = _find_item_by_label(items, "Journal Name")
        title_item = _find_item_by_label(items, "Paper Title")
        author_item = _find_item_by_label(items, "Authors")

        journal_name = str((journal_item or {}).get("text", "")).strip()
        author_text = str((author_item or {}).get("text", "")).strip()
        paper_title_en = str((title_item or {}).get("text_en", "")).strip()
        paper_title_zh = str((title_item or {}).get("text", "")).strip()
        citation_raw = (title_item or {}).get("enrichment", {}).get("citation_count", "")
        if_raw = (journal_item or {}).get("enrichment", {}).get("impact_factor", "")

        if_value = _safe_float(if_raw, 0.0)
        cite_value = _safe_float(citation_raw, 0.0)
        rank, total = _parse_author_rank(author_text)
        ncs_main, ncs_sub, ncs_source = _classify_ncs(journal_name, ncs_rules)
        ccf_tier, ccf_source = _classify_ccf_tier(journal_name, ccf_rules)
        ccf_score_raw = 100.0 if ccf_tier == "A" else (70.0 if ccf_tier == "B" else (40.0 if ccf_tier == "C" else 0.0))
        if ncs_main == 1:
            ncs_sub = 0

        if_values.append(if_value)
        cite_values.append(math.log1p(max(0.0, cite_value)))
        raw_rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "journal_name": journal_name,
                "author_text": author_text,
                "paper_title_en": paper_title_en,
                "paper_title_zh": paper_title_zh,
                "author_rank": rank,
                "author_total": total,
                "impact_factor_raw": if_value,
                "citation_raw": cite_value,
                "ncs_main": ncs_main,
                "ncs_sub": ncs_sub,
                "ncs_source": ncs_source,
                "ccf_tier": ccf_tier,
                "ccf_source": ccf_source,
                "ccf_raw": ccf_score_raw,
            }
        )

    weights = dict(app_cfg.get("sort", {}).get("weights", {}) or {})
    w_author = float(weights.get("author", 0.30))
    w_main = float(weights.get("ncs_main", 0.20))
    w_ccf = float(weights.get("ccf", 0.15))
    w_if = float(weights.get("impact_factor", 0.20))
    w_sub = float(weights.get("ncs_sub", 0.10))
    w_cite = float(weights.get("citation", 0.05))

    for row in raw_rows:
        author_score = _author_score(int(row["author_rank"]), int(row["author_total"]))
        if_score = _minmax(if_values, float(row["impact_factor_raw"]))
        cite_score = _minmax(cite_values, math.log1p(max(0.0, float(row["citation_raw"]))))
        ncs_main_score = 100.0 if int(row["ncs_main"]) == 1 else 0.0
        ncs_sub_score = 100.0 if int(row["ncs_sub"]) == 1 else 0.0
        ccf_score = float(row["ccf_raw"])
        total_score = w_author * author_score + w_main * ncs_main_score + w_ccf * ccf_score + w_if * if_score + w_sub * ncs_sub_score + w_cite * cite_score
        row["scores"] = {
            "author": round(author_score, 4),
            "ncs_main": round(ncs_main_score, 4),
            "ccf": round(ccf_score, 4),
            "impact_factor": round(if_score, 4),
            "ncs_sub": round(ncs_sub_score, 4),
            "citation": round(cite_score, 4),
            "total": round(total_score, 4),
        }

    rows = sorted(
        raw_rows,
        key=lambda r: (
            float(r["scores"]["total"]),
            int(r["ncs_main"]),
            float(r["scores"]["ccf"]),
            float(r["scores"]["author"]),
            float(r["scores"]["impact_factor"]),
            int(r["ncs_sub"]),
            float(r["scores"]["citation"]),
        ),
        reverse=True,
    )

    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    for old_pdf in sorted_dir.glob("*.pdf"):
        old_pdf.unlink()

    copied = 0
    ranked_pdf_paths: list[Path] = []
    for idx, row in enumerate(rows, start=1):
        stem = str(row["stem"])
        src = next((p for p in [annotated_dir / f"{stem}{annotated_suffix}.pdf", annotated_dir / f"{stem}.boxed.pdf"] if p.exists()), None)
        if src is None:
            row["sorted_pdf_path"] = ""
            continue
        dst = sorted_dir / f"{stem}\uFF08\u6392\u5E8F{idx}\uFF09.pdf"
        _save_first_page_pdf(src_pdf=src, dst_pdf=dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('journal')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="journal", box_color=box_color)
        row["sorted_pdf_path"] = str(dst.resolve())
        ranked_pdf_paths.append(dst)
        copied += 1

    ranking_json = sorted_dir / "ranking.json"
    ranking_csv = sorted_dir / "ranking.csv"

    catalog_docx = sorted_dir / "期刊目录.docx"
    catalog_pdf = sorted_dir / "期刊目录.pdf"
    merged_pdf = sorted_dir / "期刊.pdf"
    if not ranked_pdf_paths:
        raise FileNotFoundError(f"No ranked PDF files found in: {sorted_dir}")
    temp_catalog_pages = _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="期刊")
    _assign_catalog_start_pages(rows=rows, pdf_paths=ranked_pdf_paths, catalog_pages=temp_catalog_pages)
    ranking_json.write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    with ranking_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["rank", "stem", "start_page", "total", "author", "ncs_main", "ccf", "impact_factor", "ncs_sub", "citation", "ccf_tier", "author_rank", "author_total", "ncs_source", "ccf_source", "sorted_pdf_path"])
        for i, row in enumerate(rows, start=1):
            s = row["scores"]
            writer.writerow([i, row["stem"], row.get("start_page", ""), s["total"], s["author"], s["ncs_main"], s["ccf"], s["impact_factor"], s["ncs_sub"], s["citation"], row["ccf_tier"], row["author_rank"], row["author_total"], row["ncs_source"], row["ccf_source"], row.get("sorted_pdf_path", "")])
    _make_catalog_docx_with_subtitle(rows=rows, dst_docx=catalog_docx, subtitle_text="期刊")
    _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="期刊")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=ranked_pdf_paths, out_pdf=merged_pdf)

    print(f"[sort] done. json={ranking_json}")
    print(f"[sort] done. csv={ranking_csv}")
    print(f"[sort] done. catalog_docx={catalog_docx}")
    print(f"[sort] done. merged={merged_pdf}")
    print(f"[sort] copied ranked pdfs: {copied}")
    return {"mode": "sort", "total": len(rows), "done": len(rows), "copied": copied, "output_dir": str(sorted_dir), "ranking_json": str(ranking_json), "catalog_docx": str(catalog_docx), "catalog_pdf": str(catalog_pdf), "merged_pdf": str(merged_pdf)}


def run_conference_folder_sort(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
    ccf_config_path: str | Path | None = None,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    sorted_dir = _resolve_sorted_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    ccf_cfg_path = Path(ccf_config_path or str(app_cfg.get("sort", {}).get("ccf_conference_config", "configs/ccf_conference.yaml")))
    ccf_rules = _load_ccf_rules(ccf_cfg_path)

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    raw_rows: list[dict[str, Any]] = []
    years: list[float] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        conf_item = _find_item_by_label(items, "Conference Name")
        title_item = _find_item_by_label(items, "Paper Title")
        author_item = _find_item_by_label(items, "Authors")

        conference_name = str((conf_item or {}).get("text_en") or (conf_item or {}).get("text") or "").strip()
        conference_time = str((conf_item or {}).get("enrichment", {}).get("conference_time", "")).strip()
        conference_location = str((conf_item or {}).get("enrichment", {}).get("conference_location", "")).strip()
        author_text = str((author_item or {}).get("text", "")).strip()
        paper_title_en = str((title_item or {}).get("text_en", "")).strip()
        paper_title_zh = str((title_item or {}).get("text", "")).strip()

        author_rank, author_total = _parse_author_rank(author_text)
        ccf_tier, ccf_source = _classify_ccf_tier(conference_name, ccf_rules)
        ccf_score_raw = 100.0 if ccf_tier == "A" else (70.0 if ccf_tier == "B" else (40.0 if ccf_tier == "C" else 0.0))
        year_raw = float(_extract_year_from_text(conference_time))
        years.append(year_raw)
        raw_rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "conference_name": conference_name,
                "conference_time": conference_time,
                "conference_location": conference_location,
                "author_text": author_text,
                "paper_title_en": paper_title_en,
                "paper_title_zh": paper_title_zh,
                "author_rank": author_rank,
                "author_total": author_total,
                "ccf_tier": ccf_tier,
                "ccf_source": ccf_source,
                "ccf_raw": ccf_score_raw,
                "year_raw": year_raw,
            }
        )

    weights = dict(app_cfg.get("sort", {}).get("conference_weights", {}) or {})
    w_author = float(weights.get("author", 0.30))
    w_ccf = float(weights.get("ccf", 0.50))
    w_year = float(weights.get("year", 0.20))
    for row in raw_rows:
        author_score = _author_score(int(row["author_rank"]), int(row["author_total"]))
        ccf_score = float(row["ccf_raw"])
        year_score = _minmax(years, float(row["year_raw"]))
        total_score = w_author * author_score + w_ccf * ccf_score + w_year * year_score
        row["scores"] = {"author": round(author_score, 4), "ccf": round(ccf_score, 4), "year": round(year_score, 4), "total": round(total_score, 4)}

    rows = sorted(raw_rows, key=lambda r: (float(r["scores"]["total"]), float(r["scores"]["ccf"]), float(r["scores"]["author"]), float(r["scores"]["year"])), reverse=True)

    for old_pdf in sorted_dir.glob("*.pdf"):
        old_pdf.unlink()

    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    copied = 0
    ranked_pdf_paths: list[Path] = []
    for idx, row in enumerate(rows, start=1):
        stem = str(row["stem"])
        src = next((p for p in [annotated_dir / f"{stem}{annotated_suffix}.pdf", annotated_dir / f"{stem}.boxed.pdf"] if p.exists()), None)
        if src is None:
            row["sorted_pdf_path"] = ""
            continue
        dst = sorted_dir / f"{stem}（排序{idx}）.pdf"
        _save_first_page_pdf(src_pdf=src, dst_pdf=dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('conference')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="conference", box_color=box_color)
        row["sorted_pdf_path"] = str(dst.resolve())
        ranked_pdf_paths.append(dst)
        copied += 1

    ranking_json = sorted_dir / "ranking.json"
    ranking_csv = sorted_dir / "ranking.csv"

    catalog_docx = sorted_dir / "会议目录.docx"
    catalog_pdf = sorted_dir / "会议目录.pdf"
    merged_pdf = sorted_dir / "会议.pdf"
    if not ranked_pdf_paths:
        raise FileNotFoundError(f"No ranked PDF files found in: {sorted_dir}")
    temp_catalog_pages = _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="会议")
    _assign_catalog_start_pages(rows=rows, pdf_paths=ranked_pdf_paths, catalog_pages=temp_catalog_pages)
    ranking_json.write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    with ranking_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["rank", "stem", "start_page", "total", "author", "ccf", "year", "ccf_tier", "author_rank", "author_total", "conference_time", "conference_location", "ccf_source", "sorted_pdf_path"])
        for i, row in enumerate(rows, start=1):
            s = row["scores"]
            writer.writerow([i, row["stem"], row.get("start_page", ""), s["total"], s["author"], s["ccf"], s["year"], row["ccf_tier"], row["author_rank"], row["author_total"], row["conference_time"], row["conference_location"], row["ccf_source"], row.get("sorted_pdf_path", "")])
    _make_catalog_docx_with_subtitle(rows=rows, dst_docx=catalog_docx, subtitle_text="会议")
    _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="会议")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=ranked_pdf_paths, out_pdf=merged_pdf)

    print(f"[sort] done. json={ranking_json}")
    print(f"[sort] done. csv={ranking_csv}")
    print(f"[sort] done. catalog_docx={catalog_docx}")
    print(f"[sort] done. merged={merged_pdf}")
    print(f"[sort] copied ranked pdfs: {copied}")
    return {"mode": "sort", "total": len(rows), "done": len(rows), "copied": copied, "output_dir": str(sorted_dir), "ranking_json": str(ranking_json), "catalog_docx": str(catalog_docx), "catalog_pdf": str(catalog_pdf), "merged_pdf": str(merged_pdf)}


def run_project_folder_sort(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    box_color = tuple(float(x) for x in list(app_cfg.get("output", {}).get("box_color", [1, 0, 0]))[:3])

    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    sorted_dir = _resolve_sorted_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)

    json_files = sorted(json_dir.glob("*.extraction.json"))
    if not json_files:
        raise FileNotFoundError(f"No extraction json files found in: {json_dir}")

    raw_rows: list[dict[str, Any]] = []
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        author_item = _find_item_by_label(items, "Authors")
        project_name_item = _find_item_by_label(items, "Project Name")

        author_text = str((author_item or {}).get("text", "")).strip()
        paper_title_en = str((project_name_item or {}).get("text_en", "")).strip()
        paper_title_zh = str((project_name_item or {}).get("text", "")).strip()
        author_rank, author_total = _parse_author_rank(author_text)
        author_score = _author_score(author_rank, author_total)
        raw_rows.append(
            {
                "stem": jf.name[: -len(".extraction.json")],
                "json_path": str(jf),
                "author_text": author_text,
                "paper_title_en": paper_title_en,
                "paper_title_zh": paper_title_zh,
                "author_rank": author_rank,
                "author_total": author_total,
                "scores": {
                    "author": round(author_score, 4),
                    "total": round(author_score, 4),
                },
            }
        )

    rows = sorted(
        raw_rows,
        key=lambda r: (
            float(r["scores"]["total"]),
            -int(r["author_rank"]),
            -int(r["author_total"]),
            str(r["paper_title_en"] or r["paper_title_zh"] or r["stem"]).lower(),
        ),
        reverse=True,
    )

    annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    for old_pdf in sorted_dir.glob("*.pdf"):
        old_pdf.unlink()

    copied = 0
    ranked_pdf_paths: list[Path] = []
    for idx, row in enumerate(rows, start=1):
        stem = str(row["stem"])
        src = next((p for p in [annotated_dir / f"{stem}{annotated_suffix}.pdf", annotated_dir / f"{stem}.boxed.pdf"] if p.exists()), None)
        if src is None:
            row["sorted_pdf_path"] = ""
            continue
        dst = sorted_dir / f"{stem}\uFF08\u6392\u5E8F{idx}\uFF09.pdf"
        shutil.copyfile(src, dst)
        row["rank"] = idx
        row["corner_mark_text"] = f"{_task_label_zh('project')}{idx}"
        _stamp_pdf_pages(pdf_path=dst, stamp_text=str(row["corner_mark_text"]), task_name="project", box_color=box_color)
        row["sorted_pdf_path"] = str(dst.resolve())
        ranked_pdf_paths.append(dst)
        copied += 1

    ranking_json = sorted_dir / "ranking.json"
    ranking_csv = sorted_dir / "ranking.csv"

    catalog_docx = sorted_dir / "项目目录.docx"
    catalog_pdf = sorted_dir / "项目目录.pdf"
    merged_pdf = sorted_dir / "项目.pdf"
    if not ranked_pdf_paths:
        raise FileNotFoundError(f"No ranked PDF files found in: {sorted_dir}")
    temp_catalog_pages = _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="项目")
    _assign_catalog_start_pages(rows=rows, pdf_paths=ranked_pdf_paths, catalog_pages=temp_catalog_pages)
    ranking_json.write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    with ranking_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["rank", "stem", "start_page", "total", "author", "author_rank", "author_total", "author_text", "sorted_pdf_path"])
        for i, row in enumerate(rows, start=1):
            s = row["scores"]
            writer.writerow([i, row["stem"], row.get("start_page", ""), s["total"], s["author"], row["author_rank"], row["author_total"], row["author_text"], row.get("sorted_pdf_path", "")])
    _make_catalog_docx_with_subtitle(rows=rows, dst_docx=catalog_docx, subtitle_text="项目")
    _make_catalog_pdf_with_subtitle(rows=rows, dst_pdf=catalog_pdf, subtitle_text="项目")
    _merge_catalog_and_ranked_pages(catalog_pdf=catalog_pdf, ranked_pdfs=ranked_pdf_paths, out_pdf=merged_pdf)

    print(f"[sort] done. json={ranking_json}")
    print(f"[sort] done. csv={ranking_csv}")
    print(f"[sort] done. catalog_docx={catalog_docx}")
    print(f"[sort] done. merged={merged_pdf}")
    print(f"[sort] copied ranked pdfs: {copied}")
    return {"mode": "sort", "total": len(rows), "done": len(rows), "copied": copied, "output_dir": str(sorted_dir), "ranking_json": str(ranking_json), "catalog_docx": str(catalog_docx), "catalog_pdf": str(catalog_pdf), "merged_pdf": str(merged_pdf)}
