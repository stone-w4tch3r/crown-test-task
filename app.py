"""Выжимка из PDF-контракта госзакупок через OpenAI-совместимый LLM API.

Однофайловый FastAPI-скрипт. Принимает PDF-файл контракта, извлекает текст
и через LLM возвращает структурированную выжимку: цену контракта, сроки,
ключевые требования к исполнителю и список штрафов.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Final, Never

from fastapi import FastAPI, File, HTTPException, UploadFile, status
from openai import NOT_GIVEN, AsyncOpenAI, NotGiven
from openai.types.shared_params.response_format_json_schema import ResponseFormatJSONSchema
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from pypdf import PdfReader

# =============================================================================
# Constants & Types
# =============================================================================

ALLOWED_SUFFIX: Final = ".pdf"

_MAX_ATTEMPTS: Final = 3
_BACKOFF_BASE_SECONDS: Final = 1.0

# Промпт держим в одном месте файла намеренно: требование "скрипт в один файл"
# перекрывает привычку выносить шаблоны промптов в отдельные .j2-файлы.
_PROMPT_TEMPLATE: Final = """\
Ты — помощник юриста в сфере госзакупок. Ниже приведён текст контракта, размещённого \
на сайте госзакупок. Извлеки из него сведения и верни ТОЛЬКО JSON-объект по схеме:
- "contract_amount": строка — цена контракта (число и валюта, как в документе);
- "execution_terms": строка — сроки выполнения работ/оказания услуг;
- "key_requirements": массив строк — ключевые требования к исполнителю \
(лицензии, опыт, гарантийные обязательства и т.п.);
- "penalties": массив строк — штрафы и пени, предусмотренные контрактом.
Если каких-то сведений в тексте нет — укажи явно "не указано". Без пояснений, только JSON.

