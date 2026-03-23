from __future__ import annotations

import argparse
from pathlib import Path

from .orchestrator import (
    run_award_folder_finalize,
    run_conference_folder_sort,
    run_journal_extract_only,
    run_journal_folder_batch,
    run_journal_folder_end_to_end,
    run_journal_folder_extract_realtime,
    run_journal_folder_render,
    run_journal_folder_realtime,
    run_project_folder_e2e,
    run_journal_folder_sort,
    run_patent_folder_finalize,
    run_project_folder_sort,
    run_work_cert_folder_sort,
    run_journal_pipeline,
    run_journal_render_only,
)
from .project_router import run_project_router_cli
from .sorting import run_jcp_assemble
from .tasks import list_tasks
from .yaml_io import load_yaml

ANNOTATED_SUFFIX_DEFAULT = "\uFF08\u5DF2\u6807\u6CE8\uFF09"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OpenPDF extraction, annotation and sorting")
    io_group = parser.add_mutually_exclusive_group(required=False)
    io_group.add_argument("--input-pdf", help="Single input PDF path")
    io_group.add_argument("--input-dir", help="Folder that contains PDF files for batch/realtime processing")

    parser.add_argument("--task", choices=[*list(list_tasks()), "project_router"], default=None, help="Task type shortcut")
    parser.add_argument("--author-name", default=None, help="Author hint from user (optional)")
    parser.add_argument("--action", choices=["full", "extract", "render", "sort", "e2e", "finalize", "route", "assemble"], default="full", help="Pipeline action")
    parser.add_argument("--output-pdf", default=None, help="Output annotated PDF path (single file mode)")
    parser.add_argument("--output-json", default=None, help="Output extraction JSON path (single file mode)")
    parser.add_argument("--json-input", default=None, help="Extraction JSON path for single-file render action")
    parser.add_argument("--json-dir", default=None, help="Extraction JSON folder for input-dir render/sort action")
    parser.add_argument("--ncs-config", default=None, help="NCS rule YAML path for sort action")
    parser.add_argument("--ccf-config", default=None, help="CCF rule YAML path for conference sort action")
    parser.add_argument("--output-dir", default=None, help="Output folder (input-dir mode)")
    parser.add_argument("--mode", choices=["realtime", "batch"], default=None, help="Process mode")
    parser.add_argument("--app-config", default="configs/app.yaml", help="App config YAML path")
    parser.add_argument("--pipeline-config", default=None, help="Task pipeline config YAML path")
    parser.add_argument("--router-config", default="configs/pipeline.project.yaml", help="Project router config YAML path")
    parser.add_argument("--journal-results-dir", default=None, help="Sorted journal results dir for assemble action")
    parser.add_argument("--conference-results-dir", default=None, help="Sorted conference results dir for assemble action")
    parser.add_argument("--patent-results-dir", default=None, help="Archived patent results dir for assemble action")
    parser.add_argument("--use-mock", action="store_true", help="Use mock provider instead of OpenAI-compatible API")
    args = parser.parse_args()
    if args.action == "assemble":
        if not args.output_dir:
            parser.error("--action assemble requires --output-dir")
        if not any([args.journal_results_dir, args.conference_results_dir, args.patent_results_dir]):
            parser.error("--action assemble requires at least one of --journal-results-dir --conference-results-dir --patent-results-dir")
        return args
    if not args.input_pdf and not args.input_dir:
        parser.error("one of --input-pdf or --input-dir is required unless --action assemble is used")
    return args


def _resolve_auto_output_dir(*, input_dir: Path, base_output_dir: Path) -> Path:
    return base_output_dir / (input_dir.name if input_dir.name.endswith("_results") else f"{input_dir.name}_results")


def _default_annotated_pdf_path(*, input_pdf: Path, out_dir: Path, app_cfg: dict) -> Path:
    suffix = str(app_cfg.get("output", {}).get("annotated_dir_suffix", ANNOTATED_SUFFIX_DEFAULT))
    return out_dir / f"{input_pdf.stem}{suffix}.pdf"


