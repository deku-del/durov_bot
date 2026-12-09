# Контракт агента Zoan (`AgentDecision` и `ToolResult`)

Документ фиксирует единый контракт между LLM-ассистентом **Zoan** и любым бэкендом (FastAPI-оркестратором из раздела 5.8 `Project Structure.md` или текущим Telegram-ботом).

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

## Плоская схема `AgentDecision` (раздел 5.8)

Разрешены только 6 значений `action`:
`check_availability`, `calculate_price`, `search_faq`, `create_lead`, `ask_clarification`, `escalate`.

```json
{
  "action": "check_availability | calculate_price | search_faq | create_lead | ask_clarification | escalate",
  "reply": "текст сообщения пользователю или пустая строка",
  "clarify_questions": [],
  "missing_parameters": [],
  "apartment_id": null,
  "check_in": null,
  "check_out": null,
  "guests": null,
  "query": null,
  "summary": null,
  "reason": null,
  "urgency": null,
  "name": null,
  "phone": null,
  "preferred_contact": null,
  "notes": null,
  "budget_per_night": null,
  "promo_code": null,
  "extras": [],
  "confidence": 0.0,
  "needs_human": false
}
```

### Инварианты и политика оркестратора
- `extra="forbid"` и `str_strip_whitespace=True` запрещают произвольные ключи (`user_id`, `chat_id`, `sql_inject`) и пробельные строки.
- При `confidence < 0.65` оркестратор переводит исполняемое действие в `ask_clarification`.
- Одинаковое действие с идентичными аргументами не выполняется повторно за один ход.
- При `action = "escalate"` выставляется `needs_human = true`.

---

## Whitelist действий и `ToolResult`

| `action` | Обязательные поля | Формат `[TOOL_RESULT action=...]` от бэкенда |
|---|---|---|
| `check_availability` | `apartment_id`, `check_in`, `check_out` | `{"ok": true, "apartment_id", "title", "available": bool, "check_in", "check_out", "reason"?}` |
| `calculate_price` | `apartment_id`, `check_in`, `check_out`, `guests` | `{"ok": true, "nights", "price_per_night", "discount", "extras_cost", "total_price", "deposit", "currency"}` |
| `search_faq` | `query` | `{"ok": true, "found": bool, "answer"?, "apartment_id"?, "rules"?, "deposit"?}` |
| `create_lead` | `summary` | `{"ok": true, "lead_id"}` (`user_id` берётся только из сессии бэкенда) |
| `ask_clarification` | `reply`, `clarify_questions`, `missing_parameters` | Текстовый ответ / уточнение пользователю (без вызова инструмента) |
| `escalate` | `reason`, `urgency`, `summary`, `reply` | `{"ok": true, "ticket_id"}` + перевод на оператора |

---

## Служебный контекст от бэкенда к LLM

В `role="system"` добавляется `# СЛУЖЕБНЫЙ КОНТЕКСТ`:
- `Текущая дата: YYYY-MM-DD.`
- `Часовой пояс пользователя: Europe/Moscow.`
- `[ТЕКУЩИЕ ПАРАМЕТРЫ ДИАЛОГА]` — активные непустые параметры (`apartment_id`, `check_in`, `check_out`, `guests`, `budget_per_night` и т. д.), чтобы уточнение одного поля не затирало остальные.

Входящий текст пользователя санитизируется (`[TOOL_RESULT` → `[USER_TOOL_RESULT`).
