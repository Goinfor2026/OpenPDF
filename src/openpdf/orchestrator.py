from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable

from .enrichment import enrich_extraction_jsons_interactive
from .models import BoxNorm, ExtractionResult, FieldDetection
from .providers import (
    ExtractorProvider,
    MockProvider,
    OpenAICompatibleBatchProvider,
    OpenAICompatibleProvider,
)
from .sorting import (
    run_award_folder_finalize,
    run_conference_folder_sort,
    run_journal_folder_sort,
    run_patent_folder_finalize,
    run_project_folder_sort,
    run_work_cert_folder_sort,
)
from .stages import draw_boxes_on_pdf, render_pages_to_base64
from .tasks import get_task
from .yaml_io import load_yaml

ANNOTATED_SUFFIX_DEFAULT = "\uFF08\u5DF2\u6807\u6CE8\uFF09"
SORTED_SUFFIX_DEFAULT = "\uFF08\u5DF2\u6392\u5E8F\uFF09"


def _resolve_render_dpi(*, app_cfg: dict[str, Any], pipe_cfg: dict[str, Any] | None = None) -> int:
    render_cfg = dict(app_cfg["render"])
    if pipe_cfg is not None:
        render_cfg.update(dict(pipe_cfg.get("render", {}) or {}))
    return int(render_cfg["dpi"])


def _parse_cn_number_token(token: str) -> int | None:
    s = (token or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    digit_map = {
        "零": 0,
        "〇": 0,
        "○": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    if s == "十":
        return 10
    if "十" in s:
        left, _, right = s.partition("十")
        tens = digit_map.get(left, 1 if left == "" else -1)
        ones = digit_map.get(right, 0 if right == "" else -1)
        if tens >= 0 and ones >= 0:
            return tens * 10 + ones
        return None
    if len(s) == 1:
        return digit_map.get(s)
    return None


def _normalize_degree_date_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return s
    s = re.sub(r"\s*年\s*", "年", s)
    s = re.sub(r"\s*月\s*", "月", s)
    s = re.sub(r"\s*日\s*", "日", s)
    s = re.sub(r"\s*\.\s*", ".", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_degree_university_text(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return s
    up = s.upper()
    if "TRUSTEES OF " in up:
        idx = up.find("TRUSTEES OF ")
        s = s[idx + len("TRUSTEES OF ") :].strip()
        up = s.upper()
    if up.startswith("THE "):
        s = s[4:].strip()
        up = s.upper()
    for sep in (" IN THE CITY OF ", " IN THE ", " BOARD OF ", ","):
        idx = up.find(sep)
        if idx > 0:
            s = s[:idx].strip()
            up = s.upper()
    return s


def _normalize_degree_date_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return s
    match_cn_raw = re.search(
        r"([零一二三四五六七八九〇○ＯoO\d]{4})年([一二三四五六七八九十两\d]{1,3})月(?:(\d{1,2}|[一二三四五六七八九十两]{1,3})[日号]?)?",
        re.sub(r"\s+", "", s),
    )
    if match_cn_raw:
        year_text = match_cn_raw.group(1).translate(str.maketrans("零一二三四五六七八九〇○ＯoO", "012345678900000"))
        if year_text.isdigit():
            year = int(year_text)
            month = _parse_cn_number_token(match_cn_raw.group(2))
            day = _parse_cn_number_token(match_cn_raw.group(3)) if match_cn_raw.group(3) else None
            if month is not None and 1 <= month <= 12:
                if day is None:
                    return f"{year}年{month}月"
                if 1 <= day <= 31:
                    return f"{year}年{month}月{day}日"
    patterns = [
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})\s*[.\-/年]\s*(\d{1,2})\s*[.\-/月]\s*(\d{1,2})(?:\s*[日号])?(?!\d)",
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})\s*[.\-/年]\s*(\d{1,2})(?:\s*[月])?(?!\d)",
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})(?!\d)",
    ]
    for idx, pattern in enumerate(patterns):
        match = re.search(pattern, s)
        if not match:
            continue
        year = int(match.group(1))
        if idx == 0:
            month = int(match.group(2))
            day = int(match.group(3))
            if 1 <= month <= 12 and 1 <= day <= 31:
                return f"{year}年{month}月{day}日"
        elif idx == 1:
            month = int(match.group(2))
            if 1 <= month <= 12:
                return f"{year}年{month}月"
        else:
            return str(year)
    cn_digits = str.maketrans("零一二三四五六七八九〇○ＯoO", "012345678900000")
    normalized = re.sub(r"\s+", "", s).translate(cn_digits)
    match = re.search(
        r"(?<!\d)([12]\d{3})年(\d{1,2})月(?:(\d{1,2})[日号]?)?",
        normalized,
    )
    if match:
        year = int(match.group(1))
        month = int(match.group(2))
        day = int(match.group(3)) if match.group(3) else None
        if 1 <= month <= 12:
            if day is None:
                return f"{year}年{month}月"
            if 1 <= day <= 31:
                return f"{year}年{month}月{day}日"
    return normalized


def _degree_items_duplicate(a: FieldDetection, b: FieldDetection) -> bool:
    ta = re.sub(r"\s+", " ", (a.text_zh or a.text or "").strip()).lower()
    tb = re.sub(r"\s+", " ", (b.text_zh or b.text or "").strip()).lower()
    if not ta or ta != tb:
        return False
    if a.bbox_norm is None or b.bbox_norm is None:
        return False
    eps = 1e-3
    return (
        abs(a.bbox_norm.x0 - b.bbox_norm.x0) <= eps
        and abs(a.bbox_norm.y0 - b.bbox_norm.y0) <= eps
        and abs(a.bbox_norm.x1 - b.bbox_norm.x1) <= eps
        and abs(a.bbox_norm.y1 - b.bbox_norm.y1) <= eps
    )


def _normalize_degree_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "degree":
        return
    for item in extraction.items:
        label = item.label.strip().lower()
        if label == "graduation time":
            item.text_zh = _normalize_degree_date_text(item.text_zh)
        elif label == "university name":
            item.text = _normalize_degree_university_text(item.text)
            if item.text_en:
                item.text_en = _normalize_degree_university_text(item.text_en)

    major_item = next((it for it in extraction.items if it.label.strip().lower() == "major"), None)
    degree_item = next((it for it in extraction.items if it.label.strip().lower() == "degree type"), None)
    if major_item is not None and degree_item is not None and _degree_items_duplicate(major_item, degree_item):
        extraction.items = [it for it in extraction.items if it is not major_item]


def _normalize_patent_date_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return s
    m = re.search(r"(19\d{2}|20\d{2}|21\d{2})[.\-/年\s]*(\d{1,2})?[.\-/月\s]*(\d{1,2})?", s)
    if not m:
        return s
    year = m.group(1)
    month = m.group(2)
    day = m.group(3)
    if month and day:
        return f"{int(year)}年{int(month)}月{int(day)}日"
    if month:
        return f"{int(year)}年{int(month)}月"
    return f"{int(year)}年"


def _normalize_patent_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "patent":
        return
    for item in extraction.items:
        if item.label.strip().lower() != "patent date":
            continue
        item.text = _normalize_patent_date_text(item.text)


def _normalize_passport_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "passport":
        return
    for item in extraction.items:
        if item.label.strip().lower() != "birth date":
            continue
        item.text = _normalize_patent_date_text(item.text)


def _normalize_award_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "award":
        return
    award_date_item: FieldDetection | None = None
    issuing_org_item: FieldDetection | None = None
    fallback_item: FieldDetection | None = None
    date_fallback_item: FieldDetection | None = None
    for item in extraction.items:
        label = item.label.strip().lower()
        if label == "award date":
            award_date_item = item
            item.text = _normalize_patent_date_text(item.text)
        elif label == "issuing organization":
            issuing_org_item = item
        elif label in ("conference name", "journal name", "source name") and fallback_item is None:
            fallback_item = item
        if (
            label in ("award name", "issuing organization", "conference name", "journal name", "source name")
            and date_fallback_item is None
            and re.search(r"(19\d{2}|20\d{2}|21\d{2})", " ".join([item.text, item.text_en, item.text_zh]))
        ):
            date_fallback_item = item
    if issuing_org_item is not None and fallback_item is not None and not issuing_org_item.text.strip():
        issuing_org_item.text = fallback_item.text
        issuing_org_item.text_en = fallback_item.text_en
        issuing_org_item.text_zh = fallback_item.text_zh
        issuing_org_item.bbox_norm = fallback_item.bbox_norm
    if award_date_item is not None and not award_date_item.text.strip() and date_fallback_item is not None:
        date_text = _normalize_patent_date_text(
            " ".join(
                part.strip()
                for part in [date_fallback_item.text, date_fallback_item.text_en, date_fallback_item.text_zh]
                if part.strip()
            )
        )
        if date_text:
            award_date_item.text = date_text
            award_date_item.text_en = date_fallback_item.text_en
            award_date_item.text_zh = date_fallback_item.text_zh
            award_date_item.bbox_norm = date_fallback_item.bbox_norm


