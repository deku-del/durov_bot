CREATE TABLE IF NOT EXISTS public.apartments (
    id INTEGER GENERATED ALWAYS AS IDENTITY,      
    num_in_sheet INTEGER,                         
    address TEXT NOT NULL,                        
    district TEXT,                                
    rooms TEXT,                                   
    area_sqm NUMERIC(6, 2),                       
    floor_info TEXT,                              
    renovation_info TEXT,                         
    price_per_night NUMERIC(10, 2) NOT NULL,      
    check_in_date DATE,                           
    check_out_date DATE,                          
    nights_count INTEGER,                         
    stay_cost NUMERIC(10, 2),                     
    deposit_amount NUMERIC(10, 2),                
    deposit_note TEXT,                            
    extra_fees_amount NUMERIC(10, 2),             
    extra_fees_note TEXT,                         
    total_to_pay NUMERIC(10, 2),                  
    owner_name TEXT,                              
    phone TEXT,                                   
    listing_url TEXT,                             
    amenities_rules TEXT,                         
    status TEXT,                                  
    notes TEXT,                                   
    created_at TIMESTAMPTZ DEFAULT NOW(),         

    CONSTRAINT pk_apartments
        PRIMARY KEY (id),
    CONSTRAINT uq_apartments_num_in_sheet
        UNIQUE (num_in_sheet)
);


