#!/usr/bin/env python3
"""Генерация тестовых PDF-фикстур контрактов госзакупок.

Создаёт PDF из внешнего описания в fixtures/contracts.toml (читается через
стандартный модуль tomllib). Шрифты с кириллицей лежат прямо в репозитории
(scripts/fonts/, лицензия — scripts/fonts/LICENSE), поэтому скрипт работает
на любой системе без установленных системных шрифтов.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from typing import Final

from pydantic import BaseModel
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer

# =============================================================================
# Constants & Types
# =============================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = PROJECT_ROOT / "fixtures"
CONTRACTS_PATH = FIXTURES_DIR / "contracts.toml"
FONTS_DIR = PROJECT_ROOT / "scripts" / "fonts"

FONT_CANDIDATES: Final[list[Path]] = [
    FONTS_DIR / "LiberationSans-Regular.ttf",
    FONTS_DIR / "LiberationSans-Bold.ttf",
]

REGULAR_FONT_FILE: Final = "LiberationSans-Regular.ttf"
BOLD_FONT_FILE: Final = "LiberationSans-Bold.ttf"


class ContractSection(BaseModel):
    heading: str
    items: list[str]


class Contract(BaseModel):
    filename: str
    title: str
    sections: list[ContractSection]


class ContractsFile(BaseModel):
    contracts: list[Contract]


# =============================================================================
# Business Logic
# =============================================================================


def load_contracts(path: Path) -> list[Contract]:
    """Читает fixtures/contracts.toml (томllib) и валидирует в pydantic-модели."""
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return ContractsFile.model_validate(raw).contracts


def _register_fonts() -> None:
    """Регистрирует TTF-шрифт с кириллицей и жирный вариант.
    """
    available: dict[str, Path] = {}
    for candidate in FONT_CANDIDATES:
        if candidate.exists() and candidate.name not in available:
            available[candidate.name] = candidate
    if REGULAR_FONT_FILE not in available or BOLD_FONT_FILE not in available:
        sys.exit(f"Не найдены шрифты Liberation Sans ({REGULAR_FONT_FILE}, {BOLD_FONT_FILE}). Ожидаются в {FONTS_DIR}")
    # reportlab не типизирован (partial Unknown в стабах) — отключаем проверку на границе.
    pdfmetrics.registerFont(TTFont("Cyr", str(available[REGULAR_FONT_FILE])))  # type: ignore[reportUnknownMemberType]  # rationale: untyped reportlab
    pdfmetrics.registerFont(TTFont("Cyr-Bold", str(available[BOLD_FONT_FILE])))  # type: ignore[reportUnknownMemberType]  # rationale: untyped reportlab
    pdfmetrics.registerFontFamily("Cyr", normal="Cyr", bold="Cyr-Bold")  # type: ignore[reportUnknownMemberType]  # rationale: untyped reportlab


def _paragraphs(contract: Contract) -> list[Flowable]:
    """Собирает список параграфов из описания контракта."""
    styles = {
        "title": ParagraphStyle("title", fontName="Cyr-Bold", fontSize=13, leading=18, alignment=1),
        "heading": ParagraphStyle("heading", fontName="Cyr-Bold", fontSize=11, leading=16, spaceBefore=8, spaceAfter=4),
        "body": ParagraphStyle("body", fontName="Cyr", fontSize=9.5, leading=14, alignment=4, spaceAfter=3),
    }
    out: list[Flowable] = [Paragraph(contract.title, styles["title"]), Spacer(1, 6 * mm)]
    for section in contract.sections:
        out.append(Paragraph(section.heading, styles["heading"]))
        for item in section.items:
            out.append(Paragraph(item, styles["body"]))
    return out


def build_pdf(contract: Contract) -> None:
    doc = SimpleDocTemplate(
        str(FIXTURES_DIR / contract.filename),
        pagesize=A4,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        title=contract.title,
        author="fixtures-generator",
    )
    doc.build(_paragraphs(contract))


def main() -> None:
    FIXTURES_DIR.mkdir(exist_ok=True)
    _register_fonts()
    contracts = load_contracts(CONTRACTS_PATH)
    for contract in contracts:
        build_pdf(contract)
    print(f"Сгенерировано {len(contracts)} PDF в {FIXTURES_DIR}")


if __name__ == "__main__":
    main()
