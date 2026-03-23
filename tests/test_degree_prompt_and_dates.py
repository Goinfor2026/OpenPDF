from __future__ import annotations

from openpdf.orchestrator import _normalize_degree_date_text
from openpdf.tasks.degree import DegreeTask


def test_degree_prompt_uses_ui_author_without_stale_config_zh_name() -> None:
    task = DegreeTask()
    prompt = task.build_prompt(
        pipe_cfg={
            "author": "Miao Jiang",
            "author_zh_rule_desc": "姜淼",
            "prompt": "作者={author}; 中文={author_zh_rule_desc}",
        },
        author_name="王小明",
    )

    assert prompt == "作者=王小明; 中文=王小明"


def test_degree_prompt_drops_stale_zh_name_for_non_cjk_ui_author() -> None:
    task = DegreeTask()
    prompt = task.build_prompt(
        pipe_cfg={
            "author": "Miao Jiang",
            "author_zh_rule_desc": "姜淼",
            "prompt": "作者={author}; 中文={author_zh_rule_desc}",
        },
        author_name="Alice Wang",
    )

    assert prompt == "作者=Alice Wang; 中文="


def test_degree_date_normalization_prefers_numeric_format() -> None:
    assert _normalize_degree_date_text("2023年6月") == "2023年6月"
    assert _normalize_degree_date_text("2023年6月18日") == "2023年6月18日"
    assert _normalize_degree_date_text("2023/6/18") == "2023年6月18日"
    assert _normalize_degree_date_text("二零二三年六月十八日") == "2023年6月18日"
