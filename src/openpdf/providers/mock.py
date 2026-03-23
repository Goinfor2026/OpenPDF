from __future__ import annotations

from ..models import BoxNorm, ExtractionResult, FieldDetection, PageImage
from .base import ExtractorProvider


class MockProvider(ExtractorProvider):
    def extract(
        self,
        *,
        page_images: list[PageImage],
        document_type: str,
        prompt: str,
    ) -> ExtractionResult:
        _ = page_images
        _ = prompt
        normalized = (document_type or "").strip().lower()
        if normalized == "conference":
            items = [
                FieldDetection(
                    "Conference Name",
                    "AAAI（AAAI）",
                    "AAAI Conference on Artificial Intelligence",
                    0,
                    BoxNorm(0.08, 0.09, 0.52, 0.12),
                    enrichment={"conference_time": "2025", "conference_location": "加拿大"},
                ),
                FieldDetection(
                    "Paper Title",
                    "会议论文中文标题",
                    "Conference Pipeline Demo",
                    0,
                    BoxNorm(0.08, 0.16, 0.62, 0.21),
                ),
                FieldDetection("Authors", "Antonia 1/4", "", 0, BoxNorm(0.08, 0.24, 0.58, 0.27)),
            ]
            return ExtractionResult(document_type="conference", items=items)
        if normalized == "degree":
            items = [
                FieldDetection(
                    "University Name",
                    "清华大学",
                    "Tsinghua University",
                    0,
                    BoxNorm(0.08, 0.09, 0.42, 0.12),
                    text_zh="清华大学",
                ),
                FieldDetection(
                    "Graduate Name",
                    "张三",
                    "Zhang San",
                    0,
                    BoxNorm(0.08, 0.16, 0.24, 0.19),
                    text_zh="张三",
                ),
                FieldDetection(
                    "Graduation Time",
                    "2023.06",
                    "2023.06",
                    0,
                    BoxNorm(0.08, 0.23, 0.24, 0.26),
                    text_zh="2023年6月",
                ),
                FieldDetection(
                    "Major",
                    "计算机科学与技术",
                    "Computer Science and Technology",
                    0,
                    BoxNorm(0.08, 0.30, 0.42, 0.33),
                    text_zh="计算机科学与技术",
                ),
                FieldDetection(
                    "Degree Type",
                    "硕士",
                    "Master",
                    0,
                    BoxNorm(0.08, 0.37, 0.22, 0.40),
                    text_zh="硕士",
                ),
            ]
            return ExtractionResult(document_type="degree", items=items)
        if normalized == "patent":
            items = [
                FieldDetection(
                    "Patent Name",
                    "一种用于文档智能抽取的系统及方法",
                    "System and Method for Intelligent Document Extraction",
                    0,
                    BoxNorm(0.08, 0.09, 0.80, 0.15),
                ),
                FieldDetection(
                    "Patent Number",
                    "CN202610123456.7",
                    "",
                    0,
                    BoxNorm(0.08, 0.18, 0.40, 0.21),
                ),
                FieldDetection(
                    "Patent Date",
                    "2026.03.12",
                    "",
                    0,
                    BoxNorm(0.08, 0.24, 0.32, 0.27),
                ),
                FieldDetection(
                    "Authors",
                    "雅各波·扬纳奇 1/3",
                    "",
                    0,
                    BoxNorm(0.08, 0.30, 0.42, 0.33),
                ),
            ]
            return ExtractionResult(document_type="patent", items=items)
        if normalized == "passport":
            items = [
                FieldDetection(
                    "Name",
                    "陈逸晨",
                    "PETER YICHEN CHEN",
                    0,
                    BoxNorm(0.08, 0.10, 0.45, 0.14),
                ),
                FieldDetection(
                    "Nationality",
                    "中国",
                    "CHINESE",
                    0,
                    BoxNorm(0.08, 0.18, 0.30, 0.22),
                ),
                FieldDetection(
                    "Birth Date",
                    "1998.03.12",
                    "12 MAR 1998",
                    0,
                    BoxNorm(0.08, 0.26, 0.34, 0.30),
                ),
                FieldDetection(
                    "Passport Number",
                    "E12345678",
                    "",
                    0,
                    BoxNorm(0.08, 0.34, 0.34, 0.38),
                ),
            ]
            return ExtractionResult(document_type="passport", items=items)
        if normalized == "award":
            items = [
                FieldDetection(
                    "Award Name",
                    "优秀论文奖",
                    "Best Paper Award",
                    0,
                    BoxNorm(0.08, 0.10, 0.45, 0.14),
                ),
                FieldDetection(
                    "Award Date",
                    "2026.03.12",
                    "12 MAR 2026",
                    0,
                    BoxNorm(0.08, 0.18, 0.30, 0.22),
                ),
                FieldDetection(
                    "Issuing Organization",
                    "国际人工智能学会",
                    "International Association for Artificial Intelligence",
                    0,
                    BoxNorm(0.08, 0.26, 0.52, 0.30),
                ),
                FieldDetection("Authors", "陈逸晨 1/1", "", 0, BoxNorm(0.08, 0.34, 0.28, 0.38)),
            ]
            return ExtractionResult(document_type="award", items=items)
        if normalized == "work_cert":
            items = [
                FieldDetection(
                    "Employee Name",
                    "Zhang San",
                    "Zhang San",
                    0,
                    BoxNorm(0.08, 0.10, 0.26, 0.14),
                    text_zh="张三",
                ),
                FieldDetection(
                    "Employer",
                    "Example Technology Co., Ltd.",
                    "Example Technology Co., Ltd.",
                    0,
                    BoxNorm(0.08, 0.18, 0.56, 0.22),
                    text_zh="示例科技有限公司",
                ),
                FieldDetection(
                    "Job Title",
                    "Senior R&D Engineer",
                    "Senior R&D Engineer",
                    1,
                    BoxNorm(0.08, 0.10, 0.42, 0.14),
                    text_zh="高级研发工程师",
                ),
                FieldDetection(
                    "Time Information",
                    "2021-03-15",
                    "2021-03-15",
                    1,
                    BoxNorm(0.08, 0.18, 0.26, 0.22),
                    text_zh="2021年3月15日",
                    enrichment={"time_type": "entry_date"},
                ),
                FieldDetection(
                    "Time Information",
                    "2 years 3 months",
                    "2 years 3 months",
                    1,
                    BoxNorm(0.08, 0.26, 0.30, 0.30),
                    text_zh="2年3个月",
                    enrichment={"time_type": "duration"},
                ),
            ]
            return ExtractionResult(document_type="work_cert", items=items)
        if normalized == "project":
            items = [
                FieldDetection(
                    "Authors",
                    "雅各波·扬纳奇 1/1",
                    "Jacopo Iannacci",
                    0,
                    BoxNorm(0.08, 0.10, 0.30, 0.14),
                    text_zh="雅各波·扬纳奇",
                ),
                FieldDetection(
                    "Project Name",
                    "智能文档抽取项目",
                    "Intelligent Document Extraction Project",
                    0,
                    BoxNorm(0.08, 0.18, 0.56, 0.22),
                    text_zh="智能文档抽取项目",
                ),
                FieldDetection(
                    "Project Source",
                    "国家自然科学基金",
                    "National Natural Science Foundation",
                    0,
                    BoxNorm(0.08, 0.26, 0.44, 0.30),
                    text_zh="国家自然科学基金",
                ),
                FieldDetection(
                    "Time Information",
                    "2021-03-15",
                    "2021-03-15",
                    0,
                    BoxNorm(0.08, 0.34, 0.22, 0.38),
                    text_zh="2021年3月15日",
                    enrichment={"time_type": "entry_date"},
                ),
                FieldDetection(
                    "Time Information",
                    "2 years",
                    "2 years",
                    1,
                    BoxNorm(0.08, 0.10, 0.20, 0.14),
                    text_zh="2年",
                    enrichment={"time_type": "duration"},
                ),
            ]
            return ExtractionResult(document_type="project", items=items)
        items = [
            FieldDetection(
                "Journal Name",
                "Nature",
                "",
                0,
                BoxNorm(0.08, 0.09, 0.42, 0.12),
                enrichment={"impact_factor": "50.0"},
            ),
            FieldDetection(
                "Paper Title",
                "期刊论文中文标题",
                "Minimal Pipeline Demo",
                0,
                BoxNorm(0.08, 0.16, 0.62, 0.21),
                enrichment={"citation_count": "100", "volume_issue_year": "12(3), 2025", "page_range": "1-10"},
            ),
            FieldDetection("Authors", "Antonia 1/4", "", 0, BoxNorm(0.08, 0.24, 0.58, 0.27)),
        ]
        return ExtractionResult(document_type="journal", items=items)
