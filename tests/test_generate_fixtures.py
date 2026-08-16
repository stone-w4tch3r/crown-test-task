"""Тесты генератора фикстур: приоритет репозиторных шрифтов и чтение contracts.toml."""

from __future__ import annotations

from scripts.generate_fixtures import CONTRACTS_PATH, FONT_CANDIDATES, FONTS_DIR, load_contracts


def test_repo_fonts_are_preferred() -> None:
    assert FONT_CANDIDATES[0].is_relative_to(FONTS_DIR)
    assert FONT_CANDIDATES[0].exists()
    assert FONT_CANDIDATES[1].exists()


def test_load_contracts_from_toml() -> None:
    contracts = load_contracts(CONTRACTS_PATH)
    assert [c.filename for c in contracts] == [
        "contract_cleaning_services.pdf",
        "contract_construction_repair.pdf",
    ]
    cleaning = contracts[0]
    assert "1 856 400" in cleaning.sections[1].items[0]
    assert cleaning.sections[4].heading == "5. Ответственность сторон"