def _item_has_value(item: FieldDetection) -> bool:
    return any(part.strip() for part in (item.text, item.text_en, item.text_zh))


def _item_sort_key(item: FieldDetection) -> tuple[float, float]:
    if item.bbox_norm is None:
        return (float("inf"), float("inf"))
    return (item.bbox_norm.y0, item.bbox_norm.x0)


def _normalize_work_cert_time_type(value: str) -> str:
    normalized = re.sub(r"[^a-z_]", "", (value or "").strip().lower())
    mapping = {
        "entrydate": "entry_date",
        "startdate": "entry_date",
        "joindate": "entry_date",
        "enddate": "end_date",
        "finishdate": "end_date",
        "exitdate": "end_date",
        "duration": "duration",
        "tenure": "duration",
        "period": "period",
        "timerange": "period",
        "academicyear": "academic_year",
        "yearrange": "academic_year",
        "other": "other",
    }
    return mapping.get(normalized, normalized if normalized in {"entry_date", "end_date", "duration", "period", "academic_year", "other"} else "other")


def _parse_work_cert_single_date(text: str) -> tuple[int, int | None, int | None] | None:
    s = (text or "").strip()
    if not s:
        return None
    patterns = [
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})[.\-/年\s]+(\d{1,2})[.\-/月\s]+(\d{1,2})(?!\d)",
        r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})[.\-/](19\d{2}|20\d{2}|21\d{2})(?!\d)",
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})[.\-/年\s]+(\d{1,2})(?!\d)",
        r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})(?!\d)",
    ]
    for idx, pattern in enumerate(patterns):
        match = re.search(pattern, s)
        if not match:
            continue
        if idx == 0:
            return int(match.group(1)), int(match.group(2)), int(match.group(3))
        if idx == 1:
            return int(match.group(3)), int(match.group(2)), int(match.group(1))
        if idx == 2:
            return int(match.group(1)), int(match.group(2)), None
        return int(match.group(1)), None, None
    return None


def _format_work_cert_date(parts: tuple[int, int | None, int | None] | None) -> str:
    if parts is None:
        return ""
    year, month, day = parts
    if month is not None and day is not None:
        return f"{year}年{month}月{day}日"
    if month is not None:
        return f"{year}年{month}月"
    return f"{year}年"


def _extract_range_dates(text: str) -> list[tuple[int, int | None, int | None]]:
    patterns = [
        r"(?:19\d{2}|20\d{2}|21\d{2})[.\-/]\d{1,2}[.\-/]\d{1,2}",
        r"\d{1,2}[.\-/]\d{1,2}[.\-/](?:19\d{2}|20\d{2}|21\d{2})",
        r"(?:19\d{2}|20\d{2}|21\d{2})年\d{1,2}月\d{1,2}日",
        r"(?:19\d{2}|20\d{2}|21\d{2})[.\-/]\d{1,2}",
        r"(?:19\d{2}|20\d{2}|21\d{2})年\d{1,2}月",
    ]
    matches: list[tuple[int, int | None, int | None]] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            parts = _parse_work_cert_single_date(match.group(0))
            if parts is not None and parts not in matches:
                matches.append(parts)
    return matches


def _format_date_range(text: str) -> str:
    dates = _extract_range_dates(text)
    if len(dates) < 2:
        return ""
    start_text = _format_work_cert_date(dates[0])
    end_text = _format_work_cert_date(dates[1])
    if not start_text or not end_text:
        return ""
    return f"{start_text}至{end_text}"


def _extract_duration_components(text: str) -> tuple[int, int, int] | None:
    s = (text or "").lower()
    if not s:
        return None
    year = 0
    month = 0
    day = 0
    patterns = [
        (r"(\d+)\s*(?:years?|yrs?)", "year"),
        (r"(\d+)\s*(?:months?|mos?)", "month"),
        (r"(\d+)\s*(?:days?)", "day"),
        (r"(\d+)\s*年", "year"),
        (r"(\d+)\s*个?月", "month"),
        (r"(\d+)\s*天", "day"),
    ]
    for pattern, part in patterns:
        for match in re.finditer(pattern, s):
            value = int(match.group(1))
            if part == "year":
                year = max(year, value)
            elif part == "month":
                month = max(month, value)
            else:
                day = max(day, value)
    if year or month or day:
        return year, month, day
    if _is_implicit_one_year_duration(s):
        return 1, 0, 0
    return None


def _format_duration(year: int, month: int, day: int) -> str:
    parts: list[str] = []
    if year:
        parts.append(f"{year}年")
    if month:
        parts.append(f"{month}个月")
    if day:
        parts.append(f"{day}天")
    return "".join(parts)


def _compute_duration_from_range(text: str) -> str:
    dates = _extract_range_dates(text)
    if len(dates) < 2:
        return ""
    sy, sm, sd = dates[0]
    ey, em, ed = dates[1]
    if sm is None or em is None:
        return ""
    if sd is None:
        sd = 1
    if ed is None:
        ed = 1
    try:
        start_date = date(sy, sm, sd)
        end_date = date(ey, em, ed)
    except ValueError:
        return ""
    if end_date < start_date:
        return ""
    delta_days = (end_date - start_date).days
    if delta_days <= 31:
        return f"{max(1, delta_days)}天"
    total_months = max(0, (ey - sy) * 12 + (em - sm) - (1 if ed < sd else 0))
    years = total_months // 12
    months = total_months % 12
    if years == 0 and months == 0:
        months = max(1, math.ceil(delta_days / 30))
    return _format_duration(years, months, 0)


def _is_implicit_one_year_duration(text: str) -> bool:
    s = re.sub(r"\s+", "", (text or "").lower())
    if not s:
        return False
    tokens = {
        "本年度",
        "当年",
        "本年",
        "本学年",
        "当前学年",
        "currentyear",
        "thisyear",
        "currentacademicyear",
        "thisacademicyear",
        "academicyear",
    }
    return any(token in s for token in tokens)


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        is_leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if is_leap else 28
    if month in {4, 6, 9, 11}:
        return 30
    return 31


def _shift_date_by_duration(base: date, duration: tuple[int, int, int], *, direction: int) -> date:
    years, months, days = duration
    total_months = (years * 12 + months) * direction
    target_year = base.year
    target_month = base.month + total_months
    while target_month > 12:
        target_month -= 12
        target_year += 1
    while target_month < 1:
        target_month += 12
        target_year -= 1
    target_day = min(base.day, _days_in_month(target_year, target_month))
    shifted = date(target_year, target_month, target_day)
    if days:
        shifted = shifted.fromordinal(shifted.toordinal() + direction * days)
    return shifted


def _derive_work_cert_dates(
    *,
    entry_date: str,
    end_date: str,
    duration_text: str,
) -> tuple[str, str]:
    duration = _extract_duration_components(duration_text)
    if duration is None:
        return entry_date, end_date
    if not entry_date and _is_precise_work_cert_day(end_date):
        parsed_end = _parse_work_cert_single_date(end_date)
        if parsed_end and parsed_end[1] and parsed_end[2]:
            derived = _shift_date_by_duration(date(parsed_end[0], parsed_end[1], parsed_end[2]), duration, direction=-1)
            entry_date = _format_work_cert_date((derived.year, derived.month, derived.day))
    if not end_date and _is_precise_work_cert_day(entry_date):
        parsed_entry = _parse_work_cert_single_date(entry_date)
        if parsed_entry and parsed_entry[1] and parsed_entry[2]:
            derived = _shift_date_by_duration(date(parsed_entry[0], parsed_entry[1], parsed_entry[2]), duration, direction=1)
            end_date = _format_work_cert_date((derived.year, derived.month, derived.day))
    return entry_date, end_date


def _is_non_work_cert_time_text(text: str) -> bool:
    s = re.sub(r"\s+", " ", (text or "").strip()).lower()
    if not s:
        return False
    normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)
    keywords = [
        "documento valido fino",
        "document valid until",
        "valid until",
        "valid thru",
        "expires on",
        "expiry",
        "expiration",
        "scadenza",
        "validity",
        "id card",
        "passport",
        "identity card",
        "permesso di soggiorno",
        "residence permit",
        "有效期",
        "有效期至",
        "证件有效期",
        "身份证",
        "护照",
    ]
    title_only_tokens = {
        "duratadelcontratto",
        "contractduration",
        "periododelcontratto",
        "contractperiod",
        "duratacontratto",
        "duratadelrapporto",
        "dataofcontract",
        "datadistipula",
        "stipulationdate",
        "dateofissue",
        "issuedate",
        "签发日期",
        "出具时间",
        "出具日期",
        "签署日期",
        "订立日期",
        "合同期限",
        "合同期间",
    }
    return any(keyword in s for keyword in keywords) or normalized in title_only_tokens


