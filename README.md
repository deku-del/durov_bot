# Zoan — диалоговый ассистент посуточной аренды квартир

Диалоговый ассистент на Python (`pydantic` v2 + `openai` + `aiogram` v3), адаптированный под плоский контракт `AgentDecision` и 6 действий из раздела 5.8 `Project Structure.md`:
`check_availability`, `calculate_price`, `search_faq`, `create_lead`, `ask_clarification`, `escalate`.

## Структура проекта

- `prompt.py` — системный промпт `SYSTEM_PROMPT` под плоский `AgentDecision` (без привязки к каналу).
- `schemas.py` — строгая Pydantic-схема `AgentDecision` (`extra="forbid"`, `missing_parameters`, проверка дат).
- `tools.py` — белый список доверенных действий (`check_availability`, `calculate_price`, `search_faq`, `create_lead`, `escalate`).
- `storage.py` — интерфейсы репозиториев (`ApartmentRepository`, `FaqRepository`, `LeadRepository`, `EscalationRepository`, `SessionStore`) и встроенная реализация `SqliteStorage`.
- `bot_engine.py` — оркестратор `ZoanEngine` (история, контекст `[ТЕКУЩИЕ ПАРАМЕТРЫ ДИАЛОГА]`, `[TOOL_RESULT action=...]`, порог `confidence < 0.65`, дедупликация действий).
- `main.py` — Telegram-транспорт на `aiogram` v3.
- `agent_contracts.md` — единый контракт `AgentDecision` и `ToolResult` для FastAPI-оркестратора.
- `golden_scenarios.json` и `eval_20_cases.py` — прогон 20 golden-сценариев и расчёт MVP-метрик.
- `test_engine.py` — юнит- и интеграционные тесты.
- `test_report.md` — отчёт по прогонам и результатам тестирования.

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
   DATABASE_PATH=
   ```

3. Запустите бота:
   ```bash
   python main.py
   ```

## Тестирование

```bash
python -m unittest test_engine.py -v
python eval_20_cases.py
```
