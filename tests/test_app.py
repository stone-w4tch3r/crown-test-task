"""Тесты чистой логики: извлечение текста из PDF и толерантный парсинг JSON от LLM."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from app import ContractSummary, extract_json_text, extract_text_from_pdf, parse_summary

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


def test_extract_json_text_plain() -> None:
    assert extract_json_text('{"a": 1}') == '{"a": 1}'


def test_extract_json_text_fenced() -> None:
    text = '```json\n{"a": 1}\n```'
    assert extract_json_text(text) == '{"a": 1}'


def test_extract_json_text_substring() -> None:
    text = 'Вот результат: {"a": 1} и больше ничего'
    assert extract_json_text(text) == '{"a": 1}'


def test_parse_summary_valid() -> None:
    payload: dict[str, object] = {
        "contract_amount": "1 856 400 рублей",
        "execution_terms": "до 31.12.2024",
        "key_requirements": ["опыт"],
        "penalties": ["штраф 10%"],
    }
    result = parse_summary(json.dumps(payload))
    assert result.is_ok()
    assert isinstance(result.unwrap(), ContractSummary)


def test_parse_summary_invalid_json() -> None:
    result = parse_summary("это не JSON")
    assert result.is_err()


def test_parse_summary_extra_fields_rejected() -> None:
    payload: dict[str, object] = {
        "contract_amount": "1",
        "execution_terms": "2",
        "key_requirements": [],
        "penalties": [],
        "extra": True,
    }
    assert parse_summary(json.dumps(payload)).is_err()


@pytest.mark.parametrize(
    "filename",
    ["contract_cleaning_services.pdf", "contract_construction_repair.pdf"],
)
def test_extract_text_from_fixture(filename: str) -> None:
    content = (FIXTURES_DIR / filename).read_bytes()
    text = extract_text_from_pdf(filename, content, 20 * 1024 * 1024)
    assert len(text) > 500
    assert "контракт" in text


def test_extract_text_rejects_non_pdf() -> None:
    with pytest.raises(HTTPException):
        extract_text_from_pdf("notes.txt", b"text", 20 * 1024 * 1024)