Текст контракта:
{contract_text}
"""

# Схема строгого structured output (OpenAI json_schema, strict).
_JSON_SCHEMA: Final[dict[str, object]] = {
    "type": "object",
    "properties": {
        "contract_amount": {"type": "string"},
        "execution_terms": {"type": "string"},
        "key_requirements": {"type": "array", "items": {"type": "string"}},
        "penalties": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["contract_amount", "execution_terms", "key_requirements", "penalties"],
    "additionalProperties": False,
}


class Settings(BaseSettings):
    """Конфигурация из переменных окружения / файла .env.
    """

    base_url: str = "https://api.openai.com/v1"
    api_token: str = ""
    model: str = "gpt-4o-mini"
    reasoning_effort: str | None = None
    max_upload_mb: int = 20

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


class ContractSummary(BaseModel):
    """Структурированная выжимка из контракта."""

    contract_amount: str
    execution_terms: str
    key_requirements: list[str]
    penalties: list[str]

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True, slots=True)
class Ok[T]:
    value: T

    def is_ok(self) -> bool:
        return True

    def is_err(self) -> bool:
        return False

    def unwrap(self) -> T:
        return self.value

    def unwrap_err(self) -> Never:
        raise AssertionError("Ok не содержит ошибку")


@dataclass(frozen=True, slots=True)
class Err[E]:
    error: E

    def is_ok(self) -> bool:
        return False

    def is_err(self) -> bool:
        return True

    def unwrap(self) -> Never:
        raise AssertionError("Err не содержит значение")

    def unwrap_err(self) -> E:
        return self.error


type Result[T, E] = Ok[T] | Err[E]


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    model: str
    prompt: str
    reasoning_effort: str | None = None


# Нижний слой вызова LLM: возвращает содержимое ответа или None, если содержимого нет.
type CompletionsFn = Callable[[CompletionRequest], Awaitable[str | None]]


# =============================================================================
# Utils & Helpers
# =============================================================================

logger = logging.getLogger("zakupki-summary")


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )


def extract_json_text(text: str) -> str:
    """Извлекает JSON-объект из ответа модели тремя слоями толерантности.

    Часть провайдеров игнорирует response_format и возвращает JSON в код-фенсе
    или в прозе — обрабатываем это как штатное поведение.
    """
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return text
    lines = stripped.splitlines()
    if len(lines) >= 3 and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
        body = "\n".join(lines[1:-1])
        if body.strip():
            logger.debug("JSON извлечён из markdown-фенса")
            return body
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        logger.debug("JSON извлечён как подстрока между первой { и последней }")
        return text[start : end + 1]
    return text


def parse_summary(content: str) -> Result[ContractSummary, str]:
    """Парсит и валидирует ответ LLM в ContractSummary."""
    try:
        summary = ContractSummary.model_validate_json(extract_json_text(content))
    except ValidationError as exc:
        return Err(f"LLM вернул некорректный JSON: {exc}")
    return Ok(summary)


# =============================================================================
# Business Logic
# =============================================================================


def extract_text_from_pdf(filename: str, content: bytes, max_upload_bytes: int) -> str:
    """Извлекает текстовый слой из PDF. Возвращает текст или бросает HTTPException."""
    if not filename.lower().endswith(ALLOWED_SUFFIX):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Файл должен быть в формате PDF",
        )
    if len(content) > max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Файл больше {max_upload_bytes // (1024 * 1024)} МБ",
        )
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Не удалось прочитать PDF: {exc}",
        ) from exc
    text = "\n".join(page for page in pages if page.strip())
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="В PDF нет текстового слоя (возможно, это сканированный документ)",
        )
    return text.strip()


async def _openai_completions(client: AsyncOpenAI, request: CompletionRequest) -> str | None:
    """Единственное место обращения к SDK. Возвращает содержимое ответа."""
    # reasoning_effort — свободный passthrough (значения зависят от провайдера),
    # поэтому игнорируем строгий Literal из стабов SDK.
    reasoning_effort: str | NotGiven = request.reasoning_effort or NOT_GIVEN
    completion = await client.chat.completions.create(
        model=request.model,
        messages=[{"role": "user", "content": request.prompt}],
        reasoning_effort=reasoning_effort,  # type: ignore[reportArgumentType]  # rationale: свободный passthrough, значения зависят от провайдера
        response_format=ResponseFormatJSONSchema(
            type="json_schema",
            json_schema={
                "name": "contract_summary",
                "description": "Структурированная выжимка из контракта госзакупок",
                "schema": _JSON_SCHEMA,
                "strict": True,
            },
        ),
    )
    return completion.choices[0].message.content


class LLMClient:
    """Типизированная обёртка над OpenAI-совместимым API с ретраями."""

    def __init__(
        self,
        settings: Settings,
        *,
        completions: CompletionsFn | None = None,
    ) -> None:
        self._model = settings.model
        self._reasoning_effort = settings.reasoning_effort
        if completions is None:
            api_key = settings.api_token or ""
            client = AsyncOpenAI(api_key=api_key, base_url=settings.base_url)
            self._completions: CompletionsFn = lambda request: _openai_completions(client, request)
            self._client = client
        else:
            self._completions = completions
            self._client = None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    async def summarize(self, prompt: str) -> Result[ContractSummary, str]:
        """Вызывает LLM с ретраями; возвращает валидированную выжимку.

        Ретраи покрывают и сетевые сбои, и невалидный JSON на ответе.
        """
        request = CompletionRequest(model=self._model, prompt=prompt, reasoning_effort=self._reasoning_effort)
        last_failure = "неизвестная ошибка"
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                content = await self._completions(request)
            except Exception as exc:  # noqa: BLE001  # rationale: граница LLM SDK — конвертируем любые исключения в Result
                last_failure = f"вызов LLM завершился ошибкой: {exc}"
            else:
                if content is None:
                    last_failure = "LLM вернул пустой ответ"
                else:
                    parsed = parse_summary(content)
                    if parsed.is_ok():
                        return Ok(parsed.unwrap())
                    last_failure = parsed.unwrap_err()
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_BACKOFF_BASE_SECONDS * (2.0 ** (attempt - 1)))
        return Err(last_failure)


def render_prompt(contract_text: str) -> str:
    return _PROMPT_TEMPLATE.format(contract_text=contract_text)


# =============================================================================
# FastAPI Application
# =============================================================================


def create_app() -> FastAPI:
    settings = Settings()
    llm: LLMClient | None = None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        nonlocal llm
        llm = LLMClient(settings)
        logger.info("LLM клиент создан: base_url=%s model=%s", settings.base_url, settings.model)
        yield
        await llm.close()

    app = FastAPI(
        title="Выжимка из контрактов госзакупок",
        description=(
            "Загрузите PDF-файл контракта с сайта госзакупок и получите краткую выжимку: "
            "цену контракта, сроки выполнения, ключевые требования к исполнителю и список штрафов."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/api/analyze",
        response_model=ContractSummary,
        summary="Проанализировать PDF-контракт",
        tags=["analysis"],
    )
    async def analyze(file: UploadFile = File(...)) -> ContractSummary:  # noqa: B008  # rationale: идиома FastAPI для multipart
        if llm is None:
            raise RuntimeError("LLM клиент не инициализирован (lifespan не отработал)")
        content = await file.read()
        max_upload_bytes = settings.max_upload_mb * 1024 * 1024
        text = extract_text_from_pdf(file.filename or "", content, max_upload_bytes)
        result = await llm.summarize(render_prompt(text))
        if result.is_err():
            logger.warning("Анализ не удался: %s", result.unwrap_err())
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Не удалось получить ответ от LLM: {result.unwrap_err()}",
            )
        return result.unwrap()

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    _setup_logging()
    uvicorn.run(app, host="0.0.0.0", port=8000)  # noqa: S104  # rationale: слушаем все интерфейсы, чтобы был доступен из Docker
