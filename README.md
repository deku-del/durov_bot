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

## Локальная проверка ветки `feat/rentals-db-integration` (с PostgreSQL)

1. Клонируйте ветку и перейдите в каталог проекта:

```bash
git clone -b feat/rentals-db-integration https://github.com/deku-del/durov_bot.git
cd durov_bot
```

2. Разверните базу данных PostgreSQL:
   - Создайте базу данных `rentals_db`:
     ```bash
     psql -U postgres -h localhost -p 5432 -c "CREATE DATABASE rentals_db;"
     ```
   - Накатите схему и тестовые данные из файла `db/schema.sql`:
     ```bash
     psql -U postgres -h localhost -p 5432 -d rentals_db -f db/schema.sql
     ```
   - Скрипт подключает расширение `btree_gist`, создаёт таблицы `public.apartments` и `public.apartment_bookings` (с индексами и ограничениями целостности) и заполняет их тестовыми записями.

3. Настройте переменные окружения:
   - Скопируйте `.env.example` в `.env`
   - Укажите свои `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY` и `POSTGRES_PASSWORD`
   - Обязательно переключите `USE_POSTGRES=false` на `USE_POSTGRES=true`

4. Установите зависимости и запустите бота:

```bash
pip install -r requirements.txt
python main.py
```

## Переключение между MockAgent и Gemini

- `USE_MOCK_AGENT=true` — работа без LLM (для сдачи ТЗ)
- `USE_MOCK_AGENT=false` — работа с Gemini API (для личного использования)

## Тестирование

```bash
python -m unittest test_engine.py -v
python eval_20_cases.py
```
