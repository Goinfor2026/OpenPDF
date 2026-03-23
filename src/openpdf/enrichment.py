from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from .io.pdf_io import page_count
from openai import OpenAI

from .tasks import get_task


JsonDict = dict[str, Any]


def find_item_by_label(items: list[JsonDict], label: str) -> JsonDict | None:
    for it in items:
        if str(it.get("label", "")).strip().lower() == label.strip().lower():
            return it
    return None


def _degree_level_from_item(item: JsonDict | None) -> str:
    if item is None:
        return ""
    parts = [
        str(item.get("text", "")).strip(),
        str(item.get("text_en", "")).strip(),
        str(item.get("text_zh", "")).strip(),
    ]
    merged = " ".join(x for x in parts if x).lower()
    if any(token in merged for token in ("博士", "doctor", "phd")):
        return "博士"
    if any(token in merged for token in ("硕士", "master")):
        return "硕士"
    if any(token in merged for token in ("本科", "学士", "bachelor")):
        return "本科"
    return ""


def _compose_degree_summary(*, enrollment_time: str, graduation_time: str, graduate_name: str, degree_level: str, university_name: str, major_name: str) -> str:
    prefix = ""
    if enrollment_time and graduation_time:
        prefix = f"{enrollment_time}-{graduation_time}"
    elif graduation_time:
        prefix = graduation_time
    elif enrollment_time:
        prefix = enrollment_time

    body = f"{graduate_name}{degree_level}毕业于{university_name}".strip()
    if major_name:
        body += f"{major_name}专业"
    return "，".join(part for part in (prefix, body) if part)


def _compose_work_cert_summary(*, time_text: str, employee_name: str, employer_name: str, job_title: str) -> str:
    prefix = time_text.strip()
    body = f"{employee_name}在{employer_name}担任{job_title}".strip()
    if prefix and body:
        return f"{prefix}，{body}"
    return prefix or body


