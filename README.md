# filename: README.md
# Zoan — диалоговый ассистент посуточной аренды квартир

Диалоговый ассистент на Python (`aiogram` v3 + `pydantic` v2 + `google-genai`) под плоский контракт `AgentDecision` и 6 разрешённых действий из раздела 5.8 `Project Structure.md`:
`check_availability`, `calculate_price`, `search_faq`, `create_lead`, `ask_clarification`, `escalate`.

## Быстрый старт локально (без Docker и БД)

1. Установите зависимости: `pip install -r requirements.txt`
2. Создайте `.env` на основе `.env.example` (по умолчанию `USE_POSTGRES=false`, данные и сессии работают в памяти)
3. Запустите: `python main.py`

## Запуск через Docker Compose с PostgreSQL (для сдачи ТЗ)

1. Скопируйте `.env.example` в `.env`, установите `USE_POSTGRES=true` и заполните ключи
2. Запустите: `docker compose up --build`

## Переключение между MockAgent и Gemini

- `USE_MOCK_AGENT=true` — работа без LLM (для сдачи ТЗ)
- `USE_MOCK_AGENT=false` — работа с Gemini API (для личного использования)

## Тестирование

```bash
python -m unittest test_engine.py -v
python eval_20_cases.py
```