INSERT INTO public.apartments (
    num_in_sheet,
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
    (1, 'Васо Абаева, 87/3', 'Иристонский', '1', 30.00, '1/5', 'Не указано', 2200.00, NULL, NULL, NULL, NULL, 1000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/329397612/', 'Без животных; рядом детская площадка. Условия для детей уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (2, 'Куйбышева, 134к2', 'Иристонский', '2', 59.90, '3/5', 'После ремонта', 3500.00, NULL, NULL, NULL, NULL, 1500.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/283171236/', 'Семьям с детьми разрешено; без животных. Wi-Fi, кондиционер, парковка.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (3, 'Петровский пер., 9', 'Иристонский', '2', 48.00, '2/2', 'Не указано', 5000.00, NULL, NULL, NULL, NULL, 0.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/329810003/', 'Исторический центр; рядом магазины и транспорт. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (4, 'Тельмана, 17', 'Промышленный', '1', 31.00, 'Не указано', 'Не указано', 2700.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1834564', 'До 4 гостей, 2 спальных места. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (5, 'Маркова, 55', 'Промышленный', '2', 62.00, 'Не указано', 'Не указано', 2800.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/2056431', 'До 4 гостей, 2 кровати. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (6, 'Металлургов, 16', 'Промышленный', '1', 32.00, 'Не указано', 'Не указано', 2050.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1325343', 'До 2 гостей, рядом аэропорт. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (7, 'Колка Кесаева, 121', 'Затеречный', '2', 57.00, '6/9', 'Не указано', 2700.00, NULL, NULL, NULL, NULL, 2000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/322326967/', 'Цена от указанной; без комиссии. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (8, 'Гончарова, 202', 'Затеречный', '2', 48.00, '1/2', 'Не указано', 3000.00, NULL, NULL, NULL, NULL, 2000.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/325495471/', 'Закрытый двор, парковка; минимум 2 суток. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (9, 'Шамиля Джикаева, 7А', 'Затеречный', '1', 50.00, '2/6', 'Не указано', 3600.00, NULL, NULL, NULL, NULL, 0.00, NULL, NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/319900814/', 'Цена от 2 гостей; за дополнительных гостей доплата. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (10, 'пр. Героев Отечества, 4', 'Северо-Западный', '1', 47.00, '3/5', 'Капитальный, под евро', 3200.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.sutochno.ru/1599299', 'Можно с детьми. Животные по условиям: отдельное спальное место и +500 ₽/сутки. За гостя сверх двух +500 ₽/сутки.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (11, 'Московская, 40', 'Северо-Западный', '3', 91.00, '12/12', 'Не указано', 4000.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/283213176/', '6 спальных мест; цена на 4 гостей, далее 500 ₽ за гостя. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (12, 'Весенняя, 39Б', 'Северо-Западный', '2', 68.00, '1/5', 'Новый дом', 2500.00, NULL, NULL, NULL, NULL, NULL, 'Не указано', NULL, 'Не указано', NULL, 'Не указано', 'Через объявление', 'https://vladikavkaz.cian.ru/rent/flat/288958260/', 'Стиральная машина, холодильник, СВЧ. Дети и животные: уточнить.', 'Наличие уточнить', 'Цена на момент публикации; уточнить на даты поездки.'),
    (13, 'ул. Миллера, 12', 'Иристонский', '2', 50.00, '1/1', 'Капитальный ремонт', 3480.00, NULL, NULL, NULL, NULL, 2000.00, NULL, 0.00, NULL, NULL, 'Вип квартиры', 'Через объявление', 'Суточно.ру № 2240160', 'До 4 гостей. Можно с детьми, есть стульчик для кормления. Маленькая собака по согласованию за доплату. Время заезда и выезда в описании и правилах различается.', 'Не связывались', E'1–2 гостя   3 480 ₽\n3 гостя   4 480 ₽\n4 гостя   5 480 ₽\nЗа собаку платят отдельно.'),
    (14, 'ул. Джанаева, 67', 'Иристонский', '2', 42.00, '9/9', 'Косметический ремонт', 3500.00, NULL, NULL, NULL, NULL, 1000.00, NULL, 0.00, NULL, NULL, 'Лара', 'Через объявление', 'Суточно.ру № 1997728', 'До 5 гостей. Если гостей больше двух, доплата за ребёнка 3–10 лет — 300 ₽ в сутки, 11–15 лет — 400 ₽. Есть лифт и парковка. Условия для животных уточнить.', 'Не связывались', E'1–2 взрослых   3 500 ₽\n3 взрослых   4 000 ₽\n4 взрослых   4 500 ₽\n5 взрослых   5 000 ₽'),
    (15, 'проспект Мира, 21', 'Иристонский', '3', 150.00, '2/2', 'Капитальный ремонт', 12000.00, NULL, NULL, NULL, NULL, NULL, 'Уточнить', 0.00, NULL, NULL, 'Александра Гаппоева', 'Через объявление', 'Суточно.ру № 2183634', 'Апартаменты на 6 гостей. Три спальни, отдельная кухня, балкон и вид на горы. Есть детская кроватка. Условия для животных уточнить.', 'Не связывались', E'Один тариф для 1–6 гостей.\nПри заселении вшестером по 2 000 ₽ с человека.\nЗаезд с 14:00, выезд до 12:00.')
ON CONFLICT (num_in_sheet) DO NOTHING;


CREATE EXTENSION IF NOT EXISTS btree_gist;


CREATE TABLE IF NOT EXISTS public.apartment_bookings (
    id INTEGER GENERATED ALWAYS AS IDENTITY,      
    apartment_id INTEGER NOT NULL,                
    date_from DATE NOT NULL,                      
    date_to DATE NOT NULL,                        
    kind TEXT NOT NULL DEFAULT 'stub',            
    comment TEXT,                                 
    created_at TIMESTAMPTZ DEFAULT NOW(),        

   
    CONSTRAINT pk_apartment_bookings
        PRIMARY KEY (id),

    
    CONSTRAINT fk_bookings_apartment
        FOREIGN KEY (apartment_id)
        REFERENCES public.apartments (id)
        ON DELETE CASCADE,

    
    CONSTRAINT chk_bookings_date_range
        CHECK (date_to > date_from),

   
    CONSTRAINT excl_bookings_no_overlap
        EXCLUDE USING gist (
            apartment_id WITH =,
            daterange(date_from, date_to, '[)') WITH &&
        )
);


CREATE INDEX IF NOT EXISTS idx_bookings_apartment_dates
    ON public.apartment_bookings (apartment_id, date_from, date_to);


INSERT INTO public.apartment_bookings (apartment_id, date_from, date_to, kind, comment)
SELECT
    id,
    DATE '2026-12-20',
    DATE '2026-12-25',
    'stub',
    'Заглушка календаря на 5 ночей'
FROM public.apartments
WHERE num_in_sheet = 1;

SELECT
	a.num_in_sheet,
	a.address,
	a.district,
	a.price_per_night,
	b.id AS booking_id,
	b.date_from,
	b.date_to,
	b.kind,
	b.comment
FROM public.apartments AS a
INNER JOIN public.apartment_bookings AS b
	ON b.apartment_id = a.id
WHERE b.date_to > CURRENT_DATE
ORDER BY 
	b.date_from,
	a.num_in_sheet;


