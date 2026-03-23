from __future__ import annotations

import builtins
import contextlib
import datetime as dt
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import yaml

try:
    import windnd  # type: ignore
except Exception:
    windnd = None


TASK_PIPELINE_DEFAULTS: dict[str, str] = {
    "journal": "configs/pipeline.journal.yaml",
    "conference": "configs/pipeline.conference.yaml",
    "degree": "configs/pipeline.degree.yaml",
    "award": "configs/pipeline.award.yaml",
    "passport": "configs/pipeline.passport.yaml",
    "patent": "configs/pipeline.patent.yaml",
    "project": "configs/pipeline.project.yaml",
    "work_cert": "configs/pipeline.work_cert.yaml",
}

TASK_IO_DEFAULTS: dict[str, tuple[str, str]] = {
    "journal": ("runs/journal/inbox", "runs/journal/outputs"),
    "conference": ("runs/conference/inbox", "runs/conference/outputs"),
    "degree": ("runs/degree/inbox", "runs/degree/outputs"),
    "award": ("runs/award/inbox", "runs/award/outputs"),
    "passport": ("runs/passport/inbox", "runs/passport/outputs"),
    "patent": ("runs/patent/inbox", "runs/patent/outputs"),
    "project": ("runs/project/inbox", "runs/project/outputs"),
    "work_cert": ("runs/work_cert/inbox", "runs/work_cert/outputs"),
}

TASK_EXTRA_CONFIG_DEFAULTS: dict[str, dict[str, str]] = {
    "journal": {"ncs": "configs/ncs_journals.yaml"},
    "conference": {"ccf": "configs/ccf_conference.yaml"},
}

FLOW_TO_TASK_DEFAULT: dict[str, str] = {
    "学术成果": "journal",
    "学历证明": "degree",
    "荣誉": "award",
    "护照": "passport",
    "支持项目": "project",
    "工作证明": "work_cert",
}

FLOW_CHOICES: tuple[str, ...] = tuple(FLOW_TO_TASK_DEFAULT.keys())


class OpenPDFTkApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("OpenPDF 工作台")
        self.geometry("1120x760")
        self.minsize(1000, 700)

        self.log_queue: queue.Queue[object] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.proc: subprocess.Popen[str] | None = None
        self._progress_value = 0.0
        self._progress_stage_index = 0
        self._progress_stage_total = 1

        self.flow_var = tk.StringVar(value="学术成果")
        self.task_var = tk.StringVar(value=FLOW_TO_TASK_DEFAULT[self.flow_var.get()])
        self.action_var = tk.StringVar(value="e2e")
        self.input_mode_var = tk.StringVar(value="dir")
        default_input, default_output = TASK_IO_DEFAULTS[self.task_var.get()]
        self.input_path_var = tk.StringVar(value=default_input)
        self.output_dir_var = tk.StringVar(value=default_output)
        self.author_var = tk.StringVar()
        self.author_zh_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="")

        self.app_config_var = tk.StringVar(value="configs/app.yaml")
        self.pipeline_config_var = tk.StringVar(value=TASK_PIPELINE_DEFAULTS["journal"])
        self.router_config_var = tk.StringVar(value="configs/pipeline.project.yaml")
        self.json_input_var = tk.StringVar()
        self.json_dir_var = tk.StringVar()
        self.ncs_config_var = tk.StringVar()
        self.ccf_config_var = tk.StringVar()
        self.journal_results_dir_var = tk.StringVar()
        self.conference_results_dir_var = tk.StringVar()
        self.patent_results_dir_var = tk.StringVar()
        self.api_key_var = tk.StringVar()
        self.author_history: list[str] = []
        self.author_zh_history: list[str] = []

        self.academic_journal_dir_var = tk.StringVar()
        self.academic_conference_dir_var = tk.StringVar()
        self.academic_patent_dir_var = tk.StringVar()
        self.academic_output_pdf_var = tk.StringVar()
        self._last_input_default = default_input
        self._last_output_default = default_output
        self._last_ncs_default = ""
        self._last_ccf_default = ""
        self._last_journal_pdf_default = ""
        self._last_conference_pdf_default = ""
        self._last_project_pdf_default = ""
        self._last_award_pdf_default = ""
        self._last_patent_pdf_default = ""
        self._last_degree_pdf_default = ""
        self._last_work_cert_pdf_default = ""
        self._runtime_app_config_path: Path | None = None
        self._runtime_pipeline_config_paths: dict[Path, Path] = {}
        self._runtime_env_backup: dict[str, str | None] = {}

        self._build_ui()
        self._setup_drag_drop()
        self._bind_events()
        self._poll_log_queue()
        self._refresh_pipeline_default()
        self._refresh_task_defaults()
        self._refresh_field_states()
        self._load_ui_state()
        self._load_api_from_app_config()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=3)
        outer.rowconfigure(2, weight=0)
        outer.rowconfigure(3, weight=0)
        outer.rowconfigure(4, weight=0)

        basic = ttk.LabelFrame(outer, text="执行面板", padding=12)
        basic.grid(row=0, column=0, sticky="ew")
        for i in range(8):
            basic.columnconfigure(i, weight=1 if i in (1, 3, 5, 7) else 0)

        ttk.Label(basic, text="工作流").grid(row=0, column=0, sticky="w")
        self.flow_cb = ttk.Combobox(basic, textvariable=self.flow_var, values=FLOW_CHOICES, state="readonly")
        self.flow_cb.grid(row=0, column=1, sticky="ew", padx=(6, 12))

        self.action_label = ttk.Label(basic, text="执行步骤")
        self.action_label.grid(row=0, column=2, sticky="w")
        self.action_cb = ttk.Combobox(
            basic,
            textvariable=self.action_var,
            values=("full", "extract", "render", "sort", "e2e", "finalize", "route", "assemble"),
            state="readonly",
        )
        self.action_cb.grid(row=0, column=3, sticky="ew", padx=(6, 12))

        self.mode_label = ttk.Label(basic, text="运行模式")
        self.mode_label.grid(row=0, column=4, sticky="w")
        self.mode_cb = ttk.Combobox(basic, textvariable=self.mode_var, values=("", "realtime", "batch"), state="readonly")
        self.mode_cb.grid(row=0, column=5, sticky="ew", padx=(6, 12))

        self.run_btn = ttk.Button(basic, text="开始运行", command=self._start_run)
        self.run_btn.grid(row=0, column=6, columnspan=2, sticky="ew")

        self.input_type_label = ttk.Label(basic, text="输入类型")
        self.input_type_label.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.in_mode = ttk.Frame(basic)
        self.in_mode.grid(row=1, column=1, sticky="w", pady=(10, 0))
        ttk.Radiobutton(self.in_mode, text="文件夹", value="dir", variable=self.input_mode_var).pack(side=tk.LEFT)
        ttk.Radiobutton(self.in_mode, text="PDF", value="pdf", variable=self.input_mode_var).pack(side=tk.LEFT, padx=(10, 0))

        self.input_path_label = ttk.Label(basic, text="输入路径")
        self.input_path_label.grid(row=1, column=2, sticky="w", pady=(10, 0))
        self.input_entry = ttk.Entry(basic, textvariable=self.input_path_var)
        self.input_entry.grid(row=1, column=3, columnspan=3, sticky="ew", padx=(6, 6), pady=(10, 0), ipady=6)
        self.input_browse_btn = ttk.Button(basic, text="选择", command=self._browse_input)
        self.input_browse_btn.grid(row=1, column=6, sticky="ew", pady=(10, 0))

        self.output_dir_label = ttk.Label(basic, text="输出位置")
        self.output_dir_label.grid(row=2, column=0, sticky="w", pady=(10, 0))
        self.output_dir_entry = ttk.Entry(basic, textvariable=self.output_dir_var)
        self.output_dir_entry.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(6, 6), pady=(10, 0), ipady=6)
        self.output_dir_browse_btn = ttk.Button(basic, text="选择", command=self._browse_output_dir)
        self.output_dir_browse_btn.grid(row=2, column=4, sticky="ew", pady=(10, 0))

        ttk.Label(basic, text="作者原名").grid(row=3, column=0, sticky="w", pady=(10, 0))
        self.author_wrap = ttk.Frame(basic)
        self.author_wrap.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(6, 6), pady=(10, 0))
        self.author_wrap.columnconfigure(0, weight=1)
        self.author_combo = ttk.Combobox(self.author_wrap, textvariable=self.author_var, values=(), state="normal")
        self.author_combo.grid(row=0, column=0, sticky="ew")
        self.author_delete_btn = ttk.Button(self.author_wrap, text="×", width=2, command=self._remove_selected_author, style="Toolbutton")
        self.author_delete_btn.grid(row=0, column=1, padx=(4, 0))

        ttk.Label(basic, text="作者中文名").grid(row=3, column=4, sticky="w", pady=(10, 0))
        self.author_zh_wrap = ttk.Frame(basic)
        self.author_zh_wrap.grid(row=3, column=5, columnspan=3, sticky="ew", padx=(6, 0), pady=(10, 0))
        self.author_zh_wrap.columnconfigure(0, weight=1)
        self.author_zh_combo = ttk.Combobox(self.author_zh_wrap, textvariable=self.author_zh_var, values=(), state="normal")
        self.author_zh_combo.grid(row=0, column=0, sticky="ew")
        self.author_zh_delete_btn = ttk.Button(
            self.author_zh_wrap,
            text="×",
            width=2,
            command=self._remove_selected_author_zh,
            style="Toolbutton",
        )
        self.author_zh_delete_btn.grid(row=0, column=1, padx=(4, 0))

        ttk.Label(basic, text="API Key").grid(row=4, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(basic, textvariable=self.api_key_var, show="*").grid(row=4, column=1, columnspan=7, sticky="ew", padx=(6, 0), pady=(10, 0), ipady=4)
        self.degree_hint_label = ttk.Label(
            basic,
            text="提示：将对学历文件夹执行提取与标注，并自动合并输出为一个学历 PDF。",
        )
        self.degree_hint_label.grid(row=6, column=0, columnspan=8, sticky="w", pady=(8, 0))
        self.degree_hint_label.grid_remove()

        self.academic_frame = ttk.LabelFrame(outer, text="学术成果输入", padding=12)
        self.academic_frame.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.academic_frame.columnconfigure(1, weight=1)
        for row in range(5):
            self.academic_frame.rowconfigure(row, weight=1 if row < 4 else 0)
        self._add_entry_row(self.academic_frame, 0, "期刊文件夹", self.academic_journal_dir_var, self._browse_academic_journal_dir)
        self._add_entry_row(self.academic_frame, 1, "会议文件夹", self.academic_conference_dir_var, self._browse_academic_conference_dir)
        self._add_entry_row(self.academic_frame, 2, "专利文件夹", self.academic_patent_dir_var, self._browse_academic_patent_dir)
        self._add_entry_row(self.academic_frame, 3, "学术成果输出文件夹", self.academic_output_pdf_var, self._browse_academic_output_pdf)
        self.academic_note_label = ttk.Label(
            self.academic_frame,
            text="可为空：期刊/会议/专利任一部分缺失时会自动跳过。",
        )
        self.academic_note_label.grid(row=4, column=0, columnspan=3, sticky="sw", pady=(8, 0))

        self.advanced_frame = ttk.LabelFrame(outer, text="高级配置（可选）", padding=12)
        self.advanced_frame.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        for i in range(4):
            self.advanced_frame.columnconfigure(i, weight=1 if i in (1, 3) else 0)

        self._add_entry_row(self.advanced_frame, 0, "应用配置", self.app_config_var, self._browse_app_config)
        self._add_entry_row(self.advanced_frame, 1, "流程配置", self.pipeline_config_var, self._browse_pipeline_config)
        self._add_entry_row(self.advanced_frame, 2, "项目路由配置", self.router_config_var, self._browse_router_config)
        self._add_entry_row(self.advanced_frame, 3, "单文件 JSON 输入", self.json_input_var, self._browse_json_input)
        self._add_entry_row(self.advanced_frame, 4, "目录 JSON 输入", self.json_dir_var, self._browse_json_dir)
        self._add_entry_row(self.advanced_frame, 5, "NCS 配置", self.ncs_config_var, self._browse_ncs_config)
        self._add_entry_row(self.advanced_frame, 6, "CCF 配置", self.ccf_config_var, self._browse_ccf_config)
        self._add_entry_row(self.advanced_frame, 7, "汇编-期刊目录", self.journal_results_dir_var, self._browse_assemble_journal)
        self._add_entry_row(self.advanced_frame, 8, "汇编-会议目录", self.conference_results_dir_var, self._browse_assemble_conference)
        self._add_entry_row(self.advanced_frame, 9, "汇编-专利目录", self.patent_results_dir_var, self._browse_assemble_patent)

        control = ttk.Frame(outer)
        control.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(control, text="停止任务", command=self._stop_run).pack(side=tk.LEFT)
        ttk.Button(control, text="清空日志", command=self._clear_log).pack(side=tk.LEFT, padx=(8, 0))
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress = ttk.Progressbar(control, orient=tk.HORIZONTAL, mode="determinate", maximum=100.0, variable=self.progress_var)
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 6))
        self.progress_label = ttk.Label(control, text="0%")
        self.progress_label.pack(side=tk.LEFT)

        logs = ttk.LabelFrame(outer, text="实时日志", padding=8)
        logs.grid(row=4, column=0, sticky="nsew", pady=(10, 0))
        logs.rowconfigure(0, weight=1)
        logs.columnconfigure(0, weight=1)
        self.log_text = tk.Text(logs, wrap=tk.WORD, height=10)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_text.tag_configure("ok", foreground="#188038")
        self.log_text.tag_configure("warn", foreground="#b3261e")
        ybar = ttk.Scrollbar(logs, orient=tk.VERTICAL, command=self.log_text.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=ybar.set)

    def _add_entry_row(self, parent: ttk.LabelFrame, row: int, label: str, variable: tk.StringVar, browse_cmd: callable) -> None:
        row_label = ttk.Label(parent, text=label)
        row_label.grid(row=row, column=0, sticky="w", pady=8)
        entry = ttk.Entry(parent, textvariable=variable)
        entry.grid(row=row, column=1, sticky="nsew", padx=(6, 6), pady=8, ipady=10)
        btn = ttk.Button(parent, text="选择", command=browse_cmd)
        btn.grid(row=row, column=2, sticky="nsew", pady=8)
        clear_btn = ttk.Button(parent, text="清除", command=lambda v=variable: v.set(""))
        clear_btn.grid(row=row, column=3, sticky="nsew", padx=(6, 0), pady=8)
        parent.__setattr__(f"_label_{row}", row_label)
        parent.__setattr__(f"_entry_{row}", entry)
        parent.__setattr__(f"_btn_{row}", btn)
        parent.__setattr__(f"_clear_{row}", clear_btn)

    def _setup_drag_drop(self) -> None:
        if windnd is None:
            self._append_log("[提示] 当前环境未检测到 windnd，拖拽文件夹不可用。")
            return
        try:
            windnd.hook_dropfiles(self.input_entry, func=self._on_drop_main_input)
            windnd.hook_dropfiles(self.output_dir_entry, func=lambda files: self._on_drop_path(files, self.output_dir_var, expect="output"))
            e0 = getattr(self.academic_frame, "_entry_0", None)
            e1 = getattr(self.academic_frame, "_entry_1", None)
            e2 = getattr(self.academic_frame, "_entry_2", None)
            e3 = getattr(self.academic_frame, "_entry_3", None)
            if e0 is not None:
                windnd.hook_dropfiles(e0, func=lambda files: self._on_drop_folder(files, self.academic_journal_dir_var))
            if e1 is not None:
                windnd.hook_dropfiles(e1, func=lambda files: self._on_drop_folder(files, self.academic_conference_dir_var))
            if e2 is not None:
                windnd.hook_dropfiles(e2, func=lambda files: self._on_drop_folder(files, self.academic_patent_dir_var))
            if e3 is not None:
                windnd.hook_dropfiles(e3, func=lambda files: self._on_drop_path(files, self.academic_output_pdf_var, expect="dir"))
            self._append_log("[提示] 可直接将文件夹拖入输入框，或将 PDF/文件夹拖入输出框。")
        except Exception as exc:
            self._append_log(f"[提示] 拖拽初始化失败：{exc}")

    def _on_drop_folder(self, files: list[bytes], target_var: tk.StringVar) -> None:
        path = self._decode_drop_path(files)
        if not path:
            return
        p = Path(path)
        if p.is_dir():
            target_var.set(str(p))
        elif p.is_file() and p.suffix.lower() == ".pdf":
            target_var.set(str(p))
        else:
            self._append_log(f"[提示] 拖入路径不可用：{path}")

    def _decode_drop_path(self, files: list[bytes]) -> str:
        if not files:
            return ""
        raw = files[0]
        path = ""
        for enc in ("gbk", "utf-8", sys.getfilesystemencoding()):
            try:
                path = raw.decode(enc)
                break
            except Exception:
                continue
        if not path:
            path = str(raw)
        return path

    def _on_drop_main_input(self, files: list[bytes]) -> None:
        path = self._decode_drop_path(files)
        if not path:
            return
        p = Path(path)
        mode = self.input_mode_var.get().strip()
        if mode == "pdf":
            if p.is_file() and p.suffix.lower() == ".pdf":
                self.input_path_var.set(str(p))
                return
            if p.is_dir():
                pdfs = sorted(p.glob("*.pdf"))
                if pdfs:
                    self.input_path_var.set(str(pdfs[0]))
                    if len(pdfs) > 1:
                        self._append_log(f"[提示] 已从文件夹中选择第一个 PDF：{pdfs[0].name}")
                    return
                self._append_log(f"[提示] 该文件夹未找到 PDF：{p}")
                return
            self._append_log(f"[提示] 输入框仅支持拖入 PDF 或包含 PDF 的文件夹：{path}")
            return
        self._on_drop_path(files, self.input_path_var, expect="dir")

    def _on_drop_path(self, files: list[bytes], target_var: tk.StringVar, *, expect: str) -> None:
        path = self._decode_drop_path(files)
        if not path:
            return
        p = Path(path)
        if (
            expect == "dir"
            and target_var is self.academic_output_pdf_var
            and self.flow_var.get().strip() in {"学历证明", "工作证明", "支持项目", "荣誉", "护照", "学术成果"}
        ):
            if p.is_dir():
                default_name = (
                    "学历.pdf"
                    if self.flow_var.get().strip() == "学历证明"
                    else "工作证明.pdf"
                    if self.flow_var.get().strip() == "工作证明"
                    else "奖项.pdf"
                    if self.flow_var.get().strip() == "荣誉"
                    else "护照.pdf"
                    if self.flow_var.get().strip() == "护照"
                    else "学术成果.pdf"
                    if self.flow_var.get().strip() == "学术成果"
                    else "支持项目.pdf"
                )
                target_var.set(str(p / default_name))
                return
            if p.suffix.lower() == ".pdf":
                target_var.set(str(p))
                return
            self._append_log(f"[提示] 输出框仅支持拖入 PDF 或文件夹：{path}")
            return
        if expect == "dir":
            if p.is_dir():
                target_var.set(str(p))
                return
            if p.is_file() and p.suffix.lower() == ".pdf":
                target_var.set(str(p))
                return
            self._append_log(f"[提示] 输入框仅支持拖入 PDF 或文件夹：{path}")
            return

        if p.is_dir():
            filename = (
                "期刊.pdf"
                if self.flow_var.get().strip() == "期刊"
                else "会议.pdf"
                if self.flow_var.get().strip() == "会议"
                else "专利.pdf"
                if self.flow_var.get().strip() == "专利"
                else "支持项目.pdf"
                if self.flow_var.get().strip() == "支持项目"
                else "奖项.pdf"
                if self.flow_var.get().strip() == "荣誉"
                else "护照.pdf"
                if self.flow_var.get().strip() == "护照"
                else "学历.pdf"
                if self.flow_var.get().strip() == "学历证明"
                else "工作证明.pdf"
                if self.flow_var.get().strip() == "工作证明"
                else "output.pdf"
            )
            target_var.set(str(p / filename))
            return
        if p.suffix.lower() == ".pdf":
            target_var.set(str(p))
            return
        self._append_log(f"[提示] 输出框仅支持拖入 PDF 或文件夹：{path}")

    def _resolve_input_as_dir(self, input_path: Path, *, tag: str) -> tuple[Path, Path | None]:
        if input_path.is_dir():
            return input_path, None
        if input_path.is_file() and input_path.suffix.lower() == ".pdf":
            temp_input_dir = Path(tempfile.mkdtemp(prefix=f"openpdf_ui_{tag}_input_"))
            shutil.copyfile(input_path, temp_input_dir / input_path.name)
            self.log_queue.put(f"[{tag} ui] 检测到单PDF输入，已临时转换为单文件夹处理：{input_path.name}")
            return temp_input_dir, temp_input_dir
        raise FileNotFoundError(f"输入路径不可用（需 PDF 或文件夹）：{input_path}")

    def _progress_set(self, value: float) -> None:
        v = max(0.0, min(100.0, float(value)))
        self._progress_value = v
        self.progress_var.set(v)
        self.progress_label.configure(text=f"{int(v)}%")

    def _progress_start(self) -> None:
        self._progress_stage_index = 0
        self._progress_stage_total = 1
        self._progress_set(1.0)

    def _progress_finish(self) -> None:
        self._progress_set(100.0)

    def _progress_update_from_log(self, line: str) -> None:
        text = (line or "").strip()
        if not text:
            return

        stage_match = re.search(r"\[(?:project\s+)?e2e\s+(\d+)/(\d+)\]", text, re.IGNORECASE)
        if stage_match:
            idx = int(stage_match.group(1))
            total = int(stage_match.group(2))
            if total > 0:
                self._progress_stage_total = total
                self._progress_stage_index = max(1, min(idx, total))
                base = (self._progress_stage_index - 1) / self._progress_stage_total
                self._progress_set(min(99.0, max(self._progress_value, base * 100.0 + 1.0)))

        file_match = re.search(r"\[file\s+(\d+)/(\d+)\]", text, re.IGNORECASE)
        if file_match and self._progress_stage_total > 0:
            cur = int(file_match.group(1))
            total = int(file_match.group(2))
            if total > 0:
                idx = max(1, self._progress_stage_index)
                ratio = max(0.0, min(1.0, cur / total))
                value = ((idx - 1) + ratio) / self._progress_stage_total * 100.0
                self._progress_set(min(99.0, max(self._progress_value, value)))

        copied_match = re.search(r"\[e2e\s+\d+/\d+\].*done", text, re.IGNORECASE)
        if copied_match and self._progress_stage_total > 0 and self._progress_stage_index > 0:
            value = (self._progress_stage_index / self._progress_stage_total) * 100.0
            self._progress_set(min(99.0, max(self._progress_value, value - 0.5)))

    def _bind_events(self) -> None:
        self.flow_var.trace_add("write", lambda *_: self._on_flow_change())
        self.action_var.trace_add("write", lambda *_: self._refresh_field_states())
        self.input_mode_var.trace_add("write", lambda *_: self._refresh_field_states())
        self.input_path_var.trace_add("write", lambda *_: self._on_input_path_change())
        self.app_config_var.trace_add("write", lambda *_: self._load_api_from_app_config())

    def _load_api_from_app_config(self) -> None:
        path = Path(self.app_config_var.get().strip() or "configs/app.yaml")
        if not path.exists():
            return
        try:
            cfg = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
        except Exception:
            return
        return

    def _ui_state_path(self) -> Path:
        return Path("runs") / "workspace" / "ui_state.json"

    def _refresh_author_history_ui(self) -> None:
        if hasattr(self, "author_combo"):
            self.author_combo.configure(values=tuple(self.author_history))
        if hasattr(self, "author_zh_combo"):
            self.author_zh_combo.configure(values=tuple(self.author_zh_history))

    def _save_ui_state(self) -> None:
        try:
            path = self._ui_state_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "api_key": self.api_key_var.get(),
                "author_value": self.author_var.get(),
                "author_zh_value": self.author_zh_var.get(),
                "author_history": self.author_history,
                "author_zh_history": self.author_zh_history,
            }
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _load_ui_state(self) -> None:
        path = self._ui_state_path()
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.api_key_var.set(str(payload.get("api_key", "")).strip())
        self.author_var.set(str(payload.get("author_value", "")).strip())
        self.author_zh_var.set(str(payload.get("author_zh_value", "")).strip())
        raw_authors = payload.get("author_history", [])
        if isinstance(raw_authors, list):
            seen: set[str] = set()
            normalized: list[str] = []
            for item in raw_authors:
                name = str(item).strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                normalized.append(name)
            self.author_history = normalized[:20]
            self._refresh_author_history_ui()
            if self.author_history and not self.author_var.get().strip():
                self.author_var.set(self.author_history[0])
        raw_author_zh = payload.get("author_zh_history", [])
        if isinstance(raw_author_zh, list):
            seen_zh: set[str] = set()
            normalized_zh: list[str] = []
            for item in raw_author_zh:
                name = str(item).strip()
                if not name or name in seen_zh:
                    continue
                seen_zh.add(name)
                normalized_zh.append(name)
            self.author_zh_history = normalized_zh[:20]
            self._refresh_author_history_ui()
            if self.author_zh_history and not self.author_zh_var.get().strip():
                self.author_zh_var.set(self.author_zh_history[0])

    def _remember_author(self, name: str) -> None:
        normalized = (name or "").strip()
        if not normalized:
            return
        self.author_history = [x for x in self.author_history if x != normalized]
        self.author_history.insert(0, normalized)
        self.author_history = self.author_history[:20]
        self._refresh_author_history_ui()
        self._save_ui_state()

    def _remember_author_zh(self, name: str) -> None:
        normalized = (name or "").strip()
        if not normalized:
            return
        self.author_zh_history = [x for x in self.author_zh_history if x != normalized]
        self.author_zh_history.insert(0, normalized)
        self.author_zh_history = self.author_zh_history[:20]
        self._refresh_author_history_ui()
        self._save_ui_state()

    def _remove_selected_author(self) -> None:
        current = self.author_var.get().strip()
        if not current:
            return
        self.author_history = [x for x in self.author_history if x != current]
        self.author_var.set("")
        self._refresh_author_history_ui()
        self._save_ui_state()

    def _remove_selected_author_zh(self) -> None:
        current = self.author_zh_var.get().strip()
        if not current:
            return
        self.author_zh_history = [x for x in self.author_zh_history if x != current]
        self.author_zh_var.set("")
        self._refresh_author_history_ui()
        self._save_ui_state()

    def _effective_app_config_path(self) -> Path:
        if self._runtime_app_config_path is not None:
            return self._runtime_app_config_path
        return Path(self.app_config_var.get().strip() or "configs/app.yaml")

    def _effective_pipeline_config_path(self, pipeline_config_path: str | Path) -> Path:
        source_path = Path(pipeline_config_path)
        return self._runtime_pipeline_config_paths.get(source_path, source_path)

    def _prepare_runtime_settings(self) -> bool:
        self._cleanup_runtime_settings()
        app_cfg_path = Path(self.app_config_var.get().strip() or "configs/app.yaml")
        if not app_cfg_path.exists():
            messagebox.showerror("配置不存在", f"应用配置不存在：{app_cfg_path}")
            return False

        api_key = self.api_key_var.get().strip()

        if not api_key:
            answer = simpledialog.askstring("API Key", "请输入 API Key：", parent=self, show="*")
            if answer is None:
                messagebox.showwarning("缺少 API Key", "未输入 API Key，任务已取消。")
                return False
            api_key = answer.strip()
            if not api_key:
                messagebox.showwarning("缺少 API Key", "API Key 不能为空。")
                return False
            self.api_key_var.set(api_key)

        llm_cfg = dict((yaml.safe_load(app_cfg_path.read_text(encoding="utf-8-sig")) or {}).get("llm", {}) or {})
        api_key_env = str(llm_cfg.get("api_key_env", "")).strip()
        if not api_key_env:
            messagebox.showerror("配置错误", f"{app_cfg_path} 缺少 llm.api_key_env，无法注入 API Key。")
            return False

        self._runtime_env_backup[api_key_env] = os.environ.get(api_key_env)
        os.environ[api_key_env] = api_key
        self._append_log(f"[api] 已注入环境变量 {api_key_env}")
        author_name = self.author_var.get().strip()
        author_zh_name = self.author_zh_var.get().strip()
        pipeline_paths = {Path(path_str) for path_str in TASK_PIPELINE_DEFAULTS.values()}
        current_pipeline_raw = self.pipeline_config_var.get().strip()
        if current_pipeline_raw:
            pipeline_paths.add(Path(current_pipeline_raw))
        for pipeline_path in pipeline_paths:
            if not pipeline_path.exists():
                continue
            try:
                pipe_cfg = yaml.safe_load(pipeline_path.read_text(encoding="utf-8-sig")) or {}
            except Exception as exc:
                messagebox.showerror("配置错误", f"流程配置读取失败：{pipeline_path}\n{exc}")
                self._cleanup_runtime_settings()
                return False
            pipe_cfg["author"] = author_name
            pipe_cfg["author_zh_rule_desc"] = author_zh_name
            fd, temp_path_str = tempfile.mkstemp(prefix=f"openpdf_pipe_{pipeline_path.stem}_", suffix=".yaml")
            os.close(fd)
            temp_path = Path(temp_path_str)
            try:
                temp_path.write_text(yaml.safe_dump(pipe_cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
            except Exception:
                temp_path.unlink(missing_ok=True)
                raise
            self._runtime_pipeline_config_paths[pipeline_path] = temp_path
        self._save_ui_state()
        return True

    def _cleanup_runtime_settings(self) -> None:
        if self._runtime_app_config_path is not None:
            try:
                self._runtime_app_config_path.unlink(missing_ok=True)
            except Exception:
                pass
            self._runtime_app_config_path = None
        if self._runtime_pipeline_config_paths:
            for path in self._runtime_pipeline_config_paths.values():
                try:
                    path.unlink(missing_ok=True)
                except Exception:
                    pass
            self._runtime_pipeline_config_paths.clear()
        if self._runtime_env_backup:
            for key, value in self._runtime_env_backup.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            self._runtime_env_backup.clear()

    def _on_flow_change(self) -> None:
        action = self.action_var.get().strip() or "e2e"
        self.task_var.set(self._resolve_task(action=action))
        if self.flow_var.get().strip() != "学术成果" and action != "assemble":
            self.action_var.set("e2e")
        self._refresh_pipeline_default()
        self._refresh_task_defaults()
        self._refresh_field_states()

    def _refresh_pipeline_default(self) -> None:
        task = self.task_var.get().strip()
        if task in TASK_PIPELINE_DEFAULTS:
            self.pipeline_config_var.set(TASK_PIPELINE_DEFAULTS[task])

    def _refresh_task_defaults(self) -> None:
        task = self.task_var.get().strip()
        defaults = TASK_IO_DEFAULTS.get(task)
        if defaults is not None:
            input_default, output_default = defaults
            current_input = self.input_path_var.get().strip()
            current_output = self.output_dir_var.get().strip()
            if not current_input or current_input == self._last_input_default:
                self.input_path_var.set(input_default)
            if not current_output or current_output == self._last_output_default:
                self.output_dir_var.set(output_default)
            self._last_input_default = input_default
            self._last_output_default = output_default

        extra_defaults = TASK_EXTRA_CONFIG_DEFAULTS.get(task, {})
        ncs_default = extra_defaults.get("ncs", "")
        ccf_default = extra_defaults.get("ccf", "")
        current_ncs = self.ncs_config_var.get().strip()
        current_ccf = self.ccf_config_var.get().strip()
        if ncs_default and (not current_ncs or current_ncs == self._last_ncs_default):
            self.ncs_config_var.set(ncs_default)
        if ccf_default and (not current_ccf or current_ccf == self._last_ccf_default):
            self.ccf_config_var.set(ccf_default)
        self._last_ncs_default = ncs_default
        self._last_ccf_default = ccf_default
        self._apply_journal_output_default()
        self._apply_conference_output_default()
        self._apply_project_output_default()
        self._apply_award_output_default()
        self._apply_patent_output_default()
        self._apply_degree_output_default()
        self._apply_work_cert_output_default()

    def _on_input_path_change(self) -> None:
        self._apply_journal_output_default()
        self._apply_conference_output_default()
        self._apply_project_output_default()
        self._apply_award_output_default()
        self._apply_patent_output_default()
        self._apply_degree_output_default()
        self._apply_work_cert_output_default()

    def _journal_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "journal":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "journal" / "outputs" / f"{folder_name}（已排序）" / "期刊.pdf")

    def _apply_journal_output_default(self) -> None:
        suggested = self._journal_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_journal_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_journal_pdf_default = suggested

    def _conference_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "conference":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "conference" / "outputs" / f"{folder_name}（已排序）" / "会议.pdf")

    def _apply_conference_output_default(self) -> None:
        suggested = self._conference_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_conference_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_conference_pdf_default = suggested

    def _project_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "project":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "project" / "outputs" / f"{folder_name}（已排序）" / "支持项目.pdf")

    def _apply_project_output_default(self) -> None:
        suggested = self._project_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_project_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_project_pdf_default = suggested

    def _award_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "award":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "award" / "outputs" / f"{folder_name}（已归档）" / "奖项.pdf")

    def _apply_award_output_default(self) -> None:
        suggested = self._award_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_award_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_award_pdf_default = suggested

    def _patent_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "patent":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "patent" / "outputs" / f"{folder_name}（已归档）" / "专利.pdf")

    def _apply_patent_output_default(self) -> None:
        suggested = self._patent_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_patent_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_patent_pdf_default = suggested

    def _degree_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "degree":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "degree" / "outputs" / folder_name / "学历.pdf")

    def _apply_degree_output_default(self) -> None:
        suggested = self._degree_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_degree_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_degree_pdf_default = suggested

    def _work_cert_default_output_pdf(self) -> str:
        if self.task_var.get().strip() != "work_cert":
            return ""
        raw = self.input_path_var.get().strip()
        if not raw:
            return ""
        input_dir = Path(raw)
        folder_name = input_dir.name.strip()
        if not folder_name or folder_name.lower() == "inbox":
            return ""
        return str(Path("runs") / "work_cert" / "outputs" / folder_name / "工作证明.pdf")

    def _apply_work_cert_output_default(self) -> None:
        suggested = self._work_cert_default_output_pdf()
        current = self.output_dir_var.get().strip()
        if suggested and (not current or current == self._last_work_cert_pdf_default or current == self._last_output_default):
            self.output_dir_var.set(suggested)
        self._last_work_cert_pdf_default = suggested

    def _academic_default_output_pdf(self) -> str:
        return str(Path("runs") / "assemble" / "学术成果.pdf")

    def _apply_academic_output_default(self) -> None:
        if self.flow_var.get().strip() != "学术成果":
            return
        current = self.academic_output_pdf_var.get().strip()
        default = self._academic_default_output_pdf()
        if not current:
            self.academic_output_pdf_var.set(default)

    def _set_academic_rows_visible(self, visible_rows: set[int]) -> None:
        for row in (0, 1, 2, 3):
            label = getattr(self.academic_frame, f"_label_{row}", None)
            entry = getattr(self.academic_frame, f"_entry_{row}", None)
            btn = getattr(self.academic_frame, f"_btn_{row}", None)
            clear_btn = getattr(self.academic_frame, f"_clear_{row}", None)
            if row in visible_rows:
                if label is not None:
                    label.grid()
                if entry is not None:
                    entry.grid()
                if btn is not None:
                    btn.grid()
                if clear_btn is not None:
                    clear_btn.grid()
            else:
                if label is not None:
                    label.grid_remove()
                if entry is not None:
                    entry.grid_remove()
                if btn is not None:
                    btn.grid_remove()
                if clear_btn is not None:
                    clear_btn.grid_remove()

    def _apply_degree_panel_defaults(self) -> None:
        if self.flow_var.get().strip() != "学历证明":
            return
        current_input = self.academic_journal_dir_var.get().strip()
        if not current_input:
            self.academic_journal_dir_var.set("runs/degree/inbox")
            current_input = self.academic_journal_dir_var.get().strip()
        current_output = self.academic_output_pdf_var.get().strip()
        if current_output:
            return
        folder_name = Path(current_input).name.strip() if current_input else ""
        if folder_name and folder_name.lower() != "inbox":
            default_pdf = Path("runs") / "degree" / "outputs" / folder_name / "学历.pdf"
        else:
            default_pdf = Path("runs") / "degree" / "outputs" / "学历.pdf"
        self.academic_output_pdf_var.set(str(default_pdf))

    def _apply_work_cert_panel_defaults(self) -> None:
        if self.flow_var.get().strip() != "工作证明":
            return
        current_input = self.academic_journal_dir_var.get().strip()
        if not current_input:
            self.academic_journal_dir_var.set("runs/work_cert/inbox")
            current_input = self.academic_journal_dir_var.get().strip()
        current_output = self.academic_output_pdf_var.get().strip()
        if current_output:
            return
        folder_name = Path(current_input).name.strip() if current_input else ""
        if folder_name and folder_name.lower() != "inbox":
            default_pdf = Path("runs") / "work_cert" / "outputs" / folder_name / "工作证明.pdf"
        else:
            default_pdf = Path("runs") / "work_cert" / "outputs" / "工作证明.pdf"
        self.academic_output_pdf_var.set(str(default_pdf))

    def _apply_project_panel_defaults(self) -> None:
        if self.flow_var.get().strip() != "支持项目":
            return
        current_input = self.academic_journal_dir_var.get().strip()
        if not current_input:
            self.academic_journal_dir_var.set("runs/project/inbox")
            current_input = self.academic_journal_dir_var.get().strip()
        current_output = self.academic_output_pdf_var.get().strip()
        if current_output:
            return
        folder_name = Path(current_input).name.strip() if current_input else ""
        if folder_name and folder_name.lower() != "inbox":
            default_pdf = Path("runs") / "project" / "outputs" / folder_name / "支持项目.pdf"
        else:
            default_pdf = Path("runs") / "project" / "outputs" / "支持项目.pdf"
        self.academic_output_pdf_var.set(str(default_pdf))

    def _apply_award_panel_defaults(self) -> None:
        if self.flow_var.get().strip() != "荣誉":
            return
        current_input = self.academic_journal_dir_var.get().strip()
        if not current_input:
            self.academic_journal_dir_var.set("runs/award/inbox")
            current_input = self.academic_journal_dir_var.get().strip()
        current_output = self.academic_output_pdf_var.get().strip()
        if current_output:
            return
        folder_name = Path(current_input).name.strip() if current_input else ""
        if folder_name and folder_name.lower() != "inbox":
            default_pdf = Path("runs") / "award" / "outputs" / folder_name / "奖项.pdf"
        else:
            default_pdf = Path("runs") / "award" / "outputs" / "奖项.pdf"
        self.academic_output_pdf_var.set(str(default_pdf))

    def _apply_passport_panel_defaults(self) -> None:
        if self.flow_var.get().strip() != "护照":
            return
        current_input = self.academic_journal_dir_var.get().strip()
        if not current_input:
            self.academic_journal_dir_var.set("runs/passport/inbox")
            current_input = self.academic_journal_dir_var.get().strip()
        current_output = self.academic_output_pdf_var.get().strip()
        if current_output:
            return
        folder_name = Path(current_input).name.strip() if current_input else ""
        if folder_name and folder_name.lower() != "inbox":
            default_pdf = Path("runs") / "passport" / "outputs" / folder_name / "护照.pdf"
        else:
            default_pdf = Path("runs") / "passport" / "outputs" / "护照.pdf"
        self.academic_output_pdf_var.set(str(default_pdf))

    def _refresh_field_states(self) -> None:
        action = self.action_var.get().strip()
        task = self._resolve_task(action=action)
        self.task_var.set(task)
        flow = self.flow_var.get().strip()
        is_academic = flow == "学术成果"
        is_simple_journal = flow == "期刊"
        is_simple_conference = flow == "会议"
        is_simple_project = flow == "支持项目"
        is_simple_award = flow == "荣誉"
        is_simple_passport = flow == "护照"
        is_simple_patent = flow == "专利"
        is_simple_degree = flow == "学历证明"
        is_simple_work_cert = flow == "工作证明"
        is_assemble = action == "assemble"
        is_router_task = task == "project_router"

        if is_assemble or is_academic or is_simple_project or is_simple_award or is_simple_passport or is_simple_degree or is_simple_work_cert:
            self.input_entry.configure(state="disabled")
            self.input_browse_btn.configure(state="disabled")
        else:
            self.input_entry.configure(state="normal")
            self.input_browse_btn.configure(state="normal")

        if is_router_task and action not in {"route", "full"}:
            self.action_var.set("route")
        if is_academic and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_journal and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_conference and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_project and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_award and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_passport and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_patent and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_degree and action != "e2e":
            self.action_var.set("e2e")
        if is_simple_work_cert and action != "e2e":
            self.action_var.set("e2e")

        if is_academic or is_simple_project or is_simple_award or is_simple_passport or is_simple_degree or is_simple_work_cert:
            self._apply_academic_output_default()
            self._apply_project_panel_defaults()
            self._apply_award_panel_defaults()
            self._apply_passport_panel_defaults()
            self._apply_degree_panel_defaults()
            self._apply_work_cert_panel_defaults()
            self.academic_frame.grid()
            self.input_type_label.grid_remove()
            self.in_mode.grid_remove()
            self.input_path_label.grid_remove()
            self.input_entry.grid_remove()
            self.input_browse_btn.grid_remove()
            self.output_dir_label.grid_remove()
            self.output_dir_entry.grid_remove()
            self.output_dir_browse_btn.grid_remove()
            self.action_label.grid_remove()
            self.action_cb.grid_remove()
            self.mode_label.grid_remove()
            self.mode_cb.grid_remove()
            self.advanced_frame.grid_remove()
        else:
            self.academic_frame.grid_remove()
            self.input_type_label.grid()
            self.in_mode.grid()
            self.input_path_label.grid()
            self.input_entry.grid()
            self.input_browse_btn.grid()
            self.output_dir_label.grid()
            self.output_dir_entry.grid()
            self.output_dir_browse_btn.grid()
            self.action_label.grid()
            self.action_cb.grid()
            self.mode_label.grid()
            self.mode_cb.grid()
            self.advanced_frame.grid()

        if is_simple_journal or is_simple_conference or is_simple_patent:
            self.input_mode_var.set("dir")
            self.input_type_label.grid_remove()
            self.in_mode.grid_remove()
            self.action_label.grid_remove()
            self.action_cb.grid_remove()
            self.mode_label.grid_remove()
            self.mode_cb.grid_remove()
            self.advanced_frame.grid_remove()
            self.output_dir_label.configure(text="结果 PDF 路径")
            self.output_dir_browse_btn.configure(text="选择")
        else:
            self.output_dir_label.configure(text="输出位置")
            self.output_dir_browse_btn.configure(text="选择")

        if is_simple_degree:
            self.academic_frame.configure(text="学历证明输入")
            self._set_academic_rows_visible({0, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="学历文件夹")
            if row3_label is not None:
                row3_label.configure(text="学历证明输出路径")
            self.academic_note_label.configure(text="将该文件夹内学历材料处理后，合并输出为一个学历 PDF。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="生成学历 PDF")
            self.degree_hint_label.grid_remove()
        elif is_simple_work_cert:
            self.academic_frame.configure(text="工作证明输入")
            self._set_academic_rows_visible({0, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="工作证明文件夹")
            if row3_label is not None:
                row3_label.configure(text="工作证明输出路径")
            self.academic_note_label.configure(text="将该文件夹内材料处理后合并为一个 PDF，并在日志末尾提示空档期情况。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="生成工作证明 PDF")
            self.degree_hint_label.grid_remove()
        elif is_simple_project:
            self.academic_frame.configure(text="支持项目输入")
            self._set_academic_rows_visible({0, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="支持项目文件夹")
            if row3_label is not None:
                row3_label.configure(text="支持项目输出路径")
            self.academic_note_label.configure(text="将该文件夹内支持项目材料处理后，合并输出为一个支持项目 PDF。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="生成支持项目 PDF")
            self.degree_hint_label.grid_remove()
        elif is_simple_award:
            self.academic_frame.configure(text="荣誉输入")
            self._set_academic_rows_visible({0, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="荣誉文件夹")
            if row3_label is not None:
                row3_label.configure(text="荣誉输出路径")
            self.academic_note_label.configure(text="将该文件夹内荣誉材料处理后，合并输出为一个奖项 PDF。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="生成奖项 PDF")
            self.degree_hint_label.grid_remove()
        elif is_simple_passport:
            self.academic_frame.configure(text="护照输入")
            self._set_academic_rows_visible({0, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="护照文件夹")
            if row3_label is not None:
                row3_label.configure(text="护照输出路径")
            self.academic_note_label.configure(text="将该文件夹内护照材料处理后，合并输出为一个护照 PDF。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="生成护照 PDF")
            self.degree_hint_label.grid_remove()
        elif is_academic:
            self.academic_frame.configure(text="学术成果输入")
            self._set_academic_rows_visible({0, 1, 2, 3})
            row0_label = getattr(self.academic_frame, "_label_0", None)
            row1_label = getattr(self.academic_frame, "_label_1", None)
            row2_label = getattr(self.academic_frame, "_label_2", None)
            row3_label = getattr(self.academic_frame, "_label_3", None)
            if row0_label is not None:
                row0_label.configure(text="期刊文件夹")
            if row1_label is not None:
                row1_label.configure(text="会议文件夹")
            if row2_label is not None:
                row2_label.configure(text="专利文件夹")
            if row3_label is not None:
                row3_label.configure(text="学术成果输出文件夹")
            self.academic_note_label.configure(text="可为空：期刊/会议/专利任一部分缺失时会自动跳过。")
            self.academic_note_label.grid()
            self.run_btn.configure(text="开始运行")
            self.degree_hint_label.grid_remove()
        else:
            self.input_path_label.configure(text="输入路径")
            self.run_btn.configure(text="开始运行")
            self.academic_note_label.grid()
            self.degree_hint_label.grid_remove()

    def _browse_input(self) -> None:
        if self.input_mode_var.get() == "pdf":
            path = filedialog.askopenfilename(title="选择 PDF 文件", filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")])
        else:
            title = (
                "选择学历文件夹"
                if self.flow_var.get().strip() == "学历证明"
                else "选择工作证明文件夹"
                if self.flow_var.get().strip() == "工作证明"
                else "选择支持项目文件夹"
                if self.flow_var.get().strip() == "支持项目"
                else "选择荣誉文件夹"
                if self.flow_var.get().strip() == "荣誉"
                else "选择护照文件夹"
                if self.flow_var.get().strip() == "护照"
                else "选择输入文件夹"
            )
            path = filedialog.askdirectory(title=title)
        if path:
            self.input_path_var.set(path)

    def _browse_output_dir(self) -> None:
        if self.flow_var.get().strip() in {"期刊", "会议", "支持项目", "荣誉", "护照", "专利", "学历证明", "工作证明"}:
            flow = self.flow_var.get().strip()
            default_name = (
                "期刊.pdf"
                if flow == "期刊"
                else "会议.pdf"
                if flow == "会议"
                else "支持项目.pdf"
                if flow == "支持项目"
                else "奖项.pdf"
                if flow == "荣誉"
                else "护照.pdf"
                if flow == "护照"
                else "专利.pdf"
                if flow == "专利"
                else "学历.pdf"
                if flow == "学历证明"
                else "工作证明.pdf"
            )
            path = filedialog.asksaveasfilename(
                title=(
                    "选择学历 PDF 输出路径"
                    if flow == "学历证明"
                    else "选择工作证明 PDF 输出路径"
                    if flow == "工作证明"
                    else "选择成品 PDF 输出路径"
                ),
                defaultextension=".pdf",
                initialfile=default_name,
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        elif self.flow_var.get().strip() == "学术成果":
            path = filedialog.askdirectory(title="选择学术成果输出文件夹")
        else:
            path = filedialog.askdirectory(title="选择输出目录")
        if path:
            self.output_dir_var.set(path)

    def _browse_app_config(self) -> None:
        path = filedialog.askopenfilename(title="选择应用配置", filetypes=[("YAML", "*.yaml *.yml"), ("所有文件", "*.*")])
        if path:
            self.app_config_var.set(path)

    def _browse_pipeline_config(self) -> None:
        path = filedialog.askopenfilename(title="选择流程配置", filetypes=[("YAML", "*.yaml *.yml"), ("所有文件", "*.*")])
        if path:
            self.pipeline_config_var.set(path)

    def _browse_router_config(self) -> None:
        path = filedialog.askopenfilename(title="选择路由配置", filetypes=[("YAML", "*.yaml *.yml"), ("所有文件", "*.*")])
        if path:
            self.router_config_var.set(path)

    def _browse_json_input(self) -> None:
        path = filedialog.askopenfilename(title="选择提取 JSON", filetypes=[("JSON", "*.json"), ("所有文件", "*.*")])
        if path:
            self.json_input_var.set(path)

    def _browse_json_dir(self) -> None:
        path = filedialog.askdirectory(title="选择提取 JSON 目录")
        if path:
            self.json_dir_var.set(path)

    def _browse_ncs_config(self) -> None:
        path = filedialog.askopenfilename(title="选择 NCS 配置", filetypes=[("YAML", "*.yaml *.yml"), ("所有文件", "*.*")])
        if path:
            self.ncs_config_var.set(path)

    def _browse_ccf_config(self) -> None:
        path = filedialog.askopenfilename(title="选择 CCF 配置", filetypes=[("YAML", "*.yaml *.yml"), ("所有文件", "*.*")])
        if path:
            self.ccf_config_var.set(path)

    def _browse_assemble_journal(self) -> None:
        path = filedialog.askdirectory(title="选择期刊结果目录")
        if path:
            self.journal_results_dir_var.set(path)

    def _browse_assemble_conference(self) -> None:
        path = filedialog.askdirectory(title="选择会议结果目录")
        if path:
            self.conference_results_dir_var.set(path)

    def _browse_assemble_patent(self) -> None:
        path = filedialog.askdirectory(title="选择专利结果目录")
        if path:
            self.patent_results_dir_var.set(path)

    def _browse_academic_journal_dir(self) -> None:
        title = (
            "选择学历 PDF 文件夹"
            if self.flow_var.get().strip() == "学历证明"
            else "选择工作证明 PDF 文件夹"
            if self.flow_var.get().strip() == "工作证明"
            else "选择护照 PDF 文件夹"
            if self.flow_var.get().strip() == "护照"
            else "选择荣誉 PDF 文件夹"
            if self.flow_var.get().strip() == "荣誉"
            else "选择支持项目 PDF 文件夹"
            if self.flow_var.get().strip() == "支持项目"
            else "选择期刊 PDF 文件夹"
        )
        path = filedialog.askdirectory(title=title)
        if path:
            self.academic_journal_dir_var.set(path)

    def _browse_academic_conference_dir(self) -> None:
        path = filedialog.askdirectory(title="选择会议 PDF 文件夹")
        if path:
            self.academic_conference_dir_var.set(path)

    def _browse_academic_patent_dir(self) -> None:
        path = filedialog.askdirectory(title="选择专利 PDF 文件夹")
        if path:
            self.academic_patent_dir_var.set(path)

    def _browse_academic_output_pdf(self) -> None:
        if self.flow_var.get().strip() == "学历证明":
            path = filedialog.asksaveasfilename(
                title="选择学历 PDF 输出路径",
                defaultextension=".pdf",
                initialfile="学历.pdf",
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        elif self.flow_var.get().strip() == "护照":
            path = filedialog.asksaveasfilename(
                title="选择护照 PDF 输出路径",
                defaultextension=".pdf",
                initialfile="护照.pdf",
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        elif self.flow_var.get().strip() == "荣誉":
            path = filedialog.asksaveasfilename(
                title="选择荣誉 PDF 输出路径",
                defaultextension=".pdf",
                initialfile="奖项.pdf",
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        elif self.flow_var.get().strip() == "支持项目":
            path = filedialog.asksaveasfilename(
                title="选择支持项目 PDF 输出路径",
                defaultextension=".pdf",
                initialfile="支持项目.pdf",
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        elif self.flow_var.get().strip() == "工作证明":
            path = filedialog.asksaveasfilename(
                title="选择工作证明 PDF 输出路径",
                defaultextension=".pdf",
                initialfile="工作证明.pdf",
                filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
            )
        else:
            path = filedialog.askdirectory(title="选择学术成果输出文件夹")
        if path:
            if self.flow_var.get().strip() == "学术成果":
                self.academic_output_pdf_var.set(str(Path(path) / "学术成果.pdf"))
            else:
                self.academic_output_pdf_var.set(path)

    def _start_run(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("正在执行", "当前已有任务在运行。")
            return

        if self.flow_var.get().strip() == "期刊":
            self._start_journal_run()
            return
        if self.flow_var.get().strip() == "会议":
            self._start_conference_run()
            return
        if self.flow_var.get().strip() == "支持项目":
            self._start_project_run()
            return
        if self.flow_var.get().strip() == "护照":
            self._start_passport_run()
            return
        if self.flow_var.get().strip() == "荣誉":
            self._start_award_run()
            return
        if self.flow_var.get().strip() == "专利":
            self._start_patent_run()
            return
        if self.flow_var.get().strip() == "学历证明":
            self._start_degree_run()
            return
        if self.flow_var.get().strip() == "工作证明":
            self._start_work_cert_run()
            return
        if self.flow_var.get().strip() == "学术成果":
            self._start_academic_run()
            return

        if not self._prepare_runtime_settings():
            return
        cmd = self._build_command()
        if cmd is None:
            self._cleanup_runtime_settings()
            return
        self._append_log(f"> {' '.join(cmd)}")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(target=self._run_command_worker, args=(cmd,), daemon=True)
        self.worker.start()

    def _start_journal_run(self) -> None:
        input_dir = self.input_path_var.get().strip()
        output_pdf = self.output_dir_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择期刊 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择成品 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行期刊流程：extract -> render -> sort")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_journal_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_conference_run(self) -> None:
        input_dir = self.input_path_var.get().strip()
        output_pdf = self.output_dir_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择会议 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择成品 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行会议流程：extract -> render -> sort")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_conference_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_patent_run(self) -> None:
        input_dir = self.input_path_var.get().strip()
        output_pdf = self.output_dir_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择专利 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择成品 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行专利流程：extract -> render -> finalize")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_patent_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_project_run(self) -> None:
        input_dir = self.academic_journal_dir_var.get().strip()
        output_pdf = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择支持项目 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择成品 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行支持项目流程：extract -> render -> sort")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_project_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_award_run(self) -> None:
        input_dir = self.academic_journal_dir_var.get().strip()
        output_pdf = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择荣誉 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择成品 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行荣誉流程：extract -> render -> finalize")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_award_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_passport_run(self) -> None:
        input_dir = self.academic_journal_dir_var.get().strip()
        output_pdf = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择护照 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择护照 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行护照流程：extract -> render")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_passport_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_degree_run(self) -> None:
        input_dir = self.academic_journal_dir_var.get().strip()
        output_pdf = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择学历 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择结果 PDF 输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行学历流程：extract -> render")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_degree_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _start_work_cert_run(self) -> None:
        input_dir = self.academic_journal_dir_var.get().strip()
        output_pdf = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return
        if not input_dir:
            messagebox.showerror("缺少输入", "请选择工作证明 PDF 文件夹。")
            return
        if not output_pdf:
            messagebox.showerror("缺少输出", "请选择工作证明输出路径。")
            return
        if not self._prepare_runtime_settings():
            return
        self._append_log("> 开始执行工作证明流程：extract -> render -> sort")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_work_cert_flow_worker,
            args=(Path(input_dir), Path(output_pdf), author_name),
            daemon=True,
        )
        self.worker.start()

    def _ensure_author_hint(self) -> str | None:
        author_name = self.author_var.get().strip()
        if not author_name:
            answer = simpledialog.askstring("作者原名", "请输入作者原名：", parent=self)
            if answer is None:
                return None
            author_name = answer.strip()
            if not author_name:
                messagebox.showwarning("缺少作者原名", "作者原名不能为空。")
                return None
            self.author_var.set(author_name)

        author_zh_name = self.author_zh_var.get().strip()
        if not author_zh_name:
            answer = simpledialog.askstring("作者中文名", "请输入作者中文名：", parent=self)
            if answer is None:
                return None
            author_zh_name = answer.strip()
            if not author_zh_name:
                messagebox.showwarning("缺少作者中文名", "作者中文名不能为空。")
                return None
            self.author_zh_var.set(author_zh_name)

        self._remember_author(author_name)
        self._remember_author_zh(author_zh_name)
        self._save_ui_state()
        return author_name

    def _start_academic_run(self) -> None:
        journal_dir = self.academic_journal_dir_var.get().strip()
        conference_dir = self.academic_conference_dir_var.get().strip()
        patent_dir = self.academic_patent_dir_var.get().strip()
        output_dir = self.academic_output_pdf_var.get().strip()
        author_name = self._ensure_author_hint()
        if author_name is None:
            return

        if not any((journal_dir, conference_dir, patent_dir)):
            messagebox.showerror("缺少输入", "请至少填写一个输入文件夹（期刊/会议/专利）。")
            return
        if not output_dir:
            messagebox.showerror("缺少输出", "请选择学术成果输出文件夹。")
            return
        if not self._prepare_runtime_settings():
            return

        output_pdf = Path(output_dir)
        if output_pdf.suffix.lower() != ".pdf":
            output_pdf = output_pdf / "学术成果.pdf"
        self._append_log("> 开始执行学术成果流程：期刊 -> 会议 -> 专利 -> 汇编")
        self._progress_start()
        self.run_btn.configure(state="disabled")
        self.worker = threading.Thread(
            target=self._run_academic_flow_worker,
            args=(
                Path(journal_dir) if journal_dir else None,
                Path(conference_dir) if conference_dir else None,
                Path(patent_dir) if patent_dir else None,
                output_pdf,
                self._effective_app_config_path(),
                False,
                author_name,
            ),
            daemon=True,
        )
        self.worker.start()

    def _build_command(self) -> list[str] | None:
        action = self.action_var.get().strip() or "full"
        task = self._resolve_task(action=action)
        self.task_var.set(task)
        input_path = self.input_path_var.get().strip()
        output_dir = self.output_dir_var.get().strip()

        cmd: list[str] = [sys.executable, "-u", "-m", "openpdf.main", "--task", task, "--action", action]

        if action != "assemble":
            if not input_path:
                messagebox.showerror("缺少输入", "请输入输入路径。")
                return None
            if self.input_mode_var.get() == "pdf":
                cmd.extend(["--input-pdf", input_path])
            else:
                cmd.extend(["--input-dir", input_path])

        if output_dir:
            cmd.extend(["--output-dir", output_dir])

        author = self.author_var.get().strip()
        if author:
            cmd.extend(["--author-name", author])

        app_cfg = str(self._effective_app_config_path()).strip()
        if app_cfg:
            cmd.extend(["--app-config", app_cfg])

        if task != "project_router":
            pipeline_cfg = str(self._effective_pipeline_config_path(self.pipeline_config_var.get().strip())).strip()
            if pipeline_cfg:
                cmd.extend(["--pipeline-config", pipeline_cfg])

        router_cfg = self.router_config_var.get().strip()
        if router_cfg:
            cmd.extend(["--router-config", router_cfg])

        mode = self.mode_var.get().strip()
        if mode:
            cmd.extend(["--mode", mode])

        json_input = self.json_input_var.get().strip()
        if json_input:
            cmd.extend(["--json-input", json_input])
        json_dir = self.json_dir_var.get().strip()
        if json_dir:
            cmd.extend(["--json-dir", json_dir])

        ncs_cfg = self.ncs_config_var.get().strip()
        if ncs_cfg:
            cmd.extend(["--ncs-config", ncs_cfg])
        ccf_cfg = self.ccf_config_var.get().strip()
        if ccf_cfg:
            cmd.extend(["--ccf-config", ccf_cfg])

        if action == "assemble":
            journal_dir = self.journal_results_dir_var.get().strip()
            conference_dir = self.conference_results_dir_var.get().strip()
            patent_dir = self.patent_results_dir_var.get().strip()
            if not output_dir:
                messagebox.showerror("缺少输出", "汇编模式必须指定输出目录。")
                return None
            if not any((journal_dir, conference_dir, patent_dir)):
                messagebox.showerror("缺少汇编输入", "请至少填写一个：期刊/会议/专利结果目录。")
                return None
            if journal_dir:
                cmd.extend(["--journal-results-dir", journal_dir])
            if conference_dir:
                cmd.extend(["--conference-results-dir", conference_dir])
            if patent_dir:
                cmd.extend(["--patent-results-dir", patent_dir])
        return cmd

    def _resolve_task(self, *, action: str) -> str:
        flow = self.flow_var.get().strip() or FLOW_CHOICES[0]
        if flow == "支持项目" and action == "route":
            return "project_router"
        return FLOW_TO_TASK_DEFAULT.get(flow, "journal")

    def _run_command_worker(self, cmd: list[str]) -> None:
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=os.environ.copy(),
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self.log_queue.put(line.rstrip("\n"))
            code = self.proc.wait()
            self.log_queue.put(f"[exit] code={code}")
        except Exception as exc:
            self.log_queue.put(f"[error] {exc}")
        finally:
            self.proc = None
            self.log_queue.put("[[RUN_DONE]]")

    class _QueueWriter:
        def __init__(self, app: "OpenPDFTkApp") -> None:
            self.app = app
            self.buf = ""

        def write(self, data: str) -> int:
            if not data:
                return 0
            self.buf += data
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                if line.strip():
                    self.app.log_queue.put(line.rstrip("\r"))
            return len(data)

        def flush(self) -> None:
            if self.buf.strip():
                self.app.log_queue.put(self.buf.rstrip("\r"))
            self.buf = ""

    def _ask_in_worker(self, prompt: str) -> str:
        event = threading.Event()
        holder: dict[str, str] = {}
        self.log_queue.put(f"[ui] waiting for input: {prompt}")
        self.log_queue.put(("ASK", prompt, event, holder))
        event.wait()
        return holder.get("answer", "")

    def _extract_bracket_text(self, prompt: str) -> str:
        text = str(prompt or "")
        candidates = re.findall(r"\[([^\[\]]+)\]", text)
        if not candidates:
            return ""
        return str(candidates[-1]).strip()

    def _askstring_with_copy(self, prompt: str) -> str:
        prompt_text = str(prompt or "")
        lower_prompt = prompt_text.lower()
        copy_text = ""
        if ("impact factor" in lower_prompt) or ("影响因子" in prompt_text):
            copy_text = self._extract_bracket_text(prompt_text)

        if not copy_text:
            answer = simpledialog.askstring("请输入", prompt_text, parent=self)
            return answer if answer is not None else ""

        dlg = tk.Toplevel(self)
        dlg.title("输入影响因子")
        dlg.transient(self)
        dlg.grab_set()
        dlg.resizable(False, False)

        body = ttk.Frame(dlg, padding=12)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)

        ttk.Label(body, text=prompt_text, wraplength=560, justify="left").grid(row=0, column=0, sticky="w")

        ttk.Label(body, text="期刊名").grid(row=1, column=0, sticky="w", pady=(10, 0))
        title_box = ttk.Entry(body)
        title_box.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        title_box.insert(0, copy_text)
        title_box.configure(state="readonly")

        def copy_title() -> None:
            self.clipboard_clear()
            self.clipboard_append(copy_text)
            self.update_idletasks()

        ttk.Button(body, text="复制期刊名", command=copy_title).grid(row=3, column=0, sticky="w", pady=(6, 0))

        ttk.Label(body, text="影响因子").grid(row=4, column=0, sticky="w", pady=(10, 0))
        answer_var = tk.StringVar()
        answer_entry = ttk.Entry(body, textvariable=answer_var)
        answer_entry.grid(row=5, column=0, sticky="ew", pady=(4, 0))

        actions = ttk.Frame(body)
        actions.grid(row=6, column=0, sticky="e", pady=(12, 0))
        result: dict[str, str] = {"value": ""}

        def submit() -> None:
            result["value"] = answer_var.get().strip()
            dlg.destroy()

        def cancel() -> None:
            result["value"] = ""
            dlg.destroy()

        ttk.Button(actions, text="取消", command=cancel).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(actions, text="确定", command=submit).pack(side=tk.LEFT)

        answer_entry.focus_set()
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: cancel())
        self.wait_window(dlg)
        return result["value"]

    def _askstring_with_copy_v2(self, prompt: str) -> str:
        prompt_text = str(prompt or "")
        lower_prompt = prompt_text.lower()
        is_if_prompt = ("impact factor" in lower_prompt) or ("影响因子" in prompt_text)
        is_conf_prompt = (
            ("conference time" in lower_prompt)
            or ("conference location" in lower_prompt)
            or ("会议时间" in prompt_text)
            or ("会议地点" in prompt_text)
            or ("请输入会议" in prompt_text)
        )
        copy_text = self._extract_bracket_text(prompt_text) if (is_if_prompt or is_conf_prompt) else ""
        if not copy_text:
            answer = simpledialog.askstring("请输入", prompt_text, parent=self)
            return answer if answer is not None else ""

        dlg = tk.Toplevel(self)
        dlg.transient(self)
        dlg.grab_set()
        dlg.resizable(False, False)
        if is_conf_prompt:
            dlg.title("输入会议信息")
            copy_label = "会议名"
            copy_btn_text = "复制会议名"
            answer_label = "输入内容"
        else:
            dlg.title("输入影响因子")
            copy_label = "期刊名"
            copy_btn_text = "复制期刊名"
            answer_label = "影响因子"

        body = ttk.Frame(dlg, padding=12)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=prompt_text, wraplength=560, justify="left").grid(row=0, column=0, sticky="w")
        ttk.Label(body, text=copy_label).grid(row=1, column=0, sticky="w", pady=(10, 0))

        title_box = ttk.Entry(body)
        title_box.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        title_box.insert(0, copy_text)
        title_box.configure(state="readonly")

        def copy_title() -> None:
            self.clipboard_clear()
            self.clipboard_append(copy_text)
            self.update_idletasks()

        ttk.Button(body, text=copy_btn_text, command=copy_title).grid(row=3, column=0, sticky="w", pady=(6, 0))
        ttk.Label(body, text=answer_label).grid(row=4, column=0, sticky="w", pady=(10, 0))

        answer_var = tk.StringVar()
        answer_entry = ttk.Entry(body, textvariable=answer_var)
        answer_entry.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        actions = ttk.Frame(body)
        actions.grid(row=6, column=0, sticky="e", pady=(12, 0))
        result: dict[str, str] = {"value": ""}

        def submit() -> None:
            result["value"] = answer_var.get().strip()
            dlg.destroy()

        def cancel() -> None:
            result["value"] = ""
            dlg.destroy()

        ttk.Button(actions, text="取消", command=cancel).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(actions, text="确定", command=submit).pack(side=tk.LEFT)

        dlg.update_idletasks()
        try:
            self.update_idletasks()
            px = self.winfo_rootx()
            py = self.winfo_rooty()
            pw = self.winfo_width()
            ph = self.winfo_height()
            dw = dlg.winfo_reqwidth()
            dh = dlg.winfo_reqheight()
            x = px + max((pw - dw) // 2, 0)
            y = py + max((ph - dh) // 2, 0)
            dlg.geometry(f"+{x}+{y}")
        except Exception:
            pass

        answer_entry.focus_set()
        dlg.bind("<Return>", lambda _e: submit())
        dlg.bind("<Escape>", lambda _e: cancel())
        self.wait_window(dlg)
        return result["value"]

    def _run_academic_flow_worker(
        self,
        journal_dir: Path | None,
        conference_dir: Path | None,
        patent_dir: Path | None,
        output_pdf: Path,
        app_config_path: Path,
        use_mock: bool,
        author_name: str,
    ) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_academic_"))
        temp_input_dirs: list[Path] = []
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end, run_journal_folder_render
            from openpdf.sorting import run_jcp_assemble

            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            output_root.mkdir(parents=True, exist_ok=True)
            result_dirs: dict[str, Path] = {}

            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                def run_one(tag: str, in_dir: Path | None, pipeline_cfg: str, ncs_cfg: str | None) -> None:
                    if in_dir is None:
                        print(f"[学术成果] 跳过 {tag}：未提供文件夹")
                        return
                    try:
                        in_dir, temp_dir = self._resolve_input_as_dir(in_dir, tag=f"academic_{tag}")
                        if temp_dir is not None:
                            temp_input_dirs.append(temp_dir)
                    except Exception as exc:
                        print(f"[学术成果] 跳过 {tag}：{exc}")
                        return
                    if not in_dir.exists():
                        print(f"[学术成果] 跳过 {tag}：路径不存在 -> {in_dir}")
                        return
                    if not list(in_dir.glob("*.pdf")):
                        print(f"[学术成果] 跳过 {tag}：无 PDF 文件 -> {in_dir}")
                        return

                    print(f"[学术成果] 开始处理 {tag} -> {in_dir}")
                    try:
                        summary = run_journal_folder_end_to_end(
                            input_dir=in_dir,
                            output_dir=output_root / tag,
                            author_name=author_name,
                            app_config_path=app_config_path,
                            pipeline_config_path=Path(pipeline_cfg),
                            use_mock=use_mock,
                            ncs_config_path=ncs_cfg,
                        )
                    except Exception as exc:
                        print(f"[学术成果] {tag} 失败：{exc}")
                        return

                    final_pdf = str(summary.get("final_pdf", "")).strip()
                    if not final_pdf:
                        print(f"[学术成果] {tag} 未产出 final_pdf，跳过汇编")
                        return
                    result_dirs[tag] = Path(final_pdf).parent
                    print(f"[学术成果] {tag} 完成：{result_dirs[tag]}")

                run_one("journal", journal_dir, str(self._effective_pipeline_config_path("configs/pipeline.journal.yaml")), (self.ncs_config_var.get().strip() or None))
                run_one("conference", conference_dir, str(self._effective_pipeline_config_path("configs/pipeline.conference.yaml")), (self.ccf_config_var.get().strip() or None))
                run_one("patent", patent_dir, str(self._effective_pipeline_config_path("configs/pipeline.patent.yaml")), None)

                if not result_dirs:
                    raise RuntimeError("没有可用于汇编的结果。")

                print("[学术成果] 开始汇编成品 PDF")
                assembled = run_jcp_assemble(
                    journal_dir=result_dirs.get("journal"),
                    conference_dir=result_dirs.get("conference"),
                    patent_dir=result_dirs.get("patent"),
                    output_dir=output_root / "academic_assemble",
                )
                merged_pdf = Path(str(assembled.get("merged_pdf", "")))
                output_pdf.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(merged_pdf, output_pdf)
                print(f"[学术成果] 完成：{output_pdf}")
        except Exception:
            self.log_queue.put("[error] 学术成果流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            for d in temp_input_dirs:
                shutil.rmtree(d, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_journal_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_journal_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end, run_journal_folder_render

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="journal")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                summary = run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.journal.yaml"),
                    use_mock=False,
                    ncs_config_path=(self.ncs_config_var.get().strip() or "configs/ncs_journals.yaml"),
                )
                final_pdf = Path(str(summary.get("final_pdf", "")).strip())
                if not final_pdf.exists():
                    raise RuntimeError("期刊流程已完成，但未找到最终成品 PDF。")
                if final_pdf.resolve() != output_pdf.resolve():
                    output_pdf.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(final_pdf, output_pdf)
                    print(f"[journal ui] copied final pdf -> {output_pdf}")
                else:
                    print(f"[journal ui] final pdf -> {final_pdf}")
        except Exception:
            self.log_queue.put("[error] 期刊流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_conference_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_conference_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="conference")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                summary = run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.conference.yaml"),
                    use_mock=False,
                    ncs_config_path=(self.ccf_config_var.get().strip() or "configs/ccf_conference.yaml"),
                )
                final_pdf = Path(str(summary.get("final_pdf", "")).strip())
                if not final_pdf.exists():
                    raise RuntimeError("会议流程已完成，但未找到最终成品 PDF。")
                if final_pdf.resolve() != output_pdf.resolve():
                    output_pdf.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(final_pdf, output_pdf)
                    print(f"[conference ui] copied final pdf -> {output_pdf}")
                else:
                    print(f"[conference ui] final pdf -> {final_pdf}")
        except Exception:
            self.log_queue.put("[error] 会议流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_patent_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_patent_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="patent")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                summary = run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.patent.yaml"),
                    use_mock=False,
                )
                final_pdf = Path(str(summary.get("final_pdf", "")).strip())
                if not final_pdf.exists():
                    raise RuntimeError("专利流程已完成，但未找到最终成品 PDF。")
                if final_pdf.resolve() != output_pdf.resolve():
                    output_pdf.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(final_pdf, output_pdf)
                    print(f"[patent ui] copied final pdf -> {output_pdf}")
                else:
                    print(f"[patent ui] final pdf -> {final_pdf}")
        except Exception:
            self.log_queue.put("[error] 专利流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_award_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_award_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="award")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                summary = run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.award.yaml"),
                    use_mock=False,
                )
                final_pdf = Path(str(summary.get("final_pdf", "")).strip())
                if not final_pdf.exists():
                    raise RuntimeError("荣誉流程已完成，但未找到最终成品 PDF。")
                if final_pdf.resolve() != output_pdf.resolve():
                    output_pdf.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(final_pdf, output_pdf)
                    print(f"[award ui] copied final pdf -> {output_pdf}")
                else:
                    print(f"[award ui] final pdf -> {final_pdf}")
        except Exception:
            self.log_queue.put("[error] 荣誉流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_passport_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_passport_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="passport")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.passport.yaml"),
                    use_mock=False,
                )
                self._merge_passport_outputs(input_dir=input_dir, output_root=output_root, output_pdf=output_pdf)
                print(f"[passport ui] final pdf -> {output_pdf}")
        except Exception:
            self.log_queue.put("[error] 护照流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_project_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_project_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end
            from openpdf.project_router import route_project_folder

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="project")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                route_summary = route_project_folder(
                    input_dir=input_dir,
                    output_dir=output_root,
                    app_config_path=self._effective_app_config_path(),
                    router_config_path=Path(self.router_config_var.get().strip() or "configs/pipeline.project.yaml"),
                    use_mock=False,
                )
                print(
                    f"[project ui] route done: done={route_summary.get('done', 0)} "
                    f"failed={route_summary.get('failed', 0)}"
                )
                routed_dir = output_root / f"{input_dir.name}（已分流）"
                summary = run_journal_folder_end_to_end(
                    input_dir=routed_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.project.yaml"),
                    use_mock=False,
                )
                final_pdf = Path(str(summary.get("final_pdf", "")).strip())
                if not final_pdf.exists():
                    raise RuntimeError("支持项目流程已完成，但未找到最终成品 PDF。")
                if final_pdf.resolve() != output_pdf.resolve():
                    output_pdf.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(final_pdf, output_pdf)
                    print(f"[project ui] copied final pdf -> {output_pdf}")
                else:
                    print(f"[project ui] final pdf -> {final_pdf}")
        except Exception:
            self.log_queue.put("[error] 支持项目流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_degree_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_degree_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="degree")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.degree.yaml"),
                    use_mock=False,
                )
                self._merge_degree_outputs(input_dir=input_dir, output_root=output_root, output_pdf=output_pdf)
                print(f"[degree ui] final pdf -> {output_pdf}")
        except Exception:
            self.log_queue.put("[error] 学历流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _run_work_cert_flow_worker(self, input_dir: Path, output_pdf: Path, author_name: str) -> None:
        writer = self._QueueWriter(self)
        old_input = builtins.input
        output_root = Path(tempfile.mkdtemp(prefix="openpdf_ui_work_cert_"))
        temp_input_dir: Path | None = None
        try:
            from openpdf.orchestrator import run_journal_folder_end_to_end, run_journal_folder_render
            from openpdf.sorting import run_work_cert_folder_sort

            input_dir, temp_input_dir = self._resolve_input_as_dir(input_dir, tag="work_cert")
            builtins.input = lambda prompt="": self._ask_in_worker(str(prompt))
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                run_journal_folder_end_to_end(
                    input_dir=input_dir,
                    output_dir=output_root,
                    author_name=author_name,
                    app_config_path=self._effective_app_config_path(),
                    pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.work_cert.yaml"),
                    use_mock=False,
                )
                skipped = self._collect_work_cert_skipped(input_dir=input_dir, output_root=output_root)
                if skipped:
                    auto_fixed = 0
                    for item in skipped:
                        json_file = str(item.get("json_file", "")).strip()
                        if not json_file:
                            continue
                        if self._auto_fill_work_cert_precise_dates(json_path=output_root / json_file):
                            auto_fixed += 1
                    if auto_fixed:
                        self.log_queue.put(f"[work_cert ui] 自动补全精确日期 {auto_fixed} 份，正在重绘并重排。")
                        run_journal_folder_render(
                            input_dir=input_dir,
                            json_dir=output_root,
                            output_dir=output_root,
                            app_config_path=self._effective_app_config_path(),
                            pipeline_config_path=self._effective_pipeline_config_path("configs/pipeline.work_cert.yaml"),
                        )
                        run_work_cert_folder_sort(
                            input_dir=input_dir,
                            json_dir=output_root,
                            output_dir=output_root,
                            app_config_path=self._effective_app_config_path(),
                        )
                        skipped = self._collect_work_cert_skipped(input_dir=input_dir, output_root=output_root)
                    if skipped:
                        self.log_queue.put(f"[work_cert ui] WARN 仍有 {len(skipped)} 份材料无法自动补全精确日期。")
                self._merge_work_cert_outputs(input_dir=input_dir, output_root=output_root, output_pdf=output_pdf)
                gap_lines = self._read_work_cert_gap_lines(input_dir=input_dir, output_root=output_root)
                if gap_lines:
                    self.log_queue.put(("COLOR", "[工作证明空档期提醒] 发现空档期：", "warn"))
                    for line in gap_lines:
                        self.log_queue.put(("COLOR", f"  {line}", "warn"))
                else:
                    self.log_queue.put(("COLOR", "[工作证明空档期提醒] 未发现超过3个月的空档期。", "ok"))
                print(f"[work_cert ui] final pdf -> {output_pdf}")
        except Exception:
            self.log_queue.put("[error] 工作证明流程执行失败")
            self.log_queue.put(traceback.format_exc())
        finally:
            shutil.rmtree(output_root, ignore_errors=True)
            if temp_input_dir is not None:
                shutil.rmtree(temp_input_dir, ignore_errors=True)
            builtins.input = old_input
            self.log_queue.put("[[RUN_DONE]]")

    def _collect_work_cert_skipped(self, *, input_dir: Path, output_root: Path) -> list[dict[str, str]]:
        from openpdf.yaml_io import load_yaml

        app_cfg = load_yaml(self.app_config_var.get().strip() or "configs/app.yaml")
        sorted_suffix = str(app_cfg.get("output", {}).get("sorted_dir_suffix", "（已排序）"))
        ranking_json = output_root / f"{input_dir.name}{sorted_suffix}" / "work_cert_ranking.json"
        if not ranking_json.exists():
            return []
        try:
            payload = json.loads(ranking_json.read_text(encoding="utf-8"))
        except Exception:
            return []
        raw = payload.get("skipped", [])
        return [item for item in raw if isinstance(item, dict)]

    def _auto_fill_work_cert_precise_dates(self, *, json_path: Path) -> bool:
        if not json_path.exists():
            return False
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        items = payload.get("items", [])
        if not isinstance(items, list):
            return False

        entry_date = ""
        end_date = ""
        employer_name = ""
        job_title = ""
        corpus_parts = [json_path.stem]

        for item in items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "")).strip().lower()
            text_raw = str(item.get("text_zh") or item.get("text") or item.get("text_en") or "").strip()
            if text_raw:
                corpus_parts.append(text_raw)
            enrich = dict(item.get("enrichment", {}) or {})
            summary = str(enrich.get("work_cert_summary", "")).strip()
            if summary:
                corpus_parts.append(summary)
            e1 = self._normalize_cn_precise_date(str(enrich.get("summary_entry_date", "")).strip())
            e2 = self._normalize_cn_precise_date(str(enrich.get("summary_end_date", "")).strip())
            if e1 and not entry_date:
                entry_date = e1
            if e2 and not end_date:
                end_date = e2
            d1, d2 = self._extract_precise_dates_from_text(summary or text_raw)
            if d1 and not entry_date:
                entry_date = d1
            if d2 and not end_date:
                end_date = d2
            if label == "employer" and text_raw and not employer_name:
                employer_name = text_raw
            if label == "job title" and text_raw and not job_title:
                job_title = text_raw

        if not (entry_date and end_date):
            y1, y2 = self._extract_year_range("\n".join(corpus_parts))
            if y1 and y2:
                entry_date = entry_date or f"{y1}年1月1日"
                end_date = end_date or f"{y2}年12月31日"

        if not (entry_date and end_date):
            entry_date, end_date = self._random_three_month_tenure()
            self.log_queue.put(f"[work_cert ui] WARN {json_path.name} 缺少精确日期，已随机补全为 {entry_date} 至 {end_date}")

        if not (entry_date and end_date):
            return False

        body = ""
        if employer_name and job_title:
            body = f"在{employer_name}担任{job_title}"
        elif employer_name:
            body = f"在{employer_name}任职"
        elif job_title:
            body = f"担任{job_title}"
        summary_text = f"{entry_date}至{end_date}{body}"

        for item in items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "")).strip().lower()
            if label not in {"employee name", "employer", "job title", "time information"}:
                continue
            enrich = dict(item.get("enrichment", {}) or {})
            enrich["work_cert_summary"] = summary_text
            enrich["summary_entry_date"] = entry_date
            enrich["summary_end_date"] = end_date
            item["enrichment"] = enrich

        payload["items"] = items
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return True

    def _normalize_cn_precise_date(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            return ""
        m_cn = re.search(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})年(\d{1,2})月(\d{1,2})日(?!\d)", s)
        if m_cn:
            year = int(m_cn.group(1))
            month = int(m_cn.group(2))
            day = int(m_cn.group(3))
            try:
                _ = dt.date(year, month, day)
                return f"{year}年{month}月{day}日"
            except Exception:
                return ""
        m_iso = re.search(r"(?<!\d)(19\d{2}|20\d{2}|21\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s)
        if m_iso:
            year = int(m_iso.group(1))
            month = int(m_iso.group(2))
            day = int(m_iso.group(3))
            try:
                _ = dt.date(year, month, day)
                return f"{year}年{month}月{day}日"
            except Exception:
                return ""
        return ""

    def _extract_precise_dates_from_text(self, text: str) -> tuple[str, str]:
        s = (text or "").strip()
        if not s:
            return "", ""
        pattern = r"(?<!\d)(?:19\d{2}|20\d{2}|21\d{2})[年./-]\d{1,2}[月./-]\d{1,2}日?(?!\d)"
        dates: list[str] = []
        for match in re.finditer(pattern, s):
            v = self._normalize_cn_precise_date(match.group(0))
            if v and v not in dates:
                dates.append(v)
            if len(dates) >= 2:
                break
        if len(dates) >= 2:
            return dates[0], dates[1]
        return "", ""

    def _extract_year_range(self, text: str) -> tuple[int | None, int | None]:
        years = [int(m.group(0)) for m in re.finditer(r"(?<!\d)(?:19\d{2}|20\d{2}|21\d{2})(?!\d)", text or "")]
        if len(years) < 2:
            return None, None
        years = sorted(years)
        start = years[0]
        end = years[-1]
        if end < start:
            return None, None
        return start, end

    def _random_three_month_tenure(self) -> tuple[str, str]:
        start_lower = dt.date(2015, 1, 1)
        end_upper = dt.date.today() - dt.timedelta(days=92)
        if end_upper <= start_lower:
            begin = start_lower
        else:
            delta_days = (end_upper - start_lower).days
            begin = start_lower + dt.timedelta(days=random.randint(0, delta_days))
        finish = begin + dt.timedelta(days=92)
        return (
            f"{begin.year}年{begin.month}月{begin.day}日",
            f"{finish.year}年{finish.month}月{finish.day}日",
        )

    def _merge_work_cert_outputs(self, *, input_dir: Path, output_root: Path, output_pdf: Path) -> None:
        from openpdf.yaml_io import load_yaml
        import fitz

        app_cfg = load_yaml(self.app_config_var.get().strip() or "configs/app.yaml")
        sorted_suffix = str(app_cfg.get("output", {}).get("sorted_dir_suffix", "（已排序）"))
        sorted_dir = output_root / f"{input_dir.name}{sorted_suffix}"
        annotated_suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", "（已标注）"))
        annotated_dir = output_root / f"{input_dir.name}{annotated_suffix}"
        pdfs = sorted(p for p in sorted_dir.glob("*.pdf") if p.name not in {"工作证明.pdf"})
        if not pdfs:
            pdfs = sorted(p for p in annotated_dir.glob("*.pdf"))
            if pdfs:
                self.log_queue.put("[work_cert ui] WARN 排序阶段无可用 PDF，已回退使用标注结果合并。")
        if not pdfs:
            raise FileNotFoundError(f"工作证明流程未生成可合并 PDF：sorted={sorted_dir}; annotated={annotated_dir}")
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        if len(pdfs) == 1:
            shutil.copyfile(pdfs[0], output_pdf)
            return
        out = fitz.open()
        try:
            for pdf in pdfs:
                src = fitz.open(str(pdf))
                try:
                    out.insert_pdf(src)
                finally:
                    src.close()
            out.save(str(output_pdf))
        finally:
            out.close()

    def _read_work_cert_gap_lines(self, *, input_dir: Path, output_root: Path) -> list[str]:
        from docx import Document
        from openpdf.yaml_io import load_yaml

        app_cfg = load_yaml(self.app_config_var.get().strip() or "configs/app.yaml")
        sorted_suffix = str(app_cfg.get("output", {}).get("sorted_dir_suffix", "（已排序）"))
        gap_docx = output_root / f"{input_dir.name}{sorted_suffix}" / "工作空档期汇总.docx"
        if not gap_docx.exists():
            return []
        try:
            doc = Document(str(gap_docx))
        except Exception:
            return []

        lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        if not lines:
            return []
        no_gap_tokens = ("未发现超过3个月的工作空白期", "未发现超过3个月的空档期")
        joined = "\n".join(lines)
        if any(token in joined for token in no_gap_tokens):
            return []
        gap_tokens = ("空白", "空档", "空挡")
        detail_lines = [
            line
            for line in lines
            if any(ch.isdigit() for ch in line)
            and any(token in line for token in gap_tokens)
            and "至" in line
        ]
        return detail_lines or lines

    def _merge_degree_outputs(self, *, input_dir: Path, output_root: Path, output_pdf: Path) -> None:
        from openpdf.yaml_io import load_yaml
        import fitz

        app_cfg = load_yaml(self.app_config_var.get().strip() or "configs/app.yaml")
        suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", "（已标注）"))
        annotated_dir = output_root / f"{input_dir.name}{suffix}"
        pdfs = sorted(annotated_dir.glob("*.pdf"))
        if not pdfs:
            raise FileNotFoundError(f"学历流程未生成标注 PDF：{annotated_dir}")
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        if len(pdfs) == 1:
            shutil.copyfile(pdfs[0], output_pdf)
            return

        out = fitz.open()
        try:
            for pdf in pdfs:
                src = fitz.open(str(pdf))
                try:
                    out.insert_pdf(src)
                finally:
                    src.close()
            out.save(str(output_pdf))
        finally:
            out.close()

    def _merge_passport_outputs(self, *, input_dir: Path, output_root: Path, output_pdf: Path) -> None:
        from openpdf.yaml_io import load_yaml
        import fitz

        app_cfg = load_yaml(str(self._effective_app_config_path()))
        suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", "（已标注）"))
        annotated_dir = output_root / f"{input_dir.name}{suffix}"
        pdfs = sorted(annotated_dir.glob("*.pdf"))
        if not pdfs:
            raise FileNotFoundError(f"护照流程未生成标注 PDF：{annotated_dir}")
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        if len(pdfs) == 1:
            shutil.copyfile(pdfs[0], output_pdf)
            return

        out = fitz.open()
        try:
            for pdf in pdfs:
                src = fitz.open(str(pdf))
                try:
                    out.insert_pdf(src)
                finally:
                    src.close()
            out.save(str(output_pdf))
        finally:
            out.close()

    def _stop_run(self) -> None:
        if self.proc is None:
            return
        try:
            self.proc.terminate()
            self._append_log("[stop] termination signal sent")
        except Exception as exc:
            self._append_log(f"[stop error] {exc}")

    def _clear_log(self) -> None:
        self.log_text.delete("1.0", tk.END)

    def _append_log(self, line: str, tag: str | None = None) -> None:
        self.log_text.insert(tk.END, line + "\n", tag or "")
        self.log_text.see(tk.END)

    def _poll_log_queue(self) -> None:
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if isinstance(line, tuple) and len(line) == 4 and line[0] == "ASK":
                _, prompt, event, holder = line
                holder["answer"] = self._askstring_with_copy_v2(str(prompt))
                event.set()
                continue
            if isinstance(line, tuple) and len(line) == 3 and line[0] == "COLOR":
                _, msg, tag = line
                self._append_log(str(msg), str(tag))
                self._progress_update_from_log(str(msg))
                continue
            if line == "[[RUN_DONE]]":
                self.run_btn.configure(state="normal")
                self._progress_finish()
                self._cleanup_runtime_settings()
            else:
                self._append_log(str(line))
                self._progress_update_from_log(str(line))
        self.after(80, self._poll_log_queue)


def run() -> None:
    app = OpenPDFTkApp()
    app.mainloop()


if __name__ == "__main__":
    run()