def _work_cert_time_year(item: FieldDetection) -> int | None:
    value = _best_work_cert_field_text(item)
    parsed = _parse_work_cert_single_date(value)
    if parsed is not None:
        return parsed[0]
    years = re.findall(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})(?!\d)", " ".join([item.text, item.text_en, item.text_zh]))
    return int(years[0]) if years else None


def _prompt_work_cert_time_review(item: FieldDetection, *, dominant_years: list[int]) -> bool:
    time_type = str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower()
    prompt = (
        f"检测到可能偏离主要工作时间分布的时间信息，是否保留为 {time_type}? "
        f"[page={item.page_index + 1}; text={item.text.strip()}; text_zh={item.text_zh.strip()}; "
        f"dominant_years={','.join(str(year) for year in dominant_years)}] (y/n): "
    )
    try:
        answer = input(prompt).strip().lower()
    except EOFError as e:
        raise RuntimeError("Work cert time review requires terminal input, but no stdin is available.") from e
    return answer in {"y", "yes", "1", "true"}


def _review_work_cert_time_distribution_interactive(time_items: list[FieldDetection]) -> None:
    active_items = [
        item
        for item in time_items
        if str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower() != "other"
    ]
    year_map: list[tuple[FieldDetection, int]] = []
    for item in active_items:
        year = _work_cert_time_year(item)
        if year is not None:
            year_map.append((item, year))
    if len(year_map) < 2:
        return

    anchor_candidates = [
        (item, year)
        for item, year in year_map
        if str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower() in {"entry_date", "period", "academic_year"}
    ]
    if not anchor_candidates:
        anchor_candidates = year_map
    anchor_candidates.sort(key=lambda pair: (pair[1], pair[0].page_index))
    dominant_years = sorted({year for _, year in anchor_candidates[:2]})
    dominant_min = min(dominant_years)
    dominant_max = max(dominant_years)

    for item, year in year_map:
        time_type = str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower()
        if time_type == "duration":
            continue
        if dominant_min - 3 <= year <= dominant_max + 3:
            continue
        if _prompt_work_cert_time_review(item, dominant_years=dominant_years):
            continue
        item.enrichment["time_type"] = "other"


def _normalize_work_cert_time_value(item: FieldDetection) -> None:
    label = item.label.strip().lower()
    if label != "time information":
        return
    time_type = _normalize_work_cert_time_type(str(item.enrichment.get("time_type", "") if item.enrichment else ""))
    source_text = " ".join(part.strip() for part in [item.text_zh, item.text_en, item.text] if part.strip())
    if _is_non_work_cert_time_text(source_text):
        item.enrichment["time_type"] = "other"
        return
    item.enrichment["time_type"] = time_type
    normalized_text = ""
    if time_type == "period" and not _extract_range_dates(source_text) and _extract_duration_components(source_text) is not None:
        time_type = "duration"
        item.enrichment["time_type"] = "duration"
    if time_type in {"entry_date", "end_date", "other"}:
        normalized_text = _format_work_cert_date(_parse_work_cert_single_date(source_text))
    elif time_type == "academic_year":
        normalized_text = (item.text_zh or item.text_en or item.text).strip()
    elif time_type == "period":
        normalized_text = _format_date_range(source_text)
        if not normalized_text:
            duration_parts = _extract_duration_components(source_text)
            if duration_parts is not None:
                normalized_text = _format_duration(*duration_parts)
    else:
        duration_parts = _extract_duration_components(source_text)
        if duration_parts is not None:
            normalized_text = _format_duration(*duration_parts)
        if not normalized_text and time_type == "duration":
            normalized_text = _compute_duration_from_range(source_text)
    if normalized_text:
        item.text_zh = normalized_text


def _best_work_cert_field_text(item: FieldDetection | None) -> str:
    if item is None:
        return ""
    return (item.text_zh or item.text or item.text_en or "").strip()


def _is_precise_work_cert_day(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return bool(
        re.search(r"\d{4}年\d{1,2}月\d{1,2}日", s)
        or re.search(r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}", s)
        or re.search(r"\d{1,2}[.\-/]\d{1,2}[.\-/]\d{4}", s)
    )


def _compose_work_cert_summary(*, time_text: str, employee_name: str, employer_name: str, job_title: str) -> str:
    prefix = time_text.strip()
    body = f"{employee_name}在{employer_name}担任{job_title}".strip()
    if prefix and body:
        return f"{prefix}{body}"
    return prefix or body


def _work_cert_time_hints(extraction: ExtractionResult) -> str:
    parts: list[str] = []
    for item in extraction.items:
        if item.label.strip().lower() != "time information":
            continue
        time_type = str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower()
        if not time_type or time_type == "other":
            continue
        time_text = _best_work_cert_field_text(item)
        if time_text:
            parts.append(f"{time_type}={time_text}")
    return "；".join(parts)


def _prompt_work_cert_time(*, field_name: str, hints: str) -> str:
    prompt = f"请输入{field_name}（需精确到日）"
    if hints:
        prompt += f"[{hints}]"
    prompt += ": "
    try:
        return input(prompt).strip()
    except EOFError as e:
        raise RuntimeError("Work cert summary generation requires terminal input, but no stdin is available.") from e


def _attach_work_cert_summary(
    extraction: ExtractionResult,
    *,
    summary: str,
    entry_date: str,
    end_date: str,
) -> None:
    if not summary:
        return
    for item in extraction.items:
        if item.label.strip().lower() not in {"employee name", "employer", "job title", "time information"}:
            continue
        item.enrichment["work_cert_summary"] = summary
        item.enrichment["summary_entry_date"] = entry_date
        item.enrichment["summary_end_date"] = end_date


def _enrich_work_cert_summary_interactive(extraction: ExtractionResult) -> None:
    if extraction.document_type != "work_cert":
        return

    employee_item = next((it for it in extraction.items if it.label.strip().lower() == "employee name"), None)
    employer_item = next((it for it in extraction.items if it.label.strip().lower() == "employer"), None)
    job_title_item = next((it for it in extraction.items if it.label.strip().lower() == "job title"), None)
    time_items = [it for it in extraction.items if it.label.strip().lower() == "time information"]

    employee_name = _best_work_cert_field_text(employee_item)
    employer_name = _best_work_cert_field_text(employer_item)
    job_title = _best_work_cert_field_text(job_title_item)
    _review_work_cert_time_distribution_interactive(time_items)

    period_item = next((it for it in time_items if str((it.enrichment or {}).get("time_type", "")).strip().lower() == "period"), None)
    period_text = _best_work_cert_field_text(period_item)

    entry_item = next((it for it in time_items if str((it.enrichment or {}).get("time_type", "")).strip().lower() == "entry_date"), None)
    end_item = next((it for it in time_items if str((it.enrichment or {}).get("time_type", "")).strip().lower() == "end_date"), None)
    duration_item = next((it for it in time_items if str((it.enrichment or {}).get("time_type", "")).strip().lower() == "duration"), None)
    entry_date = _best_work_cert_field_text(entry_item)
    end_date = _best_work_cert_field_text(end_item)
    duration_text = _best_work_cert_field_text(duration_item)
    if not _is_precise_work_cert_day(entry_date):
        entry_date = ""
    if not _is_precise_work_cert_day(end_date):
        end_date = ""
    entry_date, end_date = _derive_work_cert_dates(
        entry_date=entry_date,
        end_date=end_date,
        duration_text=duration_text,
    )
    if period_text and (not entry_date or not end_date):
        period_parts = _extract_range_dates(period_text)
        if len(period_parts) >= 2:
            period_entry = _format_work_cert_date(period_parts[0])
            period_end = _format_work_cert_date(period_parts[1])
            if not entry_date and _is_precise_work_cert_day(period_entry):
                entry_date = period_entry
            if not end_date and _is_precise_work_cert_day(period_end):
                end_date = period_end

    hints = _work_cert_time_hints(extraction)
    if not entry_date:
        entry_date = _prompt_work_cert_time(field_name="入职时间", hints=hints)
    if not end_date:
        end_date = _prompt_work_cert_time(field_name="离职时间", hints=hints)

    summary_time = f"{entry_date}至{end_date}" if entry_date and end_date else period_text
    _attach_work_cert_summary(
        extraction,
        summary=_compose_work_cert_summary(
            time_text=summary_time,
            employee_name=employee_name,
            employer_name=employer_name,
            job_title=job_title,
        ),
        entry_date=entry_date,
        end_date=end_date,
    )


def _normalize_work_cert_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "work_cert":
        return

    single_value_labels = {"employee name", "employer", "job title"}
    multi_value_labels = {"time information"}
    unique_time_types = {"entry_date", "end_date", "duration", "period"}
    grouped: dict[str, list[FieldDetection]] = {}
    multi_value_items: list[FieldDetection] = []
    passthrough: list[FieldDetection] = []
    for item in extraction.items:
        label = item.label.strip().lower()
        if label in single_value_labels:
            grouped.setdefault(label, []).append(item)
        elif label in multi_value_labels:
            if _item_has_value(item):
                _normalize_work_cert_time_value(item)
                multi_value_items.append(item)
        else:
            passthrough.append(item)

    seen_unique_types: set[str] = set()
    for item in sorted(multi_value_items, key=lambda current: (current.page_index, *_item_sort_key(current))):
        time_type = _normalize_work_cert_time_type(str(item.enrichment.get("time_type", "") if item.enrichment else ""))
        if time_type in unique_time_types:
            if time_type in seen_unique_types:
                item.enrichment["time_type"] = "other"
            else:
                seen_unique_types.add(time_type)

    normalized_items: list[FieldDetection] = []
    for label in ("employee name", "employer", "job title"):
        candidates = grouped.get(label, [])
        if not candidates:
            continue
        candidates.sort(key=lambda item: item.page_index)
        selected = next((item for item in candidates if _item_has_value(item)), candidates[0])
        normalized_items.append(selected)

    multi_value_items.sort(key=lambda item: (item.page_index, *_item_sort_key(item)))
    extraction.items = normalized_items + multi_value_items + passthrough


def _project_time_items(extraction: ExtractionResult) -> list[FieldDetection]:
    return [item for item in extraction.items if item.label.strip().lower() == "time information"]


def _replace_or_append_project_date_item(
    extraction: ExtractionResult,
    *,
    label: str,
    text_value: str,
) -> None:
    existing = next((item for item in extraction.items if item.label.strip().lower() == label.strip().lower()), None)
    if existing is not None:
        existing.text = text_value
        existing.text_en = text_value
        existing.text_zh = text_value
        existing.kind = "floating"
        existing.bbox_norm = None
        return
    extraction.items.append(
        FieldDetection(
            label=label,
            text=text_value,
            text_en=text_value,
            text_zh=text_value,
            page_index=0,
            bbox_norm=None,
            kind="floating",
        )
    )


def _project_time_summary_text(items: list[FieldDetection]) -> str:
    for item in items:
        if item.label.strip().lower() in {"authors", "project name", "project source", "time information"}:
            return str(item.enrichment.get("project_time_summary", "") if item.enrichment else "").strip()
    return ""


def _project_time_source_text(item: FieldDetection) -> str:
    return " ".join(part.strip() for part in [item.text, item.text_en, item.text_zh] if part.strip())


def _project_end_date_priority(item: FieldDetection) -> int:
    text = _project_time_source_text(item).lower()
    accepted_patterns = [r"\baccepted\b", r"\baccepted on\b", r"\breceived and accepted\b", "接收", "录用", "接受"]
    revised_patterns = [r"\brevised\b", r"\bmodified\b", r"\bupdated\b", "修改", "修回", "修订"]
    published_patterns = [r"\bpublished\b", r"\bavailable online\b", r"\bonline published\b", r"\bpublication\b", "发表", "在线发表", "出版"]
    if any(re.search(pattern, text) for pattern in accepted_patterns):
        return 3
    if any(re.search(pattern, text) for pattern in revised_patterns):
        return 2
    if any(re.search(pattern, text) for pattern in published_patterns):
        return 1
    return 0


def _project_random_month_day(year: int) -> tuple[int, int]:
    seed = max(1, year * 17 + 23)
    month = seed % 12 + 1
    day = (seed * 7) % _days_in_month(year, month) + 1
    return month, day


def _complete_project_date(parts: tuple[int, int | None, int | None] | None) -> tuple[int, int, int] | None:
    if parts is None:
        return None
    year, month, day = parts
    if month is None:
        month, fallback_day = _project_random_month_day(year)
        day = fallback_day
    elif month < 1 or month > 12:
        return None

    max_day = _days_in_month(year, month)
    if day is None:
        _, fallback_day = _project_random_month_day(year)
        day = min(fallback_day, max_day)
    else:
        day = max(1, min(day, max_day))
    return year, month, day


def _project_end_candidate(item: FieldDetection) -> tuple[int, int, int] | None:
    source_text = _project_time_source_text(item)
    all_dates = _extract_range_dates(source_text)
    if all_dates:
        exact_dates = [parts for parts in all_dates if parts[1] is not None and parts[2] is not None]
        if exact_dates:
            return _complete_project_date(exact_dates[-1])
        month_dates = [parts for parts in all_dates if parts[1] is not None]
        if month_dates:
            return _complete_project_date(month_dates[-1])
        return _complete_project_date(all_dates[-1])
    parts = _parse_work_cert_single_date(source_text)
    if parts is not None:
        return _complete_project_date(parts)
    years = re.findall(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})(?!\d)", source_text)
    if years:
        return _complete_project_date((int(years[-1]), None, None))
    return None


