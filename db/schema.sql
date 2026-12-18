CREATE TABLE IF NOT EXISTS public.apartments (
    id INTEGER GENERATED ALWAYS AS IDENTITY,      -- Уникальный ID квартиры (генерируется автоматически)
    num_in_sheet INTEGER,                         -- Номер квартиры из исходной таблицы
    city TEXT NOT NULL DEFAULT 'Владикавказ',     -- Город; обязательное поле, по умолчанию 'Владикавказ'
    address TEXT NOT NULL,                        -- Адрес квартиры (улица и номер дома)
    district TEXT,                                -- Район города
    rooms TEXT,                                   -- Количество комнат
    area_sqm NUMERIC(6, 2),                       -- Площадь в кв. метрах
    floor_info TEXT,                              -- Этаж и этажность
    renovation_info TEXT,                         -- Информация о ремонте
    price_per_night NUMERIC(10, 2) NOT NULL,      -- Стоимость за ночь
    check_in_date DATE,                           -- Дата заезда
    check_out_date DATE,                          -- Дата выезда
    nights_count INTEGER,                         -- Количество ночей
    stay_cost NUMERIC(10, 2),                     -- Стоимость проживания за период
    deposit_amount NUMERIC(10, 2),                -- Сумма залога
    deposit_note TEXT,                            -- Примечание по залогу
    extra_fees_amount NUMERIC(10, 2),             -- Сумма дополнительных сборов
    extra_fees_note TEXT,                         -- Примечание по доп. сборам
    total_to_pay NUMERIC(10, 2),                  -- Итоговая сумма к оплате
    owner_name TEXT,                              -- Имя собственника / контакт
    phone TEXT,                                   -- Телефон / способ связи
    listing_url TEXT,                             -- Ссылка или номер объявления
    amenities_rules TEXT,                         -- Удобства и правила проживания
    status TEXT,                                  -- Статус наличия / связи
    notes TEXT,                                   -- Дополнительные заметки и тарифы
    created_at TIMESTAMPTZ DEFAULT NOW(),         -- Время создания записи

    CONSTRAINT pk_apartments
        PRIMARY KEY (id),                         -- Первичный ключ таблицы
    CONSTRAINT uq_apartments_num_in_sheet
        UNIQUE (num_in_sheet)                     -- Уникальность номера из таблицы
);


INSERT INTO public.apartments (
    num_in_sheet,
    city,                                         -- Столбец города при вставке данных
    address,
    district,
    rooms,
    area_sqm,
    floor_info,
    renovation_info,
    price_per_night,
    check_in_date,
    check_out_date,
    nights_count,
    stay_cost,
    deposit_amount,
    deposit_note,
    extra_fees_amount,
    extra_fees_note,
    total_to_pay,
    owner_name,
    phone,
    listing_url,
    amenities_rules,
    status,
    notes
)

