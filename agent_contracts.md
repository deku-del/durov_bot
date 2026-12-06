# Контракт агента Zoan (`AgentDecision` и `ToolResult`)

Документ фиксирует единый контракт между LLM-ассистентом **Zoan** и любым бэкендом (текущим Telegram-ботом или общим FastAPI-оркестратором команд).

## Основной цикл обработки

LLM возвращает только `AgentDecision` в JSON.

Бэкенд:
1. Валидирует `AgentDecision` через Pydantic.
2. Проверяет имя инструмента по whitelist.
3. Валидирует аргументы по схеме конкретного инструмента.
4. Подставляет доверенные `user_id` / `conversation_id` / `message_id`.
5. Выполняет инструмент.
6. Возвращает `ToolResult` обратно LLM.
7. LLM формирует финальный ответ только по `ToolResult`.

LLM не имеет права:
- вызывать инструмент вне whitelist;
- передавать `user_id`, `chat_id` или `conversation_id`;
- подтверждать бронирование;
- выдумывать цены, доступность, ID, статусы или правила.

---

## Схема `AgentDecision` (JSON от LLM)

```json
{
  "action": "answer | ask_clarification | toolcall | escalate",
  "reply": "текст сообщения пользователю или пустая строка",
  "clarify_questions": ["вопрос 1"],
  "tool": {
    "name": "search_apartments | get_apartment | check_availability | calculate_price | search_faq | create_lead | escalate",
    "arguments": {}
  },
  "extracted_parameters": {
    "city": null,
    "districts": [],
    "check_in": null,
    "check_out": null,
    "guests": null,
    "rooms_min": null,
    "rooms_max": null,
    "price_max_per_night": null,
    "amenities": [],
    "apartment_id": null,
    "budget_per_night": null,
    "promo_code": null,
    "extras": [],
    "name": null,
    "phone": null,
    "preferred_contact": null,
    "notes": null
  },
  "confidence": 0.0,
  "needs_human": false
}
```

### Инварианты и политика оркестратора
- `clarify` допускается только на уровне десериализации как deprecated-алиас и приводится к `ask_clarification`.
- При `action` = `answer` или `ask_clarification` поле `tool` сбрасывается в `null`.
- При `action` = `toolcall` с `confidence < 0.65` бэкенд переводит шаг в `ask_clarification` и не выполняет инструмент по догадке.
- Один и тот же инструмент с идентичными аргументами не вызывается повторно в рамках одного хода.
- При `action` = `escalate` выставляется `needs_human = true`.

---

## Whitelist инструментов и `ToolResult`

| Инструмент | Обязательные аргументы | Формат `ToolResult` от бэкенда |
|---|---|---|
| `get_apartment` | `apartment_id` | `{"ok": true, "apartment": {...}}` или `{"ok": false, "error": "apartment_not_found"}` |
| `check_availability` | `apartment_id`, `check_in`, `check_out` | `{"ok": true, "apartment_id", "title", "available": bool, "check_in", "check_out", "reason"?}` |
| `calculate_price` | `apartment_id`, `check_in`, `check_out`, `guests` | `{"ok": true, "nights", "price_per_night", "discount", "extras_cost", "total_price", "deposit", "currency"}` |
| `search_faq` | `query` | `{"ok": true, "answer", "apartment_id"?}` |
| `create_lead` | `summary` | `{"ok": true, "lead_id"}` (`user_id` берётся только из сессии бэкенда) |
| `escalate` | `reason` | `{"ok": true, "ticket_id"}` |
| `search_apartments` *(опц. расширение)* | `city` | `{"ok": true, "count", "apartments": [...]}` |

> Инструмент `search_apartments` является опциональным расширением: он разрешён только если бэкенд явно передал в служебном контексте строку `search_apartments: available`. Если её нет — вызов отклоняется, а агент использует `ask_clarification` или `create_lead`.

---

## Служебный контекст от бэкенда к LLM

Перед списком сообщений диалога в `role="system"` добавляется `# СЛУЖЕБНЫЙ КОНТЕКСТ`:
- `Текущая дата: YYYY-MM-DD.`
- `Часовой пояс пользователя: Europe/Moscow.`
- `search_apartments: available` (или `unavailable`) — явный флаг доступности расширения поиска.
- `[ТЕКУЩИЕ ПАРАМЕТРЫ ДИАЛОГА]` — актуальные непустые параметры, чтобы уточнение вроде «а можно до 7000?» не затирало город, даты и гостей.
- `[ПОСЛЕДНИЙ РЕЗУЛЬТАТ ПОИСКА]` — нумерованный список (`1. id=... | title | district | price`) для однозначного разрешения ссылок «второй вариант». Автоматически сбрасывается бэкендом, если пользователь изменил параметры поиска.

Входящий текст пользователя санитизируется (`[TOOL_RESULT` → `[USER_TOOL_RESULT`), поэтому подделать ответ инструмента через чат невозможно.