def _is_precise_day_text(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return bool(
        re.search(r"\d{4}年\d{1,2}月\d{1,2}日", s)
        or re.search(r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}", s)
        or re.search(r"\d{1,2}[.\-/]\d{1,2}[.\-/]\d{4}", s)
    )


def _best_work_cert_text(item: JsonDict | None) -> str:
    if item is None:
        return ""
    return str(item.get("text_zh") or item.get("text") or item.get("text_en") or "").strip()


def _collect_work_cert_time_items(items: list[JsonDict]) -> list[JsonDict]:
    out: list[JsonDict] = []
    for item in items:
        if str(item.get("label", "")).strip().lower() != "time information":
            continue
        time_type = str((item.get("enrichment", {}) or {}).get("time_type", "")).strip().lower()
        if time_type == "other":
            continue
        out.append(item)
    return out


def _format_work_cert_time_hints(time_items: list[JsonDict]) -> str:
    parts: list[str] = []
    for item in time_items:
        time_type = str((item.get("enrichment", {}) or {}).get("time_type", "")).strip()
        time_text = _best_work_cert_text(item)
        if time_type and time_text:
            parts.append(f"{time_type}={time_text}")
    return "；".join(parts)


def enrich_extraction_jsons_interactive(output_dir: str | Path, app_cfg: dict[str, Any]) -> dict[str, int]:
    output_dir = Path(output_dir)
    json_files = sorted(output_dir.glob("*.extraction.json"))
    if not json_files:
        return {"files": 0, "updated": 0}

    contexts: list[dict[str, Any]] = []
    pending_locations: list[str] = []
    for idx, jf in enumerate(json_files, start=1):
        data = json.loads(jf.read_text(encoding="utf-8"))
        items = data.get("items", [])
        if not isinstance(items, list):
            continue
        document_type = str(data.get("document_type", "journal")).strip().lower()
        task = get_task(document_type)
        journal_item = find_item_by_label(items, "Journal Name")
        conference_item = find_item_by_label(items, "Conference Name")
        title_item = find_item_by_label(items, "Paper Title")
        author_item = find_item_by_label(items, "Authors")
        degree_item = find_item_by_label(items, "Degree Type")
        work_cert_item = find_item_by_label(items, "Employee Name")
        if journal_item is None and conference_item is None and title_item is None and degree_item is None and work_cert_item is None:
            continue

        print()
        print(f"[enrich-auto {idx}/{len(json_files)}] {jf.name}")
        if task.name == "journal":
            auto_changed, auto_msg = _auto_fill_crossref(
                title_item=title_item,
                author_item=author_item,
                journal_item=journal_item,
            )
            if auto_changed:
                print(f"  [auto] Crossref 已补全部分字段 ({auto_msg})")
            openalex_changed, openalex_msg = _auto_fill_openalex(title_item=title_item)
            if openalex_changed:
                print(f"  [auto] OpenAlex 已补全引用数 ({openalex_msg})")
        elif task.name == "conference":
            auto_changed, auto_msg = _auto_fill_crossref_conference(
                title_item=title_item,
                conference_item=conference_item,
                location_translator=None,
            )
            if auto_changed:
                print(f"  [auto] Crossref 已补全会议字段 ({auto_msg})")
            openalex_changed, openalex_msg = _auto_fill_openalex_conference(
                title_item=title_item,
                conference_item=conference_item,
                location_translator=None,
            )
            if openalex_changed:
                print(f"  [auto] OpenAlex 已补全会议字段 ({openalex_msg})")
            if conference_item is not None:
                c_enrich = dict(conference_item.get("enrichment", {}) or {})
                raw_loc = str(c_enrich.get("conference_location_raw", "")).strip()
                if raw_loc:
                    pending_locations.append(raw_loc)
        contexts.append(
            {
                "jf": jf,
                "data": data,
                "task": task,
                "journal_item": journal_item,
                "conference_item": conference_item,
                "title_item": title_item,
                "degree_item": degree_item,
                "work_cert_item": work_cert_item,
            }
        )

    location_map = _translate_locations_batch_with_llm(locations=pending_locations, app_cfg=app_cfg)
    if location_map:
        print(f"[enrich-auto] 批量地点翻译完成: {len(location_map)} 条")
    for ctx in contexts:
        conference_item = ctx["conference_item"]
        if ctx["task"].name != "conference" or conference_item is None:
            continue
        c_enrich = dict(conference_item.get("enrichment", {}) or {})
        raw_loc = str(c_enrich.get("conference_location_raw", "")).strip()
        loc_cur = str(c_enrich.get("conference_location", "")).strip()
        if raw_loc and (not loc_cur or loc_cur == _location_to_zh(raw_loc) or "Republic of" in loc_cur):
            c_enrich["conference_location"] = location_map.get(raw_loc, _location_to_zh(raw_loc))
            conference_item["enrichment"] = c_enrich

    journal_if_cache: dict[str, str] = {}
    title_meta_cache: dict[str, dict[str, str]] = {}
    updated = 0
    user_quit = False

    for idx, ctx in enumerate(contexts, start=1):
        jf = ctx["jf"]
        data = ctx["data"]
        task = ctx["task"]
        journal_item = ctx["journal_item"]
        conference_item = ctx["conference_item"]
        title_item = ctx["title_item"]
        degree_item = ctx["degree_item"]
        work_cert_item = ctx["work_cert_item"]

        print()
        print(f"[enrich {idx}/{len(json_files)}] {jf.name}")

        answers: dict[str, str] = {}
        questions: list[dict[str, str]] = []

        if task.name == "journal" and journal_item is not None:
            journal_name = str(journal_item.get("text", "")).strip()
            if journal_name:
                if journal_name in journal_if_cache:
                    impact_factor = journal_if_cache[journal_name]
                    print(f"  复用影响因子: {journal_name} -> {impact_factor}")
                    answers["impact_factor"] = impact_factor
                else:
                    questions.append({"key": "impact_factor", "prompt": f"  请输入期刊影响因子 [{journal_name}]"})

        if task.name == "conference" and conference_item is not None:
            conf_name = str(conference_item.get("text", "")).strip()
            conf_enrich = dict(conference_item.get("enrichment", {}) or {})
            conf_time_cur = str(conf_enrich.get("conference_time", "")).strip()
            conf_loc_cur = str(conf_enrich.get("conference_location", "")).strip()
            conf_cache_key = f"conf::{conf_name}"
            if conf_name and conf_cache_key in title_meta_cache:
                conf_meta = title_meta_cache[conf_cache_key]
                print(f"  复用会议信息: {conf_name}")
                answers.update(conf_meta)
            else:
                if not conf_time_cur:
                    questions.append({"key": "conference_time", "prompt": f"  请输入会议时间 [{conf_name}]"})
                else:
                    answers["conference_time"] = conf_time_cur
                if not conf_loc_cur:
                    questions.append({"key": "conference_location", "prompt": f"  请输入会议地点 [{conf_name}]"})
                else:
                    answers["conference_location"] = conf_loc_cur

        if task.name == "degree" and degree_item is not None:
            university_item = find_item_by_label(data.get("items", []), "University Name")
            graduate_item = find_item_by_label(data.get("items", []), "Graduate Name")
            graduation_item = find_item_by_label(data.get("items", []), "Graduation Time")
            major_item = find_item_by_label(data.get("items", []), "Major")
            degree_enrich = dict(degree_item.get("enrichment", {}) or {})
            enrollment_time_cur = str(degree_enrich.get("enrollment_time", "")).strip()
            degree_level = _degree_level_from_item(degree_item)
            graduate_name = str((graduate_item or {}).get("text_zh") or (graduate_item or {}).get("text") or "").strip()
            university_name = str((university_item or {}).get("text_zh") or (university_item or {}).get("text") or "").strip()
            graduation_time = str((graduation_item or {}).get("text_zh") or (graduation_item or {}).get("text") or "").strip()
            major_name = str((major_item or {}).get("text_zh") or (major_item or {}).get("text") or "").strip()
            if enrollment_time_cur:
                answers["enrollment_time"] = enrollment_time_cur
            else:
                hint_name = graduate_name or str((graduate_item or {}).get("text_en") or "").strip()
                hint_degree = degree_level or str((degree_item or {}).get("text_zh") or (degree_item or {}).get("text") or "").strip()
                questions.append(
                    {
                        "key": "enrollment_time",
                        "prompt": f"  请输入入学时间[{hint_name} | {hint_degree} | 毕业时间: {graduation_time}]",
                    }
                )
            answers["_degree_level"] = degree_level
            answers["_graduate_name"] = graduate_name
            answers["_university_name"] = university_name
            answers["_graduation_time"] = graduation_time
            answers["_major_name"] = major_name

        if task.name == "work_cert" and work_cert_item is not None:
            employee_item = find_item_by_label(data.get("items", []), "Employee Name")
            employer_item = find_item_by_label(data.get("items", []), "Employer")
            job_title_item = find_item_by_label(data.get("items", []), "Job Title")
            time_items = _collect_work_cert_time_items(data.get("items", []))
            period_item = next((it for it in time_items if str((it.get("enrichment", {}) or {}).get("time_type", "")).strip().lower() == "period"), None)
            entry_item = next((it for it in time_items if str((it.get("enrichment", {}) or {}).get("time_type", "")).strip().lower() == "entry_date"), None)
            end_item = next((it for it in time_items if str((it.get("enrichment", {}) or {}).get("time_type", "")).strip().lower() == "end_date"), None)

            employee_name = _best_work_cert_text(employee_item)
            employer_name = _best_work_cert_text(employer_item)
            job_title = _best_work_cert_text(job_title_item)
            period_text = _best_work_cert_text(period_item)
            entry_text = _best_work_cert_text(entry_item)
            end_text = _best_work_cert_text(end_item)
            time_hints = _format_work_cert_time_hints(time_items)

            answers["_employee_name"] = employee_name
            answers["_employer_name"] = employer_name
            answers["_job_title"] = job_title
            answers["_period_text"] = period_text
            answers["_entry_date"] = entry_text if _is_precise_day_text(entry_text) else ""
            answers["_end_date"] = end_text if _is_precise_day_text(end_text) else ""
            answers["_time_hints"] = time_hints

            if not period_text:
                if not answers["_entry_date"]:
                    questions.append(
                        {
                            "key": "entry_date",
                            "prompt": f"  请输入入职时间（需精确到日）[{time_hints or '无非other时间信息'}]",
                        }
                    )
                if not answers["_end_date"]:
                    questions.append(
                        {
                            "key": "end_date",
                            "prompt": f"  请输入离职时间（需精确到日）[{time_hints or '无非other时间信息'}]",
                        }
                    )

        if title_item is not None:
            title_key = str(title_item.get("text_en") or title_item.get("text") or "").strip()
            if title_key:
                title_enrich = dict(title_item.get("enrichment", {}) or {})
                if title_key in title_meta_cache:
                    meta = title_meta_cache[title_key]
                    print(f"  复用题目信息: {title_key}")
                    answers.update(meta)
                elif task.name == "journal":
                    if not str(title_enrich.get("citation_count", "")).strip():
                        questions.append({"key": "citation_count", "prompt": f"  请输入引用数 citation_count [{title_key}]"})
                    else:
                        answers["citation_count"] = str(title_enrich.get("citation_count", "")).strip()
                    if not str(title_enrich.get("volume_issue_year", "")).strip():
                        questions.append({"key": "volume_issue_year", "prompt": f"  请输入卷期年 volume_issue_year [{title_key}]"})
                    else:
                        answers["volume_issue_year"] = str(title_enrich.get("volume_issue_year", "")).strip()
                    if not str(title_enrich.get("page_range", "")).strip():
                        questions.append({"key": "page_range", "prompt": f"  请输入起止页码 page_range [{title_key}]"})
                    else:
                        answers["page_range"] = str(title_enrich.get("page_range", "")).strip()

        if task.name == "journal" and not str(answers.get("page_range", "")).strip():
            fallback_page_range = _journal_page_range_fallback(data)
            if fallback_page_range:
                answers["page_range"] = fallback_page_range
                questions = [q for q in questions if str(q.get("key", "")).strip() != "page_range"]
                print(f"  自动回填起止页码: {fallback_page_range}")

        qidx = 0
        while qidx < len(questions):
            q = questions[qidx]
            key = q["key"]
            current = answers.get(key, "")
            action, value = _ask_with_shortcuts(q["prompt"], current=current)
            if action == "back":
                if qidx > 0:
                    qidx -= 1
                else:
                    print("  已是当前文件第一项，无法再回退。")
                continue
            if action == "skip":
                answers.setdefault(key, "")
                qidx += 1
                continue
            if action == "quit":
                user_quit = True
                break
            answers[key] = value
            qidx += 1

        if task.name == "journal" and journal_item is not None:
            journal_name = str(journal_item.get("text", "")).strip()
            impact_factor = str(answers.get("impact_factor", ""))
            journal_item.setdefault("enrichment", {})
            journal_item["enrichment"]["impact_factor"] = impact_factor
            if journal_name and impact_factor and journal_name not in journal_if_cache:
                journal_if_cache[journal_name] = impact_factor

        if task.name == "conference" and conference_item is not None:
            conf_name = str(conference_item.get("text", "")).strip()
            conf_meta = {
                "conference_time": str(answers.get("conference_time", "")),
                "conference_location": str(answers.get("conference_location", "")),
            }
            conference_item.setdefault("enrichment", {})
            conference_item["enrichment"].update(conf_meta)
            conf_cache_key = f"conf::{conf_name}"
            if conf_name and conf_cache_key not in title_meta_cache and any(conf_meta.values()):
                title_meta_cache[conf_cache_key] = conf_meta

        if task.name == "degree" and degree_item is not None:
            enrollment_time = str(answers.get("enrollment_time", "")).strip()
            degree_level = str(answers.get("_degree_level", "")).strip()
            graduate_name = str(answers.get("_graduate_name", "")).strip()
            university_name = str(answers.get("_university_name", "")).strip()
            graduation_time = str(answers.get("_graduation_time", "")).strip()
            major_name = str(answers.get("_major_name", "")).strip()
            summary = _compose_degree_summary(
                enrollment_time=enrollment_time,
                graduation_time=graduation_time,
                graduate_name=graduate_name,
                degree_level=degree_level,
                university_name=university_name,
                major_name=major_name,
            )
            for label in ("University Name", "Graduate Name", "Graduation Time", "Major", "Degree Type"):
                degree_field = find_item_by_label(data.get("items", []), label)
                if degree_field is None:
                    continue
                degree_field.setdefault("enrichment", {})
                degree_field["enrichment"]["enrollment_time"] = enrollment_time
                degree_field["enrichment"]["degree_summary"] = summary
                degree_field["enrichment"]["degree_level"] = degree_level

        if task.name == "work_cert" and work_cert_item is not None:
            employee_name = str(answers.get("_employee_name", "")).strip()
            employer_name = str(answers.get("_employer_name", "")).strip()
            job_title = str(answers.get("_job_title", "")).strip()
            period_text = str(answers.get("_period_text", "")).strip()
            entry_date = str(answers.get("entry_date", answers.get("_entry_date", ""))).strip()
            end_date = str(answers.get("end_date", answers.get("_end_date", ""))).strip()
            summary_time = period_text or (f"{entry_date}-{end_date}" if entry_date and end_date else "")
            summary = _compose_work_cert_summary(
                time_text=summary_time,
                employee_name=employee_name,
                employer_name=employer_name,
                job_title=job_title,
            )
            for label in ("Employee Name", "Employer", "Job Title", "Time Information"):
                field = find_item_by_label(data.get("items", []), label) if label != "Time Information" else None
                if label == "Time Information":
                    for time_field in data.get("items", []):
                        if str(time_field.get("label", "")).strip().lower() != "time information":
                            continue
                        time_field.setdefault("enrichment", {})
                        time_field["enrichment"]["work_cert_summary"] = summary
                        time_field["enrichment"]["summary_entry_date"] = entry_date
                        time_field["enrichment"]["summary_end_date"] = end_date
                    continue
                if field is None:
                    continue
                field.setdefault("enrichment", {})
                field["enrichment"]["work_cert_summary"] = summary
                field["enrichment"]["summary_entry_date"] = entry_date
                field["enrichment"]["summary_end_date"] = end_date

        if title_item is not None:
            title_key = str(title_item.get("text_en") or title_item.get("text") or "").strip()
            existing = dict(title_item.get("enrichment", {}) or {})
            page_range_value = str(answers.get("page_range", existing.get("page_range", ""))).strip()
            if task.name == "journal" and not page_range_value:
                page_range_value = _journal_page_range_fallback(data)
                if page_range_value:
                    print(f"  自动回填起止页码: {page_range_value}")
            meta = (
                {
                    "citation_count": str(answers.get("citation_count", "")),
                    "volume_issue_year": str(answers.get("volume_issue_year", existing.get("volume_issue_year", ""))),
                    "page_range": page_range_value,
                }
                if task.name == "journal"
                else {}
            )
            title_item.setdefault("enrichment", {})
            title_item["enrichment"].update(meta)
            if title_key and title_key not in title_meta_cache and any(meta.values()):
                title_meta_cache[title_key] = meta

        print(f"  [save {idx}/{len(json_files)}] {jf.name}")
        jf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        updated += 1
        if user_quit:
            print("[enrich] 用户选择 quit，已保存当前进度并退出提问。")
            break

    print(f"[enrich] All JSON files saved. files={len(contexts)} updated={updated}")
    return {"files": len(contexts), "updated": updated}


def _ask_input(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError as e:
        raise RuntimeError("Interactive enrichment requires terminal input, but no stdin is available.") from e


def _ask_with_shortcuts(prompt: str, current: str = "") -> tuple[str, str]:
    hint = " (输入 back=上一题，skip/quit"
    if current:
        hint += f"，回车保留当前: {current}"
    hint += "): "
    raw = _ask_input(prompt + hint)
    low = raw.lower()
    if low in {"back", "skip", "quit"}:
        return low, ""
    if raw == "" and current:
        return "value", current
    return "value", raw


def _journal_page_range_fallback(data: JsonDict) -> str:
    meta = dict(data.get("meta", {}) or {})
    source_pdf_path = str(meta.get("source_pdf_path", "")).strip()
    if not source_pdf_path:
        return ""
    pdf_path = Path(source_pdf_path)
    if not pdf_path.exists():
        return ""
    try:
        total = int(page_count(pdf_path))
    except Exception:
        return ""
    return f"1-{total}" if total > 0 else ""


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _sim(a: str, b: str) -> float:
    na = _norm_text(a)
    nb = _norm_text(b)
    if not na or not nb:
        return 0.0
    return float(SequenceMatcher(None, na, nb).ratio())


def _extract_year(msg: JsonDict) -> str:
    for k in ("published-print", "published-online", "issued"):
        arr = ((msg.get(k) or {}).get("date-parts") or [])
        if isinstance(arr, list) and arr and isinstance(arr[0], list) and arr[0]:
            y = arr[0][0]
            if y:
                return str(y)
    return ""


def _build_volume_issue_year(*, volume: str, issue: str, year: str) -> str:
    v = volume.strip()
    i = issue.strip()
    y = year.strip()
    if v and i and y:
        return f"{v}({i}), {y}"
    if v and y:
        return f"{v}, {y}"
    if y:
        return y
    if v and i:
        return f"{v}({i})"
    return v


def _auto_fill_crossref(*, title_item: JsonDict | None, author_item: JsonDict | None, journal_item: JsonDict | None) -> tuple[bool, str]:
    _ = author_item
    if title_item is None:
        return False, ""
    title = str(title_item.get("text_en") or title_item.get("text") or "").strip()
    if not title:
        return False, ""
    t_enrich = dict(title_item.get("enrichment", {}) or {})
    need_doi = not str(t_enrich.get("doi", "")).strip()
    need_viy = not str(t_enrich.get("volume_issue_year", "")).strip()
    need_page = not str(t_enrich.get("page_range", "")).strip()
    if not (need_doi or need_viy or need_page):
        return False, "already_complete"

    journal_txt = str((journal_item or {}).get("text") or "").strip()
    req = urllib.request.Request(
        f"https://api.crossref.org/works?{urllib.parse.urlencode({'query.title': title, 'rows': '8'})}",
        headers={"User-Agent": "OpenPDF/0.1 (mailto:local-user@example.com)", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        return False, f"crossref_error:{type(e).__name__}"

    items = (((payload or {}).get("message") or {}).get("items") or [])
    if not isinstance(items, list) or not items:
        return False, "crossref_no_hits"

    best: JsonDict | None = None
    best_score = -1.0
    for it in items:
        tlist = it.get("title") or []
        cr_title = str(tlist[0] or "") if isinstance(tlist, list) and tlist else ""
        score_title = _sim(title, cr_title)
        score_journal = _sim(journal_txt, str((it.get("container-title") or [""])[0] or "")) if journal_txt else 0.0
        score = 0.85 * score_title + 0.15 * score_journal
        if score > best_score:
            best = it
            best_score = score
    if best is None or best_score < 0.55:
        return False, "crossref_low_confidence"

    changed = False
    doi = str(best.get("DOI") or "").strip()
    viy = _build_volume_issue_year(
        volume=str(best.get("volume") or "").strip(),
        issue=str(best.get("issue") or "").strip(),
        year=_extract_year(best),
    )
    page = str(best.get("page") or "").strip()
    if need_doi and doi:
        t_enrich["doi"] = doi
        changed = True
    if need_viy and viy:
        t_enrich["volume_issue_year"] = viy
        changed = True
    if need_page and page:
        t_enrich["page_range"] = page
        changed = True
    if changed:
        title_item["enrichment"] = t_enrich
    return changed, f"crossref_score={best_score:.2f}"


def _auto_fill_openalex(*, title_item: JsonDict | None) -> tuple[bool, str]:
    if title_item is None:
        return False, ""
    t_enrich = dict(title_item.get("enrichment", {}) or {})
    if str(t_enrich.get("citation_count", "")).strip():
        return False, "already_complete"
    doi_norm = _normalize_doi(str(t_enrich.get("doi", "")).strip())
    if not doi_norm:
        return False, "missing_doi"

    params = {"api_key": os.getenv("OPENALEX_API_KEY", "").strip()} if os.getenv("OPENALEX_API_KEY", "").strip() else {}
    url = f"https://api.openalex.org/works/{urllib.parse.quote(f'https://doi.org/{doi_norm}', safe='')}"
    if params:
        url += f"?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "OpenPDF/0.1 (mailto:local-user@example.com)", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        return False, f"openalex_error:{type(e).__name__}"
    cited = payload.get("cited_by_count")
    try:
        cited_val = int(cited)
    except (TypeError, ValueError):
        return False, "openalex_bad_citation" if cited is not None else "openalex_no_citation"
    t_enrich["citation_count"] = str(cited_val)
    t_enrich["citation_source"] = "openalex"
    title_item["enrichment"] = t_enrich
    return True, "openalex_ok"


def _date_parts_to_cn_style(v: Any) -> str:
    arr = v if isinstance(v, list) else []
    if arr and isinstance(arr[0], list):
        arr = arr[0]
    if not arr or not isinstance(arr, list):
        return ""
    nums = [int(x) for x in arr[:3] if x is not None]
    if not nums:
        return ""
    if len(nums) == 1:
        return str(nums[0])
    if len(nums) == 2:
        return f"{nums[0]}.{nums[1]}"
    return f"{nums[0]}.{nums[1]}.{nums[2]}"


def _location_to_zh(text: str) -> str:
    raw = (text or "").strip()
    if not raw or any("\u4e00" <= ch <= "\u9fff" for ch in raw):
        return raw
    country_map = {
        "US": "美国", "USA": "美国", "UNITED STATES": "美国", "UNITED KINGDOM": "英国", "UK": "英国",
        "CHINA": "中国", "JAPAN": "日本", "GERMANY": "德国", "FRANCE": "法国", "ITALY": "意大利",
        "SPAIN": "西班牙", "NETHERLANDS": "荷兰", "SWEDEN": "瑞典", "SWITZERLAND": "瑞士",
        "CANADA": "加拿大", "AUSTRALIA": "澳大利亚", "SINGAPORE": "新加坡", "HONG KONG": "中国香港",
        "TAIWAN": "中国台湾", "KOREA": "韩国", "SOUTH KOREA": "韩国", "UAE": "阿联酋", "UNITED ARAB EMIRATES": "阿联酋",
    }
    city_map = {
        "LONDON": "伦敦", "PARIS": "巴黎", "ROME": "罗马", "MILAN": "米兰", "MADRID": "马德里",
        "BARCELONA": "巴塞罗那", "AMSTERDAM": "阿姆斯特丹", "BERLIN": "柏林", "MUNICH": "慕尼黑",
        "TOKYO": "东京", "KYOTO": "京都", "OSAKA": "大阪", "BEIJING": "北京", "SHANGHAI": "上海",
        "SHENZHEN": "深圳", "HANGZHOU": "杭州", "NANJING": "南京", "HONG KONG": "中国香港", "SINGAPORE": "新加坡",
        "NEW YORK": "纽约", "BOSTON": "波士顿", "SAN FRANCISCO": "旧金山", "LOS ANGELES": "洛杉矶",
        "SEATTLE": "西雅图", "CHICAGO": "芝加哥", "AUSTIN": "奥斯汀", "TORONTO": "多伦多", "SYDNEY": "悉尼",
        "MELBOURNE": "墨尔本", "SEOUL": "首尔", "DUBAI": "迪拜",
    }
    parts = [p.strip() for p in re.split(r"[,;/]", raw) if p.strip()] or [raw]
    zh_parts: list[str] = []
    for part in parts:
        up = part.upper()
        zh = city_map.get(up) or country_map.get(up)
        if not zh:
            for k, v in sorted({**city_map, **country_map}.items(), key=lambda kv: len(kv[0]), reverse=True):
                if re.search(rf"\b{re.escape(k)}\b", up):
                    zh = v
                    break
        zh_parts.append(zh or part)
    return "，".join(zh_parts)


def _extract_json_object_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    if s.startswith("```"):
        s = s.strip("`").strip()
        if s.lower().startswith("json"):
            s = s[4:].strip()
    if "{" in s and "}" in s:
        s = s[s.find("{") : s.rfind("}") + 1]
    return s


def _translate_locations_batch_with_llm(*, locations: list[str], app_cfg: dict[str, Any]) -> dict[str, str]:
    uniq: list[str] = []
    seen: set[str] = set()
    for x in locations:
        s = (x or "").strip()
        if not s or any("\u4e00" <= ch <= "\u9fff" for ch in s) or s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    if not uniq:
        return {}

    llm_cfg = dict(app_cfg.get("llm", {}) or {})
    api_key_env = str(llm_cfg.get("api_key_env", "")).strip()
    model = str(llm_cfg.get("model", "")).strip()
    base_url = str(llm_cfg.get("base_url", "")).strip()
    timeout_seconds = int(llm_cfg.get("timeout_seconds", 60))
    api_key = os.getenv(api_key_env, "").strip() if api_key_env else ""
    if not api_key_env or not model or not base_url or not api_key:
        return {x: _location_to_zh(x) for x in uniq}

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds)
    out: dict[str, str] = {}
    for i in range(0, len(uniq), 80):
        chunk = uniq[i : i + 80]
        prompt = (
            "请将给定会议地点翻译为中文。仅输出严格 JSON，不要解释。\n"
            "格式：{\"items\":[{\"raw\":\"原文\",\"zh\":\"中文\"}]}\n"
            "要求：1) 保持地名准确；2) 若无法确定，zh 返回原文；3) items 数量与输入一致。\n"
            f"输入：{json.dumps(chunk, ensure_ascii=False)}"
        )
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": "你是一个准确的中英文地名翻译助手。"},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
            )
            parsed = json.loads(_extract_json_object_text(str(resp.choices[0].message.content or "")))
            for it in list((parsed or {}).get("items") or []):
                raw = str((it or {}).get("raw", "")).strip()
                zh = str((it or {}).get("zh", "")).strip()
                if raw:
                    out[raw] = zh or _location_to_zh(raw)
        except Exception:
            for raw in chunk:
                out.setdefault(raw, _location_to_zh(raw))
    for raw in uniq:
        out.setdefault(raw, _location_to_zh(raw))
    return out


def _crossref_event_time(msg: JsonDict) -> str:
    event = msg.get("event") if isinstance(msg.get("event"), dict) else {}
    start = _date_parts_to_cn_style((event.get("start") or {}).get("date-parts") if isinstance(event.get("start"), dict) else None)
    end = _date_parts_to_cn_style((event.get("end") or {}).get("date-parts") if isinstance(event.get("end"), dict) else None)
    if start and end:
        return f"{start}-{end}"
    if start:
        return start
    if end:
        return end
    return _extract_year(msg)


def _auto_fill_crossref_conference(
    *,
    title_item: JsonDict | None,
    conference_item: JsonDict | None,
    location_translator: Callable[[str], str] | None,
) -> tuple[bool, str]:
    if title_item is None or conference_item is None:
        return False, ""
    title = str(title_item.get("text_en") or title_item.get("text") or "").strip()
    conf_name = str(conference_item.get("text_en") or conference_item.get("text") or "").strip()
    if not title:
        return False, "missing_title"

    t_enrich = dict(title_item.get("enrichment", {}) or {})
    c_enrich = dict(conference_item.get("enrichment", {}) or {})
    need_doi = not str(t_enrich.get("doi", "")).strip()
    need_time = not str(c_enrich.get("conference_time", "")).strip()
    need_loc = not str(c_enrich.get("conference_location", "")).strip()
    if not (need_doi or need_time or need_loc):
        return False, "already_complete"

    req = urllib.request.Request(
        f"https://api.crossref.org/works?{urllib.parse.urlencode({'query.title': title, 'rows': '8'})}",
        headers={"User-Agent": "OpenPDF/0.1 (mailto:local-user@example.com)", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        return False, f"crossref_conf_error:{type(e).__name__}"
    items = (((payload or {}).get("message") or {}).get("items") or [])
    if not isinstance(items, list) or not items:
        return False, "crossref_conf_no_hits"

    best: JsonDict | None = None
    best_score = -1.0
    for it in items:
        tlist = it.get("title") or []
        cr_title = str(tlist[0] if isinstance(tlist, list) and tlist else "")
        score = 0.9 * _sim(title, cr_title) + 0.1 * (_sim(conf_name, str((it.get("container-title") or [""])[0] or "")) if conf_name else 0.0)
        if score > best_score:
            best = it
            best_score = score
    if best is None or best_score < 0.55:
        return False, "crossref_conf_low_confidence"

    changed = False
    doi = str(best.get("DOI") or "").strip()
    if need_doi and doi:
        t_enrich["doi"] = doi
        changed = True
    if need_time:
        conf_time = _crossref_event_time(best)
        if conf_time:
            c_enrich["conference_time"] = conf_time
            changed = True
    if need_loc:
        event = best.get("event") if isinstance(best.get("event"), dict) else {}
        loc = str(event.get("location") or "").strip()
        if loc:
            c_enrich["conference_location_raw"] = loc
            c_enrich["conference_location"] = location_translator(loc) if location_translator else _location_to_zh(loc)
            changed = True
    if changed:
        title_item["enrichment"] = t_enrich
        conference_item["enrichment"] = c_enrich
    return changed, f"crossref_conf_score={best_score:.2f}"


def _auto_fill_openalex_conference(
    *,
    title_item: JsonDict | None,
    conference_item: JsonDict | None,
    location_translator: Callable[[str], str] | None,
) -> tuple[bool, str]:
    if title_item is None or conference_item is None:
        return False, ""
    t_enrich = dict(title_item.get("enrichment", {}) or {})
    c_enrich = dict(conference_item.get("enrichment", {}) or {})
    if str(c_enrich.get("conference_time", "")).strip() and str(c_enrich.get("conference_location", "")).strip():
        return False, "already_complete"
    doi_norm = _normalize_doi(str(t_enrich.get("doi", "")).strip())
    if not doi_norm:
        return False, "missing_doi"
    params = {"api_key": os.getenv("OPENALEX_API_KEY", "").strip()} if os.getenv("OPENALEX_API_KEY", "").strip() else {}
    url = f"https://api.openalex.org/works/{urllib.parse.quote(f'https://doi.org/{doi_norm}', safe='')}"
    if params:
        url += f"?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "OpenPDF/0.1 (mailto:local-user@example.com)", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as e:
        return False, f"openalex_conf_error:{type(e).__name__}"

    changed = False
    if not str(c_enrich.get("conference_time", "")).strip():
        year = payload.get("publication_year")
        if year is not None:
            c_enrich["conference_time"] = str(year)
            changed = True
    if not str(c_enrich.get("conference_location", "")).strip():
        primary = payload.get("primary_location") if isinstance(payload.get("primary_location"), dict) else {}
        source = primary.get("source") if isinstance(primary.get("source"), dict) else {}
        country = str(source.get("country_code") or "").strip()
        if country:
            c_enrich["conference_location_raw"] = country
            c_enrich["conference_location"] = location_translator(country) if location_translator else _location_to_zh(country)
            changed = True
    if changed:
        conference_item["enrichment"] = c_enrich
    return changed, "openalex_conf_ok"


def _normalize_doi(doi: str) -> str:
    doi_norm = doi.lower().strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if doi_norm.startswith(prefix):
            doi_norm = doi_norm[len(prefix) :]
    return doi_norm.strip()