VALUES
    (1, 'Владикавказ', 'Васо Абаева, 87/3', 'Иристонский', '1', 30.00, '1/5', 'Не указано', 2200.00, NULL, NULL, NULL, NULL, 1000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/329397612/', 'Без животных; рядом детская площадка. Условия для детей уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (2, 'Владикавказ', 'Куйбышева, 134к2', 'Иристонский', '2', 59.90, '3/5', 'После ремонта', 3500.00, NULL, NULL, NULL, NULL, 1500.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/283171236/', 'Семьям с детьми разрешено; без животных. Wi-Fi, кондиционер, парковка.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (3, 'Владикавказ', 'Петровский пер., 9', 'Иристонский', '2', 48.00, '2/2', 'Не указано', 5000.00, NULL, NULL, NULL, NULL, 0.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/329810003/', 'Исторический центр; рядом магазины и транспорт. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (4, 'Владикавказ', 'Тельмана, 17', 'Промышленный', '1', 31.00, 'Не указано', 'Не указано', 2700.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1834564', 'До 4 гостей, 2 спальных места. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (5, 'Владикавказ', 'Маркова, 55', 'Промышленный', '2', 62.00, 'Не указано', 'Не указано', 2800.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/2056431', 'До 4 гостей, 2 кровати. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (6, 'Владикавказ', 'Металлургов, 16', 'Промышленный', '1', 32.00, 'Не указано', 'Не указано', 2050.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1325343', 'До 2 гостей, рядом аэропорт. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (7, 'Владикавказ', 'Колка Кесаева, 121', 'Затеречный', '2', 57.00, '6/9', 'Не указано', 2700.00, NULL, NULL, NULL, NULL, 2000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/322326967/', 'Цена от указанной; без комиссии. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (8, 'Владикавказ', 'Гончарова, 202', 'Затеречный', '2', 48.00, '1/2', 'Не указано', 3000.00, NULL, NULL, NULL, NULL, 2000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/325495471/', 'Закрытый двор, парковка; минимум 2 суток. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (9, 'Владикавказ', 'Шамиля Джикаева, 7А', 'Затеречный', '1', 50.00, '2/6', 'Не указано', 3600.00, NULL, NULL, NULL, NULL, 0.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/319900814/', 'Цена от 2 гостей; за дополнительных гостей доплата. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (10, 'Владикавказ', 'пр. Героев Отечества, 4', 'Северо-Западный', '1', 47.00, '3/5', 'Капитальный, под евро', 3200.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1599299', 'Можно с детьми. Животные по условиям: отдельное спальное место и +500 ₽/сутки. За гостя сверх двух +500 ₽/сутки.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (11, 'Владикавказ', 'Московская, 40', 'Северо-Западный', '3', 91.00, '12/12', 'Не указано', 4000.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/283213176/', '6 спальных мест; цена на 4 гостей, далее 500 ₽ за гостя. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (12, 'Владикавказ', 'Весенняя, 39Б', 'Северо-Западный', '2', 68.00, '1/5', 'Новый дом', 2500.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/288958260/', 'Стиральная машина, холодильник, СВЧ. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (13, 'Владикавказ', 'ул. Миллера, 12', 'Иристонский', '2', 50.00, '1/1', 'Капитальный ремонт', 3480.00, NULL, NULL, NULL, NULL, 2000.00, NULL, 0.00, NULL, NULL, 'Вип квартиры', 'Через объявление', 'Суточно.ру № 2240160', 'До 4 гостей. Можно с детьми, есть стульчик для кормления. Маленькая собака по согласованию за доплату. Время заезда и выезда в описании и правилах различается.', 'Не связывались', E'1–2 гостя   3 480 ₽\n3 гостя   4 480 ₽\n4 гостя   5 480 ₽\nЗа собаку платят отдельно.'),
    (14, 'Владикавказ', 'ул. Джанаева, 67', 'Иристонский', '2', 42.00, '9/9', 'Косметический ремонт', 3500.00, NULL, NULL, NULL, NULL, 1000.00, NULL, 0.00, NULL, NULL, 'Лара', 'Через объявление', 'Суточно.ру № 1997728', 'До 5 гостей. Если гостей больше двух, доплата за ребёнка 3–10 лет — 300 ₽ в сутки, 11–15 лет — 400 ₽. Есть лифт и парковка. Условия для животных уточнить.', 'Не связывались', E'1–2 взрослых   3 500 ₽\n3 взрослых   4 000 ₽\n4 взрослых   4 500 ₽\n5 взрослых   5 000 ₽'),
    (15, 'Владикавказ', 'проспект Мира, 21', 'Иристонский', '3', 150.00, '2/2', 'Капитальный ремонт', 12000.00, NULL, NULL, NULL, NULL, NULL, 'Уточнить', 0.00, NULL, NULL, 'Александра Гаппоева', 'Через объявление', 'Суточно.ру № 2183634', 'Апартаменты на 6 гостей. Три спальни, отдельная кухня, балкон и вид на горы. Есть детская кроватка. Условия для животных уточнить.', 'Не связывались', E'Один тариф для 1–6 гостей.\nПри заселении вшестером по 2 000 ₽ с человека.\nЗаезд с 14:00, выезд до 12:00.')
ON CONFLICT (num_in_sheet) DO NOTHING;          -- Пропускаем строку, если num_in_sheet уже есть


CREATE EXTENSION IF NOT EXISTS btree_gist;        -- Подключаем расширение для EXCLUDE с интервалами дат


CREATE TABLE IF NOT EXISTS public.apartment_bookings (
    id INTEGER GENERATED ALWAYS AS IDENTITY,      -- Уникальный ID записи брони
    apartment_id INTEGER NOT NULL,                -- ID квартиры из public.apartments
    date_from DATE NOT NULL,                      -- Дата начала периода
    date_to DATE NOT NULL,                        -- Дата окончания периода
    kind TEXT NOT NULL DEFAULT 'stub',            -- Тип записи
    comment TEXT,                                 -- Комментарий
    created_at TIMESTAMPTZ DEFAULT NOW(),         -- Дата и время создания записи

   
    CONSTRAINT pk_apartment_bookings
        PRIMARY KEY (id),                         -- Первичный ключ таблицы броней

    
    CONSTRAINT fk_bookings_apartment
        FOREIGN KEY (apartment_id)
        REFERENCES public.apartments (id)
        ON DELETE CASCADE,                        -- Удаляем брони при удалении квартиры

    
    CONSTRAINT chk_bookings_date_range
        CHECK (date_to > date_from),              -- Дата окончания строго позже даты начала

   
    CONSTRAINT excl_bookings_no_overlap
        EXCLUDE USING gist (
            apartment_id WITH =,                  -- По одной и той же квартире
            daterange(date_from, date_to, '[)') WITH && -- Запрещаем пересечение интервалов дат
        )
);


CREATE INDEX IF NOT EXISTS idx_bookings_apartment_dates
    ON public.apartment_bookings (apartment_id, date_from, date_to); -- Индекс для поиска по квартире и датам

-- ============================================================================
-- Служебные таблицы бота Zoan (диалоги, сессии, FAQ, заявки, эскалации)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;          -- Для gen_random_uuid() на старых версиях PostgreSQL

CREATE TABLE IF NOT EXISTS public.conversations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(), -- Уникальный ID диалога
    user_id VARCHAR(255) NOT NULL,                 -- ID пользователя в канале (Telegram / Web)
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(), -- Время создания диалога
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()  -- Время последнего обновления диалога
);

CREATE TABLE IF NOT EXISTS public.messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(), -- Уникальный ID сообщения
    conversation_id UUID REFERENCES public.conversations(id) ON DELETE CASCADE, -- Ссылка на диалог
    role VARCHAR(50) NOT NULL,                     -- Роль отправителя: user / assistant
    content TEXT NOT NULL,                         -- Текст сообщения или JSON-решение
    external_message_id VARCHAR(255) UNIQUE,     -- Внешний ID для защиты от повторной обработки
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время сохранения сообщения
);

CREATE TABLE IF NOT EXISTS public.sessions (
    user_id VARCHAR(255) PRIMARY KEY,              -- ID пользователя (или '__manager_relay__' для маршрутизации)
    data JSONB NOT NULL,                           -- История сообщений, собранные параметры и updated_at для TTL
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время последнего обновления сессии
);

CREATE TABLE IF NOT EXISTS public.faq_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(), -- Уникальный ID вопроса FAQ
    question TEXT NOT NULL,                        -- Текст часто задаваемого вопроса
    answer TEXT NOT NULL,                          -- Готовый ответ для пользователя
    apartment_id VARCHAR(50),                      -- ID квартиры (NULL — общий вопрос для всех объектов)
    keywords JSONB DEFAULT '[]'::jsonb             -- Ключевые слова для ранжирования поиска по FAQ
);

CREATE TABLE IF NOT EXISTS public.leads (
    id VARCHAR(64) PRIMARY KEY,                    -- Уникальный ID заявки (lead-xxxxxxxx)
    user_id VARCHAR(255) NOT NULL,                 -- ID клиента, оставившего заявку
    summary TEXT NOT NULL,                         -- Краткое описание запроса для менеджера
    name VARCHAR(255),                             -- Имя клиента (если указано)
    phone VARCHAR(50),                             -- Контактный телефон клиента
    preferred_contact VARCHAR(50),                 -- Предпочтительный способ связи
    apartment_id VARCHAR(50),                      -- Выбранная квартира (например, apt-01) или NULL при общем подборе
    check_in DATE,                                 -- Дата заезда
    check_out DATE,                                -- Дата выезда
    guests INT,                                    -- Количество гостей
    budget_per_night INT,                          -- Ориентировочный бюджет за ночь (₽)
    notes TEXT,                                    -- Дополнительные пожелания клиента
    status VARCHAR(50) DEFAULT 'pending',          -- Статус заявки: pending / confirmed / rejected
    reject_reason TEXT,                            -- Причина отмены заявки менеджером (если status = 'rejected')
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время создания заявки
);

ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'pending';
ALTER TABLE public.leads ADD COLUMN IF NOT EXISTS reject_reason TEXT;

CREATE TABLE IF NOT EXISTS public.escalations (
    id VARCHAR(64) PRIMARY KEY,                    -- Уникальный ID тикета эскалации (esc-xxxxxxxx)
    user_id VARCHAR(255) NOT NULL,                 -- ID клиента
    conversation_id UUID,                          -- ID диалога (опционально)
    reason TEXT NOT NULL,                          -- Причина перевода на оператора
    urgency VARCHAR(50) DEFAULT 'normal',          -- Срочность: low / normal / high / emergency
    summary TEXT,                                  -- Краткая сводка проблемы
    status VARCHAR(50) DEFAULT 'pending',          -- Статус обработки оператором
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() -- Время создания эскалации
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON public.messages(conversation_id); -- Быстрый выбор сообщений диалога
CREATE INDEX IF NOT EXISTS idx_messages_external_id ON public.messages(external_message_id); -- Дедупликация по external_message_id
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON public.sessions(user_id);         -- Индекс для поиска сессии пользователя