def _resolve_task_output_root(*, output_dir_arg: str | None, pipeline_config_path: str) -> Path:
    if output_dir_arg:
        return Path(output_dir_arg)
    pipe_cfg = load_yaml(pipeline_config_path)
    document_type = str(pipe_cfg.get("document_type", "journal")).strip().lower() or "journal"
    return Path("runs") / document_type / "outputs"


def _resolve_pipeline_config_path(*, task: str | None, pipeline_config_arg: str | None) -> str:
    if pipeline_config_arg:
        return pipeline_config_arg
    if task == "conference":
        return "configs/pipeline.conference.yaml"
    if task == "degree":
        return "configs/pipeline.degree.yaml"
    if task == "award":
        return "configs/pipeline.award.yaml"
    if task == "passport":
        return "configs/pipeline.passport.yaml"
    if task == "patent":
        return "configs/pipeline.patent.yaml"
    if task == "project":
        return "configs/pipeline.project.yaml"
    if task == "work_cert":
        return "configs/pipeline.work_cert.yaml"
    return "configs/pipeline.journal.yaml"


def _resolve_document_type(pipeline_config_path: str) -> str:
    pipe_cfg = load_yaml(pipeline_config_path)
    return str(pipe_cfg.get("document_type", "journal")).strip().lower() or "journal"


def _run_single_pdf(args: argparse.Namespace, *, app_cfg: dict, output_root: Path, pipeline_config_path: str) -> None:
    if args.action in ("sort", "e2e", "finalize"):
        raise ValueError(f"--action {args.action} is only supported with --input-dir")

    input_pdf = Path(args.input_pdf)
    if not input_pdf.exists():
        raise FileNotFoundError(f"Input PDF not found: {input_pdf}")

    output_root.mkdir(parents=True, exist_ok=True)
    output_pdf = Path(args.output_pdf) if args.output_pdf else _default_annotated_pdf_path(
        input_pdf=input_pdf,
        out_dir=output_root,
        app_cfg=app_cfg,
    )
    output_json = Path(args.output_json) if args.output_json else (output_root / f"{input_pdf.stem}.extraction.json")

    if args.action == "extract":
        result = run_journal_extract_only(
            input_pdf=input_pdf,
            output_json=output_json,
            author_name=args.author_name,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
            use_mock=bool(args.use_mock),
        )
        print(f"done. extracted items: {len(result.get('items', []))}")
        print(f"json: {output_json}")
        return

    if args.action == "render":
        json_input = Path(args.json_input) if args.json_input else output_json
        if not json_input.exists():
            raise FileNotFoundError(f"Extraction JSON not found: {json_input}")
        summary = run_journal_render_only(
            input_pdf=input_pdf,
            extraction_json=json_input,
            output_pdf=output_pdf,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
        )
        print(f"done. rendered items: {summary['items']}")
        print(f"annotated pdf: {output_pdf}")
        return

    result = run_journal_pipeline(
        input_pdf=input_pdf,
        output_pdf=output_pdf,
        output_json=output_json,
        author_name=args.author_name,
        app_config_path=args.app_config,
        pipeline_config_path=pipeline_config_path,
        use_mock=bool(args.use_mock),
    )
    print(f"done. extracted items: {len(result.get('items', []))}")
    print(f"annotated pdf: {output_pdf}")
    print(f"json: {output_json}")