def _should_blank_project_time_item(item: FieldDetection) -> bool:
    source_text = _project_time_source_text(item).lower()
    if not source_text:
        return False
    # Conference ordinals like "34th Conference" or "第34届会议" are not dates.
    if re.search(r"\b\d{1,3}(st|nd|rd|th)\b", source_text) and re.search(r"\bconference\b|neurips|icml|cvpr|eccv|aaai", source_text):
        return True
    if re.search(r"第\s*\d{1,3}\s*届", source_text) and re.search(r"会议|conference", source_text):
        return True
    return False


def _attach_project_time_summary(extraction: ExtractionResult, *, summary: str) -> None:
    if not summary:
        return
    for item in extraction.items:
        if item.label.strip().lower() not in {"authors", "project name", "project source", "time information"}:
            continue
        item.enrichment["project_time_summary"] = summary


def _resolve_project_kind_for_pdf(input_pdf: str | Path) -> str:
    return "paper_project"


def _attach_project_meta_for_pdf(extraction: ExtractionResult, *, input_pdf: str | Path, author_name: str | None = None) -> None:
    if extraction.document_type != "project":
        return
    extraction.meta["project_kind"] = _resolve_project_kind_for_pdf(input_pdf)
    if author_name:
        extraction.meta["author_name"] = author_name


def _attach_source_pdf_meta(extraction: ExtractionResult, *, input_pdf: str | Path) -> None:
    extraction.meta["source_pdf_path"] = str(Path(input_pdf).resolve())


def _project_source_split_clauses(text: str) -> list[str]:
    raw_parts = re.split(r"[;\n]+|(?<=[。；])", (text or "").strip())
    parts = [re.sub(r"\s+", " ", part).strip(" ;；,，。") for part in raw_parts]
    return [part for part in parts if part]


def _project_source_download_score(text: str) -> int:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not s:
        return 0
    patterns = [
        r"\bdownloaded by\b",
        r"\bdownloaded from\b",
        r"\bprovided by\b",
        r"\baccessed via\b",
        r"\bhosted by\b",
        r"\bsubscribed by\b",
        r"\bcopyright\b",
        r"\ball rights reserved\b",
        "下载",
        "馆藏",
        "数据库",
        "版权",
        "图书馆",
    ]
    return sum(1 for pattern in patterns if re.search(pattern, s))


def _project_source_funding_score(text: str) -> int:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not s:
        return 0
    patterns = [
        r"\backnowledg(e)?ments?\b",
        r"\bfunding\b",
        r"\bfunded by\b",
        r"\bsupported by\b",
        r"\bgrant\b",
        r"\bfinancial support\b",
        r"\bthis work was supported by\b",
        r"\bwe acknowledge support from\b",
        r"\bfoundation\b",
        "基金",
        "资助",
        "致谢",
        "支持",
    ]
    return sum(1 for pattern in patterns if re.search(pattern, s))


def _project_source_affiliation_score(text: str) -> int:
    s = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not s:
        return 0
    patterns = [
        r"\bdepartment of\b",
        r"\bschool of\b",
        r"\bcollege of\b",
        r"\buniversity\b",
        r"\binstitute\b",
        r"\blaboratory\b",
        r"\blab\b",
        r"\bcenter\b",
        r"\bcentre\b",
        "大学",
        "学院",
        "研究所",
        "实验室",
        "中心",
    ]
    return sum(1 for pattern in patterns if re.search(pattern, s))


def _normalize_project_source_text(text: str) -> str:
    clauses = _project_source_split_clauses(text)
    if not clauses:
        return ""
    funding_clauses = [
        clause
        for clause in clauses
        if _project_source_funding_score(clause) > 0 and _project_source_download_score(clause) == 0
    ]
    if funding_clauses:
        return "；".join(dict.fromkeys(funding_clauses))
    fallback_clauses = [clause for clause in clauses if _project_source_download_score(clause) == 0]
    if not fallback_clauses:
        return ""
    fallback_clauses.sort(key=lambda clause: (_project_source_affiliation_score(clause), len(clause)), reverse=True)
    best_score = _project_source_affiliation_score(fallback_clauses[0])
    if best_score > 0:
        picked = [clause for clause in fallback_clauses if _project_source_affiliation_score(clause) == best_score]
        return "；".join(dict.fromkeys(picked))
    return "；".join(dict.fromkeys(fallback_clauses))


def _normalize_project_source_item(item: FieldDetection) -> None:
    if item.label.strip().lower() != "project source":
        return
    item.text = _normalize_project_source_text(item.text)
    item.text_en = _normalize_project_source_text(item.text_en)
    item.text_zh = _normalize_project_source_text(item.text_zh)


