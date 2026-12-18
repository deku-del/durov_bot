# filename: README.md
# Zoan — диалоговый ассистент посуточной аренды квартир

Диалоговый ассистент на Python (`aiogram` v3 + `pydantic` v2 + `google-genai`) под плоский контракт `AgentDecision` и 6 разрешённых действий из раздела 5.8 `Project Structure.md`:
`check_availability`, `calculate_price`, `search_faq`, `create_lead`, `ask_clarification`, `escalate`.

## Быстрый старт локально (без БД)

1. Установите зависимости: `pip install -r requirements.txt`
2. Создайте `.env` на основе `.env.example` (по умолчанию `USE_POSTGRES=false`, данные и сессии работают в памяти)
3. Запустите: `python main.py`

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
   - Скрипт подключает расширения `btree_gist` и `pgcrypto`, создаёт основные таблицы (`public.apartments`, `public.apartment_bookings`), заполняет их 15 квартирами Владикавказа, а также создаёт 6 служебных таблиц бота (`conversations`, `messages`, `sessions`, `faq_entries`, `leads`, `escalations`). База FAQ (28 вопросов) автоматически дозаполняется при первом запуске `python main.py`.

3. Настройте переменные окружения:
   - Скопируйте `.env.example` в `.env`
   - Укажите свои `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY` и `POSTGRES_PASSWORD`
   - Обязательно переключите `USE_POSTGRES=false` на `USE_POSTGRES=true`

4. Установите зависимости и запустите бота:

```bash
pip install -r requirements.txt
python main.py
```

## Структура базы данных PostgreSQL (`rentals_db`) и как ею пользоваться

В базе данных `rentals_db` (схема `public`) используются **8 таблиц**, которые полностью описаны в [`db/schema.sql`](db/schema.sql):

### 1. Основные таблицы аренды
- **`apartments`** — каталог квартир (15 объектов во Владикавказе: `num_in_sheet`, `city`, `address`, `district`, `rooms`, `area_sqm`, `price_per_night`, `deposit_amount`, `extra_fees_amount`, `amenities_rules`, `notes` и др.). Бот сопоставляет номера `apt-01`..`apt-15` и «Квартира 1»..«Квартира 15» с полем `num_in_sheet`.
- **`apartment_bookings`** — календарь занятости (`apartment_id`, `date_from`, `date_to`, `kind`: `'stub'` / `'booked'` / `'blocked'`, `comment`). Ограничение `excl_bookings_no_overlap` (`EXCLUDE USING gist`) на уровне PostgreSQL запрещает пересечение интервалов `[date_from, date_to)` по одной квартире.

### 2. Служебные таблицы бота
- **`sessions`** — оперативная память диалогов (`user_id`, JSONB `data` с историей сообщений и собранными параметрами `apartment_id`, `check_in`, `check_out`, `guests`, `budget_per_night`, плюс время последнего обновления для автосброса по `SESSION_TTL_SECONDS`, по умолчанию 4 часа). Здесь же хранится служебная запись `__manager_relay__` для переключения чатов на менеджера.
- **`leads`** — заявки пользователей (`id`, `user_id`, `summary`, `name`, `phone`, `apartment_id`, `check_in`, `check_out`, `guests`, `budget_per_night`, `notes`, `status`: `'pending'` / `'confirmed'` / `'rejected'`, `reject_reason`). Когда менеджер нажимает в Telegram **«✅ Подтвердить бронь»**, запись в `leads` переходит в `'confirmed'`, а в `apartment_bookings` добавляется бронь `kind='booked'`. При нажатии **«❌ Отменить»** в `leads` записываются `status='rejected'` и `reject_reason`, а календарь остаётся свободным.
- **`faq_entries`** — база часто задаваемых вопросов (`question`, `answer`, `apartment_id`, JSONB `keywords`). Автоматически дозаполняется до 28 вопросов из `storage.py` при старте бота.
- **`escalations`** — обращения, переведённые на оператора (`id`, `user_id`, `reason`, `urgency`, `summary`, `status`). Создаются при запросе живого человека, срочных проблемах или достижении лимита уточнений/шагов.
- **`conversations`** и **`messages`** — таблицы истории диалогов с `external_message_id` для интеграции с веб-каналом по общему ТЗ (Команда 1).

### Как проверить работу БД на своём ПК
- **Посмотреть квартиры и текущие брони:**
  ```sql
  SELECT id, num_in_sheet, district, address, price_per_night FROM public.apartments ORDER BY num_in_sheet;
  SELECT * FROM public.apartment_bookings ORDER BY id;
  ```
- **Посмотреть заявки и статус подтверждения менеджером:**
  ```sql
  SELECT id, user_id, apartment_id, check_in, check_out, status, reject_reason FROM public.leads ORDER BY created_at DESC;
  ```
- **Посмотреть эскалации и активные сессии:**
  ```sql
  SELECT id, user_id, reason, urgency, status FROM public.escalations ORDER BY created_at DESC;
  SELECT user_id, updated_at FROM public.sessions ORDER BY updated_at DESC;
  ```
- **Добавить ручную заглушку в календарь (проверка занятости):**
  ```sql
  INSERT INTO public.apartment_bookings (apartment_id, date_from, date_to, kind, comment)
  VALUES (2, '2027-03-10', '2027-03-15', 'stub', 'Тестовая заглушка');
  ```

## Переключение между MockAgent и Gemini

- `USE_MOCK_AGENT=true` — работа без LLM (для сдачи ТЗ)
- `USE_MOCK_AGENT=false` — работа с Gemini API (для личного использования)

## Карта файлов проекта

- `main.py` — точка входа Telegram-бота (`aiogram` v3): команды `/start`, `/reset`, `/operator`, чат с менеджером и кнопки подтверждения/отмены брони.
- `bot_engine.py` — оркестратор `ZoanEngine`: цикл принятия решений, лимиты шагов/уточнений, TTL памяти диалога (4 часа), шаблоны быстрых ответов и `HandoverEvent`.
- `mock_agent.py` — детерминированный `MockAgent` (работа без LLM по правилам ТЗ Команды 3) и форматирование списков квартир (`Квартира 1`..`15`).
- `prompt.py` — системный промпт `SYSTEM_PROMPT` для LLM под плоский контракт `AgentDecision`.
- `schemas.py` — Pydantic-модель `AgentDecision` и строгий whitelist из 6 разрешённых действий.
- `tools.py` — доверенные инструменты `RentalTools` (проверка доступности, расчёт цены, поиск по району/адресу/FAQ, заявки и подтверждение/отмена брони менеджером).
- `storage.py` — слой хранения данных: `InMemory*` (без БД) и `Postgres*` (`asyncpg`) для `rentals_db`.
- `llm_clients.py` — нативные клиенты LLM (`GeminiClient`, `MistralClient`) и `MockLLMClient`.
- `handover.py` — маршрутизация диалогов клиент ↔ менеджер (`ManagerRelay`) и карточки уведомлений.
- `debounce.py` — склейка нескольких подряд идущих сообщений пользователя перед отправкой в LLM.
- `db/schema.sql` — полная SQL-схема всех 8 таблиц `rentals_db` и стартовые 15 квартир Владикавказа.
- `test_engine.py` и `eval_20_cases.py` — unit-тесты и проверка 20 эталонных сценариев (`golden_scenarios.json`).

## Тестирование

```bash
python -m unittest test_engine.py -v
python eval_20_cases.py
```