def _run_directory(args: argparse.Namespace, *, app_cfg: dict, output_root: Path, pipeline_config_path: str) -> None:
    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        raise FileNotFoundError(f"Input folder not found: {input_dir}")

    auto_output_dir = output_root if args.output_dir else _resolve_auto_output_dir(input_dir=input_dir, base_output_dir=output_root)
    document_type = _resolve_document_type(pipeline_config_path)

    if args.action == "render":
        summary = run_journal_folder_render(
            input_dir=input_dir,
            json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
            output_dir=auto_output_dir,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
        )
    elif args.action == "e2e":
        if document_type == "project":
            routed_input_dir = input_dir.parent / f"{input_dir.name}（已分流）"
            project_output_dir = output_root if args.output_dir else _resolve_auto_output_dir(input_dir=routed_input_dir, base_output_dir=output_root)
            summary = run_project_folder_e2e(
                input_dir=input_dir,
                output_dir=project_output_dir,
                author_name=args.author_name,
                app_config_path=args.app_config,
                pipeline_config_path=pipeline_config_path,
                router_config_path=args.router_config,
                use_mock=bool(args.use_mock),
            )
        else:
            summary = run_journal_folder_end_to_end(
                input_dir=input_dir,
                output_dir=auto_output_dir,
                author_name=args.author_name,
                app_config_path=args.app_config,
                pipeline_config_path=pipeline_config_path,
                use_mock=bool(args.use_mock),
                ncs_config_path=args.ccf_config if document_type == "conference" else args.ncs_config,
            )
    elif args.action == "extract":
        summary = run_journal_folder_extract_realtime(
            input_dir=input_dir,
            output_dir=auto_output_dir,
            author_name=args.author_name,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
            use_mock=bool(args.use_mock),
        )
    elif args.action == "sort":
        if document_type in ("degree", "award", "passport", "patent"):
            raise ValueError(f"{document_type.capitalize()} task does not support sort action.")
        if document_type == "conference":
            summary = run_conference_folder_sort(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
                ccf_config_path=args.ccf_config,
            )
        elif document_type == "work_cert":
            summary = run_work_cert_folder_sort(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
            )
        elif document_type == "project":
            summary = run_project_folder_sort(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
            )
        else:
            summary = run_journal_folder_sort(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
                ncs_config_path=args.ncs_config,
            )
    elif args.action == "finalize":
        if document_type == "patent":
            summary = run_patent_folder_finalize(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
            )
        elif document_type == "award":
            summary = run_award_folder_finalize(
                input_dir=input_dir,
                json_dir=Path(args.json_dir) if args.json_dir else auto_output_dir,
                output_dir=auto_output_dir,
                app_config_path=args.app_config,
            )
        else:
            raise ValueError("--action finalize is only supported for patent or award task.")
    elif (args.mode or str(app_cfg.get("mode", "realtime")).strip().lower()) == "batch":
        if args.use_mock:
            raise ValueError("--use-mock is not supported in batch mode")
        summary = run_journal_folder_batch(
            input_dir=input_dir,
            output_dir=auto_output_dir,
            author_name=args.author_name,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
        )
    else:
        summary = run_journal_folder_realtime(
            input_dir=input_dir,
            output_dir=auto_output_dir,
            author_name=args.author_name,
            app_config_path=args.app_config,
            pipeline_config_path=pipeline_config_path,
            use_mock=bool(args.use_mock),
        )

    print(f"done. mode={summary['mode']} total={summary['total']} done={summary['done']}")
    print(f"output_dir: {summary['output_dir']}")


def main() -> None:
    args = parse_args()
    if args.action == "assemble":
        summary = run_jcp_assemble(
            journal_dir=Path(args.journal_results_dir) if args.journal_results_dir else None,
            conference_dir=Path(args.conference_results_dir) if args.conference_results_dir else None,
            patent_dir=Path(args.patent_results_dir) if args.patent_results_dir else None,
            output_dir=Path(args.output_dir),
        )
        print(f"done. mode={summary['mode']} total={summary['total']} done={summary['done']}")
        print(f"output_dir: {summary['output_dir']}")
        print(f"catalog_pdf: {summary['catalog_pdf']}")
        print(f"merged_pdf: {summary['merged_pdf']}")
        return
    if args.task == "project_router":
        run_project_router_cli(
            input_pdf=args.input_pdf,
            input_dir=args.input_dir,
            output_dir=args.output_dir,
            output_pdf=args.output_pdf,
            output_json=args.output_json,
            app_config_path=args.app_config,
            router_config_path=args.router_config,
            use_mock=bool(args.use_mock),
        )
        return
    pipeline_config_path = _resolve_pipeline_config_path(task=args.task, pipeline_config_arg=args.pipeline_config)
    app_cfg = load_yaml(args.app_config)
    output_root = _resolve_task_output_root(output_dir_arg=args.output_dir, pipeline_config_path=pipeline_config_path)

    if args.input_pdf:
        _run_single_pdf(args, app_cfg=app_cfg, output_root=output_root, pipeline_config_path=pipeline_config_path)
        return
    _run_directory(args, app_cfg=app_cfg, output_root=output_root, pipeline_config_path=pipeline_config_path)


if __name__ == "__main__":
    main()