def _project_source_author_tokens(extraction: ExtractionResult) -> set[str]:
    tokens: set[str] = set()
    author_name = str(extraction.meta.get("author_name", "")).strip()
    if author_name:
        tokens.add(re.sub(r"\s+", " ", author_name).strip().lower())
    for item in extraction.items:
        if item.label.strip().lower() != "authors":
            continue
        for value in (item.text, item.text_en, item.text_zh):
            normalized = re.sub(r"\s+", " ", (value or "").strip()).lower()
            if not normalized:
                continue
            tokens.add(normalized)
            tokens.update(part for part in re.split(r"[\s,/]+", normalized) if len(part) >= 2)
    return {token for token in tokens if token}


def _project_source_author_score(item: FieldDetection, extraction: ExtractionResult) -> int:
    combined = " ".join(part.strip() for part in (item.text, item.text_en, item.text_zh) if part.strip()).lower()
    author_tokens = _project_source_author_tokens(extraction)
    if author_tokens and any(token in combined for token in author_tokens):
        return 2
    for author_item in extraction.items:
        if author_item.label.strip().lower() == "authors" and author_item.page_index == item.page_index:
            return 1
    return 0


def _select_project_source_items(items: list[FieldDetection], extraction: ExtractionResult) -> list[FieldDetection]:
    normalized: list[FieldDetection] = []
    seen: set[tuple[str, str, str, int]] = set()
    for item in sorted(items, key=lambda current: (current.page_index, *_item_sort_key(current))):
        _normalize_project_source_item(item)
        if not _item_has_value(item):
            continue
        key = (
            re.sub(r"\s+", " ", item.text.strip().lower()),
            re.sub(r"\s+", " ", item.text_en.strip().lower()),
            re.sub(r"\s+", " ", item.text_zh.strip().lower()),
            item.page_index,
        )
        if key in seen:
            continue
        seen.add(key)
        normalized.append(item)
    if not normalized:
        return []
    normalized.sort(
        key=lambda item: (
            _project_source_funding_score(" ".join(part.strip() for part in (item.text, item.text_en, item.text_zh) if part.strip())),
            _project_source_author_score(item, extraction),
            _project_source_affiliation_score(" ".join(part.strip() for part in (item.text, item.text_en, item.text_zh) if part.strip())),
            len(" ".join(part.strip() for part in (item.text, item.text_en, item.text_zh) if part.strip())),
            -item.page_index,
        ),
        reverse=True,
    )
    return [normalized[0]]


def _derive_project_start_end(extraction: ExtractionResult) -> tuple[str, str]:
    time_items = _project_time_items(extraction)
    prioritized_end_items = sorted(
        time_items,
        key=lambda item: (
            _project_end_date_priority(item),
            1 if str(item.enrichment.get("time_type", "") if item.enrichment else "").strip().lower() == "end_date" else 0,
            -item.page_index,
        ),
        reverse=True,
    )
    for item in prioritized_end_items:
        end_candidate = _project_end_candidate(item)
        if end_candidate is None:
            continue
        try:
            end_obj = date(*end_candidate)
        except ValueError:
            continue
        start_obj = _shift_date_by_duration(end_obj, (0, 3, 0), direction=-1)
        return _format_work_cert_date((start_obj.year, start_obj.month, start_obj.day)), _format_work_cert_date(
            (end_obj.year, end_obj.month, end_obj.day)
        )
    return "", ""


def _normalize_project_extraction(extraction: ExtractionResult) -> None:
    if extraction.document_type != "project":
        return

    single_value_labels = {"authors", "project name"}
    unique_time_types = {"end_date"}
    grouped: dict[str, list[FieldDetection]] = {}
    project_source_candidates: list[FieldDetection] = []
    multi_value_items: list[FieldDetection] = []
    passthrough: list[FieldDetection] = []
    for item in extraction.items:
        label = item.label.strip().lower()
        if label in {"start date", "end date"}:
            continue
        if label in single_value_labels:
            grouped.setdefault(label, []).append(item)
        elif label == "project source":
            if _item_has_value(item):
                project_source_candidates.append(item)
        elif label == "time information":
            if _item_has_value(item):
                if _should_blank_project_time_item(item):
                    item.text = ""
                    item.text_en = ""
                    item.text_zh = ""
                    item.enrichment["time_type"] = "other"
                    continue
                _normalize_work_cert_time_value(item)
                multi_value_items.append(item)
        else:
            passthrough.append(item)

    seen_unique_types: set[str] = set()
    for item in sorted(multi_value_items, key=lambda current: (current.page_index, *_item_sort_key(current))):
        time_type = "end_date" if _project_end_date_priority(item) > 0 else "other"
        item.enrichment["time_type"] = time_type
        if time_type in unique_time_types:
            if time_type in seen_unique_types:
                item.enrichment["time_type"] = "other"
            else:
                seen_unique_types.add(time_type)

    normalized_items: list[FieldDetection] = []
    for label in ("authors", "project name"):
        candidates = grouped.get(label, [])
        if not candidates:
            continue
        candidates.sort(key=lambda item: item.page_index)
        selected = next((item for item in candidates if _item_has_value(item)), candidates[0])
        normalized_items.append(selected)

    multi_value_items.sort(key=lambda item: (item.page_index, *_item_sort_key(item)))
    extraction.items = normalized_items + _select_project_source_items(project_source_candidates, extraction) + multi_value_items + passthrough

    start_date, end_date = _derive_project_start_end(extraction)
    _replace_or_append_project_date_item(extraction, label="Start Date", text_value=start_date)
    _replace_or_append_project_date_item(extraction, label="End Date", text_value=end_date)
    if start_date and end_date:
        _attach_project_time_summary(extraction, summary=f"{start_date}至{end_date}")


def _normalize_extraction(extraction: ExtractionResult) -> None:
    _normalize_degree_extraction(extraction)
    _normalize_award_extraction(extraction)
    _normalize_patent_extraction(extraction)
    _normalize_passport_extraction(extraction)
    _normalize_work_cert_extraction(extraction)
    _normalize_project_extraction(extraction)


