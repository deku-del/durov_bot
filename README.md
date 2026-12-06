# Zoan — Telegram-бот для посуточной аренды квартир

Диалоговый ассистент на базе LLM и Python (`aiogram` v3 + `pydantic`), который подбирает квартиры, проверяет доступность, рассчитывает стоимость, отвечает по FAQ, собирает заявки менеджеру и передаёт сложные/срочные обращения оператору.

## Почему здесь не только промпт, но и бэкенд

Сам по себе системный промпт задаёт логику диалога, но без Python-слоя невозможно гарантировать строгий JSON-контракт, валидацию аргументов и безопасное выполнение инструментов. Бэкенд проверяет каждое решение модели через Pydantic, изолирует ошибки и позволяет протестировать все сценарии автоматически.

## Структура проекта

- `storage.py` — абстракции репозиториев (`ApartmentRepository`, `FaqRepository`, `LeadRepository`, `EscalationRepository`, `SessionStore`) и встроенная реализация `SqliteStorage` для лёгкого перехода на любую БД.
- `prompt.py` — системный промпт Zoan (`SYSTEM_PROMPT`) и спецификация архитектуры (`BOT_SPEC_PROMPT`).
- `agent_contracts.md` — единый контракт `AgentDecision`, `ToolResult` и whitelist инструментов для интеграции с внешним FastAPI-контуром.
- `golden_scenarios.json` — 20 эталонных сценариев (`answer`, `ask_clarification`, `toolcall`, `escalate`, `safety`).
- `eval_20_cases.py` — прогон 20 golden-сценариев и расчёт MVP-метрик.
- `test_report.md` — журнал версий промпта (`PROMPT_VERSION`) и результатов тестирования.
- `schemas.py` — строгая Pydantic-валидация ответов LLM (`ZoanDecision`) и аргументов 7 разрешённых инструментов.
- `tools.py` — реализация инструментов (`search_apartments`, `get_apartment`, `check_availability`, `calculate_price`, `search_faq`, `create_lead`, `escalate`) с демо-каталогом и сохранением заявок/эскалаций в `data/*.jsonl`.
- `bot_engine.py` — движок `ZoanEngine` (история диалога, цикл `toolcall`, retry при битом JSON).
- `main.py` — точка входа Telegram-бота (`/start`, `/reset`, обработка сообщений).
- `test_engine.py` — юнит-тесты схем, инструментов и многоходовых сценариев.

## Быстрый старт

1. Установите зависимости:
   ```bash
   pip install -r requirements.txt
   ```

2. Создайте `.env` на основе `.env.example` и укажите ключи:
   ```env
   TELEGRAM_BOT_TOKEN=...
   OPENAI_API_KEY=...
   OPENAI_BASE_URL=https://api.openai.com/v1
   OPENAI_MODEL=gpt-4o-mini
   USER_TIMEZONE=Europe/Moscow
   # Опционально: путь к PostgreSQL-базе (например, data/zoan.db)
   DATABASE_PATH=
   ```

3. Запустите бота:
   ```bash
   python main.py
   ```

## Тестирование

```bash
python -m unittest test_engine.py -v
```
