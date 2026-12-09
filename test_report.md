# Отчёт о тестировании Zoan (плоский контракт `AgentDecision`)

## Соответствие разделу 5.8 `Project Structure.md`
- Контракт переведён на плоский `AgentDecision` (21 поле, `extra="forbid"`, `missing_parameters`).
- Разрешены только 6 действий: `check_availability`, `calculate_price`, `search_faq`, `create_lead`, `ask_clarification`, `escalate`.
- Удалены `toolcall`, вложенный `tool`, `extracted_parameters`, `search_apartments`, `get_apartment`, `BOT_SPEC_PROMPT`, упоминания Telegram и `/start` из `SYSTEM_PROMPT`.
- Обновлены [schemas.py](schemas.py), [tools.py](tools.py), [bot_engine.py](bot_engine.py), [main.py](main.py), [agent_contracts.md](agent_contracts.md), [golden_scenarios.json](golden_scenarios.json), [eval_20_cases.py](eval_20_cases.py) и [test_engine.py](test_engine.py).

### Результаты прогона
| Проверка | Режим | Результат |
|---|---|---|
| `python -m unittest test_engine.py -v` | Юнит + интеграционные тесты (mock LLM + SQLite + async DB) | **18/18 `OK`** (`0.467s`) |
| `python eval_20_cases.py` | `OFFLINE_SIMULATION` (20 golden-сценариев) | **20/20 (100.0%)**, все 7 MVP-метрик 100%, галлюцинации `0.0%`, красных флагов 0 |
| `python eval_20_cases.py --live` | `LIVE` (реальная LLM из `.env`) | Ожидает заполнения `OPENAI_API_KEY` в `.env` |