def _parse_boxnorm(raw: Any) -> BoxNorm | None:
    try:
        if isinstance(raw, dict):
            return BoxNorm(float(raw["x0"]), float(raw["y0"]), float(raw["x1"]), float(raw["y1"]))
        if isinstance(raw, list) and len(raw) == 4:
            return BoxNorm(float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
    except (KeyError, TypeError, ValueError):
        return None
    return None


def _missing_extraction_items(extraction: ExtractionResult) -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    for item in extraction.items:
        if item.kind in {"floating", "obstacle"}:
            continue
        text = (item.text_zh or item.text or item.text_en or "").strip()
        reasons: list[str] = []
        if not text:
            reasons.append("missing_text")
        if item.bbox_norm is None:
            reasons.append("missing_bbox")
        if reasons:
            missing.append({"label": item.label, "reason": ",".join(reasons)})
    return missing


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


def _is_generated_annotated_pdf_name(name: str) -> bool:
    n = name.lower()
    return n.endswith(".boxed.pdf") or name.endswith(f"{ANNOTATED_SUFFIX_DEFAULT}.pdf")


def _build_prompt(*, pipe_cfg: dict[str, Any], author_name: str | None, input_pdf: str | None = None) -> str:
    return get_task(str(pipe_cfg.get("document_type", "journal"))).build_prompt(
        pipe_cfg=pipe_cfg,
        author_name=author_name,
        input_pdf=input_pdf,
    )


def _build_realtime_provider(
    *,
    app_cfg: dict[str, Any],
    use_mock: bool,
    pipe_cfg: dict[str, Any] | None = None,
) -> ExtractorProvider:
    if use_mock:
        return MockProvider()
    llm_cfg = dict(app_cfg["llm"])
    if pipe_cfg is not None:
        llm_cfg.update(dict(pipe_cfg.get("llm", {}) or {}))
    provider_name = str(llm_cfg.get("provider", "openai_compatible")).strip().lower()
    if provider_name in ("openai_compatible", "qwen"):
        return OpenAICompatibleProvider(
            api_key_env=str(llm_cfg["api_key_env"]),
            model=str(llm_cfg["model"]),
            base_url=str(llm_cfg["base_url"]),
            temperature=float(llm_cfg.get("temperature", 0.1)),
            max_retries=int(llm_cfg.get("max_retries", 3)),
            timeout_seconds=int(llm_cfg.get("timeout_seconds", 120)),
            page_concurrency=int((pipe_cfg or {}).get("render", {}).get("page_concurrency", 1)),
        )
    if provider_name == "mock":
        return MockProvider()
    raise ValueError(f"Unsupported llm.provider: {provider_name}. Use openai_compatible, qwen, or mock.")


def _build_batch_provider(*, app_cfg: dict[str, Any]) -> OpenAICompatibleBatchProvider:
    llm_cfg = app_cfg["llm"]
    provider_name = str(llm_cfg.get("provider", "openai_compatible")).strip().lower()
    if provider_name not in ("openai_compatible", "qwen"):
        raise ValueError("Batch mode currently supports only openai_compatible/qwen provider.")
    batch_cfg = app_cfg.get("batch", {})
    return OpenAICompatibleBatchProvider(
        api_key_env=str(llm_cfg["api_key_env"]),
        model=str(llm_cfg["model"]),
        base_url=str(llm_cfg["base_url"]),
        temperature=float(llm_cfg.get("temperature", 0.1)),
        timeout_seconds=int(llm_cfg.get("timeout_seconds", 120)),
        completion_window=str(batch_cfg.get("completion_window", "24h")),
        poll_interval_seconds=int(batch_cfg.get("poll_interval_seconds", 10)),
    )


def _render_first_pages(*, pdf_files: list[Path], app_cfg: dict[str, Any], pipe_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    render_cfg = dict(app_cfg["render"])
    if pipe_cfg is not None:
        render_cfg.update(dict(pipe_cfg.get("render", {}) or {}))
    dpi = _resolve_render_dpi(app_cfg=app_cfg, pipe_cfg=pipe_cfg)
    max_pages = int(render_cfg.get("max_pages", 1))
    if max_pages == 0:
        raise ValueError("render.max_pages must be >= 1")

    page_map: dict[str, Any] = {}
    for pdf in pdf_files:
        pages = render_pages_to_base64(pdf, dpi=dpi, max_pages=max_pages)
        if pages:
            page_map[str(pdf)] = pages[0]
    return page_map


def _render_selected_pages(*, pdf_files: list[Path], app_cfg: dict[str, Any], pipe_cfg: dict[str, Any] | None = None) -> dict[str, list[Any]]:
    render_cfg = dict(app_cfg["render"])
    if pipe_cfg is not None:
        render_cfg.update(dict(pipe_cfg.get("render", {}) or {}))
    dpi = _resolve_render_dpi(app_cfg=app_cfg, pipe_cfg=pipe_cfg)
    max_pages = int(render_cfg.get("max_pages", 1))
    if max_pages == 0:
        raise ValueError("render.max_pages must be >= 1")

    page_map: dict[str, list[Any]] = {}
    for pdf in pdf_files:
        pages = render_pages_to_base64(pdf, dpi=dpi, max_pages=max_pages)
        if pages:
            page_map[str(pdf)] = pages
    return page_map


def _resolve_render_flags(pipe_cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    render_cfg = dict(pipe_cfg.get("render", {}) or {})
    layout_cfg = dict(pipe_cfg.get("layout", {}) or {})
    arrow_cfg = dict(pipe_cfg.get("arrow", {}) or {})
    layout_cfg["__draw_callouts__"] = bool(render_cfg.get("draw_callouts", True))
    arrow_cfg["__draw_arrows__"] = bool(render_cfg.get("draw_arrows", True))
    return layout_cfg, arrow_cfg


def _write_outputs_for_file(
    *,
    input_pdf: Path,
    extraction: Any,
    output_pdf: Path,
    output_json: Path,
    app_cfg: dict[str, Any],
    text_style: dict[str, Any] | None = None,
    layout_cfg: dict[str, Any] | None = None,
    arrow_cfg: dict[str, Any] | None = None,
    callout_text_builder: Callable[[FieldDetection], str] | None = None,
) -> dict[str, Any]:
    out_cfg = app_cfg["output"]
    color = tuple(float(x) for x in out_cfg["box_color"])
    if len(color) != 3:
        raise ValueError("output.box_color must have exactly 3 numeric values")
    _, report = draw_boxes_on_pdf(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        extraction=extraction,
        box_color=(color[0], color[1], color[2]),
        box_width=float(out_cfg["box_width"]),
        text_style=text_style,
        layout_cfg=layout_cfg,
        arrow_cfg=arrow_cfg,
        callout_text_builder=callout_text_builder,
        draw_callouts=bool((layout_cfg or {}).get("__draw_callouts__", True)),
        draw_arrows=bool((arrow_cfg or {}).get("__draw_arrows__", True)),
    )
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _extraction_from_dict(data: dict[str, Any]) -> ExtractionResult:
    items: list[FieldDetection] = []
    for it in data.get("items", []):
        bbox = _parse_boxnorm(it.get("bbox_norm"))
        items.append(
            FieldDetection(
                label=str(it.get("label", "")),
                text=str(it.get("text", "")),
                text_en=str(it.get("text_en", "")),
                page_index=int(it.get("page_index", 0)),
                bbox_norm=bbox,
                text_zh=str(it.get("text_zh", "")),
                kind=str(it.get("kind", "target") or "target"),
                enrichment=dict(it.get("enrichment", {}) or {}),
                layout=dict(it.get("layout", {}) or {}),
            )
        )
    return ExtractionResult(
        document_type=str(data.get("document_type", "journal")),
        items=items,
        meta=dict(data.get("meta", {}) or {}),
    )


def run_journal_extract_only(
    *,
    input_pdf: str | Path,
    output_json: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    input_pdf = Path(input_pdf)
    output_json = Path(output_json)
    prompt = _build_prompt(pipe_cfg=pipe_cfg, author_name=author_name, input_pdf=str(input_pdf))

    print(f"[1/2] Extract start: {input_pdf}")
    pages = _render_selected_pages(pdf_files=[input_pdf], app_cfg=app_cfg, pipe_cfg=pipe_cfg)[str(input_pdf)]
    provider = _build_realtime_provider(app_cfg=app_cfg, use_mock=use_mock, pipe_cfg=pipe_cfg)
    extraction = provider.extract(
        page_images=pages,
        document_type=str(pipe_cfg["document_type"]),
        prompt=prompt,
    )
    _attach_source_pdf_meta(extraction, input_pdf=input_pdf)
    _attach_project_meta_for_pdf(extraction, input_pdf=input_pdf, author_name=author_name)
    _normalize_extraction(extraction)
    _enrich_work_cert_summary_interactive(extraction)
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[2/2] Extract done: {output_json}")
    return extraction.to_dict()


def run_journal_render_only(
    *,
    input_pdf: str | Path,
    extraction_json: str | Path,
    output_pdf: str | Path,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    task = get_task(str(pipe_cfg.get("document_type", "journal")))
    input_pdf = Path(input_pdf)
    extraction_json = Path(extraction_json)
    output_pdf = Path(output_pdf)

    extraction = _extraction_from_dict(json.loads(extraction_json.read_text(encoding="utf-8")))
    _attach_source_pdf_meta(extraction, input_pdf=input_pdf)
    _normalize_extraction(extraction)
    layout_cfg, arrow_cfg = _resolve_render_flags(pipe_cfg)
    out_cfg = app_cfg["output"]
    color = tuple(float(x) for x in out_cfg["box_color"])
    if len(color) != 3:
        raise ValueError("output.box_color must have exactly 3 numeric values")
    _, report = draw_boxes_on_pdf(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        extraction=extraction,
        box_color=(color[0], color[1], color[2]),
        box_width=float(out_cfg["box_width"]),
        text_style=dict(pipe_cfg.get("text_box_style", {}) or {}),
        layout_cfg=layout_cfg,
        arrow_cfg=arrow_cfg,
        callout_text_builder=task.build_callout_text,
        draw_callouts=bool(layout_cfg.get("__draw_callouts__", True)),
        draw_arrows=bool(arrow_cfg.get("__draw_arrows__", True)),
    )
    extraction_json.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    if report.get("missing_callouts"):
        print(f"[render] missing callouts: {len(report['missing_callouts'])}")
    print(f"[render] Done: {output_pdf}")
    return {"output_pdf": str(output_pdf), "items": len(extraction.items), "report": report}


def run_journal_pipeline(
    *,
    input_pdf: str | Path,
    output_pdf: str | Path,
    output_json: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    task = get_task(str(pipe_cfg.get("document_type", "journal")))
    input_pdf = Path(input_pdf)
    output_pdf = Path(output_pdf)
    output_json = Path(output_json)
    prompt = _build_prompt(pipe_cfg=pipe_cfg, author_name=author_name, input_pdf=str(input_pdf))

    print(f"[1/4] Start PDF: {input_pdf}")
    pages = _render_selected_pages(pdf_files=[input_pdf], app_cfg=app_cfg, pipe_cfg=pipe_cfg)[str(input_pdf)]
    print("[2/4] Render done, calling model")
    provider = _build_realtime_provider(app_cfg=app_cfg, use_mock=use_mock, pipe_cfg=pipe_cfg)
    extraction = provider.extract(
        page_images=pages,
        document_type=str(pipe_cfg["document_type"]),
        prompt=prompt,
    )
    _attach_source_pdf_meta(extraction, input_pdf=input_pdf)
    _attach_project_meta_for_pdf(extraction, input_pdf=input_pdf, author_name=author_name)
    _normalize_extraction(extraction)
    _enrich_work_cert_summary_interactive(extraction)
    print(f"[3/4] Model done, drawing boxes (items: {len(extraction.items)})")
    layout_cfg, arrow_cfg = _resolve_render_flags(pipe_cfg)
    _write_outputs_for_file(
        input_pdf=input_pdf,
        extraction=extraction,
        output_pdf=output_pdf,
        output_json=output_json,
        app_cfg=app_cfg,
        text_style=dict(pipe_cfg.get("text_box_style", {}) or {}),
        layout_cfg=layout_cfg,
        arrow_cfg=arrow_cfg,
        callout_text_builder=task.build_callout_text,
    )
    print(f"[4/4] Done: {output_pdf} | {output_json}")
    return extraction.to_dict()


def run_journal_folder_realtime(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    document_type = str(pipe_cfg.get("document_type", "journal")).strip().lower()
    task = get_task(str(pipe_cfg.get("document_type", "journal")))
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    pdf_files = sorted(p for p in input_dir.glob("*.pdf") if not _is_generated_annotated_pdf_name(p.name))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found in folder: {input_dir}")

    provider = _build_realtime_provider(app_cfg=app_cfg, use_mock=use_mock, pipe_cfg=pipe_cfg)
    page_map = _render_selected_pages(pdf_files=pdf_files, app_cfg=app_cfg, pipe_cfg=pipe_cfg)
    layout_cfg, arrow_cfg = _resolve_render_flags(pipe_cfg)
    done = 0
    failed = 0
    missing_summary: list[dict[str, Any]] = []

    print(f"[1/4] Start folder realtime: {input_dir} (count={len(pdf_files)})")
    print("[2/4] Render done, calling model one by one")
    for idx, pdf in enumerate(pdf_files, start=1):
        pages = page_map.get(str(pdf))
        if not pages:
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> render result missing")
            continue
        try:
            prompt = _build_prompt(pipe_cfg=pipe_cfg, author_name=author_name, input_pdf=str(pdf))
            if document_type == "work_cert":
                print(f"[file {idx}/{len(pdf_files)}] Start {pdf.name}")
                print(f"[file {idx}/{len(pdf_files)}] Checkpoint: calling model")
            extraction = provider.extract(
                page_images=pages,
                document_type=str(pipe_cfg["document_type"]),
                prompt=prompt,
            )
            _attach_source_pdf_meta(extraction, input_pdf=pdf)
            _attach_project_meta_for_pdf(extraction, input_pdf=pdf, author_name=author_name)
            if document_type == "work_cert":
                print(f"[file {idx}/{len(pdf_files)}] Checkpoint: model done (items={len(extraction.items)})")
            _normalize_extraction(extraction)
            _enrich_work_cert_summary_interactive(extraction)
            if document_type == "work_cert":
                print(f"[file {idx}/{len(pdf_files)}] Checkpoint: summary done")
            report = _write_outputs_for_file(
                input_pdf=pdf,
                extraction=extraction,
                output_pdf=annotated_dir / f"{pdf.stem}（已标注）.pdf",
                output_json=output_dir / f"{pdf.stem}.extraction.json",
                app_cfg=app_cfg,
                text_style=dict(pipe_cfg.get("text_box_style", {}) or {}),
                layout_cfg=layout_cfg,
                arrow_cfg=arrow_cfg,
                callout_text_builder=task.build_callout_text,
            )
            if document_type == "work_cert":
                print(f"[file {idx}/{len(pdf_files)}] Checkpoint: drawing done")
            miss = report.get("missing_callouts", [])
            miss_arrows = report.get("missing_arrows", [])
            if miss or miss_arrows:
                entry: dict[str, Any] = {"pdf": pdf.name}
                if miss:
                    entry["missing_callouts"] = miss
                if miss_arrows:
                    entry["missing_arrows"] = miss_arrows
                missing_summary.append(entry)
                print(f"[file {idx}/{len(pdf_files)}] WARN {pdf.name} -> missing_callouts={len(miss)} missing_arrows={len(miss_arrows)}")
            done += 1
            print(f"[file {idx}/{len(pdf_files)}] OK   {pdf.name} -> items={len(extraction.items)}")
        except Exception as e:
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> {e}")

    workspace_dir = output_dir / "_workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    report_path = workspace_dir / "missing_report.realtime.json"
    report_path.write_text(json.dumps(missing_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[3/4] Missing report written: {report_path} (items={len(missing_summary)})")
    print(f"[4/4] Outputs written in: {output_dir}")
    return {"mode": "realtime", "total": len(pdf_files), "done": done, "failed": failed, "output_dir": str(output_dir)}


def run_journal_folder_extract_realtime(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_files = sorted(p for p in input_dir.glob("*.pdf") if not _is_generated_annotated_pdf_name(p.name))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found in folder: {input_dir}")

    provider = _build_realtime_provider(app_cfg=app_cfg, use_mock=use_mock, pipe_cfg=pipe_cfg)
    page_map = _render_selected_pages(pdf_files=pdf_files, app_cfg=app_cfg, pipe_cfg=pipe_cfg)
    done = 0
    failed = 0
    missing_summary: list[dict[str, Any]] = []

    print(f"[1/2] Start folder extract: {input_dir} (count={len(pdf_files)})")
    print(
        f"[extract cfg] model={str((app_cfg.get('llm', {}) or {}).get('model', ''))} "
        f"dpi={_resolve_render_dpi(app_cfg=app_cfg, pipe_cfg=pipe_cfg)} "
        f"timeout={int((app_cfg.get('llm', {}) or {}).get('timeout_seconds', 120))}s"
    )
    for idx, pdf in enumerate(pdf_files, start=1):
        pages = page_map.get(str(pdf))
        if not pages:
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> render result missing")
            continue
        try:
            print(f"[file {idx}/{len(pdf_files)}] Start {pdf.name}")
            prompt = _build_prompt(pipe_cfg=pipe_cfg, author_name=author_name, input_pdf=str(pdf))
            print(f"[file {idx}/{len(pdf_files)}] Checkpoint: calling model")
            extraction = provider.extract(
                page_images=pages,
                document_type=str(pipe_cfg["document_type"]),
                prompt=prompt,
            )
            print(f"[file {idx}/{len(pdf_files)}] Checkpoint: model done (items={len(extraction.items)})")
            _attach_source_pdf_meta(extraction, input_pdf=pdf)
            _attach_project_meta_for_pdf(extraction, input_pdf=pdf, author_name=author_name)
            _normalize_extraction(extraction)
            _enrich_work_cert_summary_interactive(extraction)
            if str(pipe_cfg.get("document_type", "")).strip().lower() == "degree":
                print(f"[file {idx}/{len(pdf_files)}] Checkpoint: waiting for enrichment input if needed")
            out_json = output_dir / f"{pdf.stem}.extraction.json"
            out_json.write_text(json.dumps(extraction.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            missing_items = _missing_extraction_items(extraction)
            if missing_items:
                missing_summary.append({"pdf": pdf.name, "missing_fields": missing_items})
                print(f"[file {idx}/{len(pdf_files)}] WARN {pdf.name} -> missing_fields={len(missing_items)}")
            done += 1
            print(f"[file {idx}/{len(pdf_files)}] OK   {pdf.name} -> {out_json.name}")
        except Exception as e:
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> {e}")

    if done > 0 and str(pipe_cfg.get("document_type", "journal")).strip().lower() in {"journal", "conference", "degree"}:
        print()
        print("[enrich] JSON extraction completed. Start interactive enrichment...")
        enrich_stats = enrich_extraction_jsons_interactive(output_dir, app_cfg)
        print(f"[enrich] Completed. files={enrich_stats['files']} updated={enrich_stats['updated']}")

    workspace_dir = output_dir / "_workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    report_path = workspace_dir / "missing_report.extract.json"
    report_path.write_text(json.dumps(missing_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[2/2] Missing report written: {report_path} (items={len(missing_summary)})")
    print(f"[2/2] Extract outputs written in: {output_dir} (done={done}, failed={failed})")
    return {"mode": "extract", "total": len(pdf_files), "done": done, "failed": failed, "output_dir": str(output_dir)}


def run_journal_folder_render(
    *,
    input_dir: str | Path,
    json_dir: str | Path,
    output_dir: str | Path,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    input_dir = Path(input_dir)
    json_dir = Path(json_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    pdf_files = sorted(p for p in input_dir.glob("*.pdf") if not _is_generated_annotated_pdf_name(p.name))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found in folder: {input_dir}")

    done = 0
    failed = 0
    missing_summary: list[dict[str, Any]] = []
    print(f"[1/2] Start folder render: {input_dir} (count={len(pdf_files)})")
    for idx, pdf in enumerate(pdf_files, start=1):
        json_path = json_dir / f"{pdf.stem}.extraction.json"
        if not json_path.exists():
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> missing json {json_path.name}")
            continue
        try:
            out_pdf = annotated_dir / f"{pdf.stem}（已标注）.pdf"
            summary = run_journal_render_only(
                input_pdf=pdf,
                extraction_json=json_path,
                output_pdf=out_pdf,
                app_config_path=app_config_path,
                pipeline_config_path=pipeline_config_path,
            )
            report = summary.get("report", {})
            miss = report.get("missing_callouts", [])
            miss_arrows = report.get("missing_arrows", [])
            if miss or miss_arrows:
                entry: dict[str, Any] = {"pdf": pdf.name}
                if miss:
                    entry["missing_callouts"] = miss
                if miss_arrows:
                    entry["missing_arrows"] = miss_arrows
                missing_summary.append(entry)
                print(f"[file {idx}/{len(pdf_files)}] WARN {pdf.name} -> missing_callouts={len(miss)} missing_arrows={len(miss_arrows)}")
            done += 1
            print(f"[file {idx}/{len(pdf_files)}] OK   {pdf.name} -> {out_pdf.name}")
        except Exception as e:
            failed += 1
            print(f"[file {idx}/{len(pdf_files)}] FAIL {pdf.name} -> {e}")

    workspace_dir = output_dir / "_workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    report_path = workspace_dir / "missing_report.render.json"
    report_path.write_text(json.dumps(missing_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[2/2] Missing report written: {report_path} (items={len(missing_summary)})")
    print(f"[2/2] Render outputs written in: {output_dir} (done={done}, failed={failed})")
    return {"mode": "render", "total": len(pdf_files), "done": done, "failed": failed, "output_dir": str(output_dir)}


def run_journal_folder_batch(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
) -> dict[str, Any]:
    app_cfg = load_yaml(app_config_path)
    pipe_cfg = load_yaml(pipeline_config_path)
    task = get_task(str(pipe_cfg.get("document_type", "journal")))
    prompt = _build_prompt(pipe_cfg=pipe_cfg, author_name=author_name)
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    annotated_dir = _resolve_annotated_dir(output_dir=output_dir, input_dir=input_dir, app_cfg=app_cfg)
    workspace_dir = output_dir / "_batch_workspace"
    pdf_files = sorted(p for p in input_dir.glob("*.pdf") if not _is_generated_annotated_pdf_name(p.name))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found in folder: {input_dir}")

    print(f"[1/4] Start folder batch: {input_dir} (count={len(pdf_files)})")
    rendered = _render_first_pages(pdf_files=pdf_files, app_cfg=app_cfg, pipe_cfg=pipe_cfg)
    page_map: dict[str, Any] = {}
    source_name_map: dict[str, str] = {}
    id_to_pdf: dict[str, Path] = {}
    for idx, pdf in enumerate(pdf_files):
        page = rendered.get(str(pdf))
        if page is None:
            continue
        custom_id = f"{idx:04d}_{pdf.stem}"
        page_map[custom_id] = page
        source_name_map[custom_id] = pdf.stem
        id_to_pdf[custom_id] = pdf

    print("[2/4] Render done, submitting batch")
    extraction_map = _build_batch_provider(app_cfg=app_cfg).extract_many(
        requests=page_map,
        source_names=source_name_map,
        document_type=str(pipe_cfg["document_type"]),
        prompt=prompt,
        workspace_dir=workspace_dir,
    )
    print("[3/4] Batch completed, drawing outputs")

    done = 0
    for custom_id, extraction in extraction_map.items():
        pdf = id_to_pdf.get(custom_id)
        if pdf is None or extraction is None:
            continue
        _attach_source_pdf_meta(extraction, input_pdf=pdf)
        _normalize_extraction(extraction)
        _write_outputs_for_file(
            input_pdf=pdf,
            extraction=extraction,
            output_pdf=annotated_dir / f"{pdf.stem}（已标注）.pdf",
            output_json=output_dir / f"{pdf.stem}.extraction.json",
            app_cfg=app_cfg,
            text_style=dict(pipe_cfg.get("text_box_style", {}) or {}),
            layout_cfg=dict(pipe_cfg.get("layout", {}) or {}),
            arrow_cfg=dict(pipe_cfg.get("arrow", {}) or {}),
            callout_text_builder=task.build_callout_text,
        )
        done += 1

    print(f"[4/4] Outputs written in: {output_dir} (done={done})")
    return {"mode": "batch", "total": len(pdf_files), "done": done, "output_dir": str(output_dir)}


def run_journal_folder_end_to_end(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    use_mock: bool,
    ncs_config_path: str | Path | None = None,
) -> dict[str, Any]:
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    document_type = str(load_yaml(pipeline_config_path).get("document_type", "journal")).strip().lower()

    print("[e2e 1/3] Extract stage start")
    s1 = run_journal_folder_extract_realtime(
        input_dir=input_dir,
        output_dir=output_dir,
        author_name=author_name,
        app_config_path=app_config_path,
        pipeline_config_path=pipeline_config_path,
        use_mock=use_mock,
    )
    print(f"[e2e 1/3] Extract stage done: done={s1.get('done', 0)} failed={s1.get('failed', 0)}")

    print("[e2e 2/3] Render stage start")
    s2 = run_journal_folder_render(
        input_dir=input_dir,
        json_dir=output_dir,
        output_dir=output_dir,
        app_config_path=app_config_path,
        pipeline_config_path=pipeline_config_path,
    )
    print(f"[e2e 2/3] Render stage done: done={s2.get('done', 0)} failed={s2.get('failed', 0)}")

    if document_type in ("degree", "passport"):
        print(f"[e2e 3/3] {document_type.capitalize()} task has no sort stage; pipeline finished after render")
        return {
            "mode": "end_to_end",
            "total": int(s2.get("total", 0)),
            "done": int(s2.get("done", 0)),
            "output_dir": str(output_dir),
            "final_pdf": "",
        }
    if document_type == "award":
        print("[e2e 3/3] Award finalize stage start")
        s3 = run_award_folder_finalize(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
        )
        print(f"[e2e 3/3] Award finalize stage done: merged={s3.get('merged_pdf', '')}")
        return {
            "mode": "end_to_end",
            "total": int(s3.get("total", 0)),
            "done": int(s3.get("done", 0)),
            "output_dir": str(output_dir),
            "final_pdf": str(Path(s3.get("merged_pdf", ""))),
        }
    if document_type == "patent":
        print("[e2e 3/3] Patent finalize stage start")
        s3 = run_patent_folder_finalize(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
        )
        print(f"[e2e 3/3] Patent finalize stage done: merged={s3.get('merged_pdf', '')}")
        return {
            "mode": "end_to_end",
            "total": int(s3.get("total", 0)),
            "done": int(s3.get("done", 0)),
            "output_dir": str(output_dir),
            "final_pdf": str(Path(s3.get("merged_pdf", ""))),
        }

    print("[e2e 3/3] Sort stage start")
    if document_type == "conference":
        s3 = run_conference_folder_sort(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
            ccf_config_path=ncs_config_path,
        )
    elif document_type == "project":
        s3 = run_project_folder_sort(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
        )
    elif document_type == "work_cert":
        s3 = run_work_cert_folder_sort(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
        )
    else:
        s3 = run_journal_folder_sort(
            input_dir=input_dir,
            json_dir=output_dir,
            output_dir=output_dir,
            app_config_path=app_config_path,
            ncs_config_path=ncs_config_path,
        )
    print(f"[e2e 3/3] Sort stage done: copied={s3.get('copied', 0)}")
    return {
        "mode": "end_to_end",
        "total": int(s3.get("total", 0)),
        "done": int(s3.get("done", 0)),
        "output_dir": str(output_dir),
        "final_pdf": str(Path(s3.get("merged_pdf", ""))) if s3.get("merged_pdf", "") else "",
    }


def run_project_folder_e2e(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    author_name: str | None,
    app_config_path: str | Path,
    pipeline_config_path: str | Path,
    router_config_path: str | Path,
    use_mock: bool,
) -> dict[str, Any]:
    from .project_router import route_project_folder

    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    routed_root = input_dir.parent

    print("[project e2e 1/4] Route stage start")
    route_summary = route_project_folder(
        input_dir=input_dir,
        output_dir=routed_root,
        app_config_path=app_config_path,
        router_config_path=router_config_path,
        use_mock=use_mock,
    )
    routed_dir = routed_root / f"{input_dir.name}（已分流）"
    print(f"[project e2e 1/4] Route stage done: done={route_summary.get('done', 0)} failed={route_summary.get('failed', 0)}")

    print("[project e2e 2/4] Extract+render+sort start")
    summary = run_journal_folder_end_to_end(
        input_dir=routed_dir,
        output_dir=output_dir,
        author_name=author_name,
        app_config_path=app_config_path,
        pipeline_config_path=pipeline_config_path,
        use_mock=use_mock,
    )
    print("[project e2e 2/4] Extract+render+sort done")
    return {
        "mode": "project_e2e",
        "total": int(summary.get("total", 0)),
        "done": int(summary.get("done", 0)),
        "output_dir": str(output_dir),
        "routed_dir": str(routed_dir),
        "final_pdf": str(summary.get("final_pdf", "")),
    }
