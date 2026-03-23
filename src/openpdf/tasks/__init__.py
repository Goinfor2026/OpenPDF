from __future__ import annotations

from collections.abc import Callable

from .award import AwardTask
from .base import TaskSpec
from .conference import ConferenceTask
from .degree import DegreeTask
from .journal import JournalTask
from .passport import PassportTask
from .patent import PatentTask
from .project import ProjectTask
from .work_cert import WorkCertTask


TASK_FACTORIES: dict[str, Callable[[], TaskSpec]] = {
    "journal": JournalTask,
    "conference": ConferenceTask,
    "degree": DegreeTask,
    "award": AwardTask,
    "passport": PassportTask,
    "patent": PatentTask,
    "project": ProjectTask,
    "work_cert": WorkCertTask,
}


def get_task(task_name: str) -> TaskSpec:
    normalized = (task_name or "").strip().lower() or "journal"
    factory = TASK_FACTORIES.get(normalized)
    if factory is None:
        supported = ", ".join(sorted(TASK_FACTORIES))
        raise ValueError(f"Unsupported document_type task: {task_name}. Supported tasks: {supported}")
    return factory()


def list_tasks() -> tuple[str, ...]:
    return tuple(sorted(TASK_FACTORIES))


__all__ = ["TaskSpec", "AwardTask", "JournalTask", "ConferenceTask", "DegreeTask", "PassportTask", "PatentTask", "ProjectTask", "WorkCertTask", "TASK_FACTORIES", "get_task", "list_tasks"]
