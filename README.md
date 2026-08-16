# Выжимка из PDF-контракта госзакупок

FastAPI-скрипт: принимает PDF-файл контракта с сайта госзакупок и через
OpenAI-совместимый LLM API возвращает структурированную выжимку:

- `contract_amount` — цена контракта;
- `execution_terms` — сроки выполнения;
- `key_requirements` — ключевые требования к исполнителю;
- `penalties` — список штрафов.

Интерфейс для проверки — Swagger: `http://localhost:8000/docs`.

## Запуск локально

```bash
uv sync                  # установка зависимостей
cp .env.example .env     # задайте BASE_URL / API_TOKEN / MODEL
uv run uvicorn app:app --reload
```

Файлы PDF для проверки можно взять в `fixtures/`.

## Запуск в Docker

```bash
docker compose up --build
```

## Конфигурация (`.env`)

| Переменная        | По умолчанию                | Описание                                             |
| ----------------- | --------------------------- | ---------------------------------------------------- |
| `BASE_URL`        | `https://api.openai.com/v1` | OpenAI-совместимый base URL                          |
| `API_TOKEN`       | —                           | Ключ API. Для Ollama можно оставить пустым           |
| `MODEL`           | `gpt-4o-mini`               | Имя модели                                           |
| `REASONING_EFFORT`| —                           | Свободный passthrough для reasoning-моделей (medium и т.п.) |
| `MAX_UPLOAD_MB`   | `20`                        | Максимальный размер PDF в МБ                         |

Поддерживается любой OpenAI-совместимый эндпоинт — провайдер выбирается только
через `BASE_URL`:

- **OpenAI**: `https://api.openai.com/v1`
- **Ollama** (локальная модель): `http://localhost:11434/v1` (например `MODEL=llama3.2`)
- **OpenRouter** и другие прокси: свой URL

## Структура

```
app.py                        # однофайловый FastAPI-скрипт
pyproject.toml                # зависимости + конфигурация ruff/basedpyright
scripts/generate_fixtures.py  # генерация тестовых PDF из fixtures/contracts.toml
scripts/fonts/                # шрифты с кириллицей (Liberation Sans + лицензия)
fixtures/contracts.toml       # описание контрактов (читается через tomllib)
fixtures/                     # готовые PDF-фикстуры контрактов
Dockerfile, compose.yaml      # запуск в контейнере
.env.example                  # шаблон конфигурации
```

## Генерация фикстур

Тексты контрактов вынесены в `fixtures/contracts.toml` — изменить или добавить контракт можно
правкой этого файла, потом сгенерировать:

```bash
uv run python scripts/generate_fixtures.py
```

## Ограничения

- Работает с PDF, у которых есть текстовый слой. Сканированные документы без
  распознавания текста (OCR) не обрабатываются.
