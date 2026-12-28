# Спецификация проекта Parser Backend

**Дата:** 28.12.2026  
**Репозиторий:** `parser-backend` (ветка `feature/parser-mvp`)  
**Статус:** backend и SPA-админка (`parser-frontend`, Vue 3 + Vite) интегрированы и работают с реальными PostgreSQL/Redis/ARQ. Реализованы рассылки с отправкой через Битрикс24 (`crm.activity.add`, получатель и отправитель захардкожены), роли `admin`/`superadmin`, refresh-token авторизация и мониторинг. RAG и полная интеграция с Битрикс24 — следующие этапы.

Документ является источником истины по требованиям, архитектуре и принятым решениям. `README.md` — краткая инструкция для быстрого старта.

---

## 1. Контекст и цель

Проект — веб-парсер для Ступинского Торгового дома (СТД): обход сайтов, поиск B2B-сигналов
по алюминиевой продукции (алюминиевая лента, лист, профиль, труба и т.д.), извлечение
контактов и характеристик с последующей обработкой данных и рассылкой.

Долгосрочная схема:

1. Парсер обходит сайты и ищет информацию по приоритетным словам/фразам (алюминиевая продукция).
2. Извлекает данные: наименование, артикул, e-mail, телефон, описание/характеристики, ссылку на страницу.
3. Фильтрует и скорит по взвешенным правилам и сохраняет в БД.
4. RAG/LLM формирует описание и карточку товара по собранным данным.
5. Формируется рассылка по отделам/пользователям (e-mail, телефон, презентация).
6. Рассылка/лиды планируются через Битрикс24 (CRM + REST API/webhook).

**Текущий этап:** backend парсера (обход, извлечение, фильтрация/скоринг, PostgreSQL, Redis/ARQ,
WebSocket, экспорт, рассылки, роли, мониторинг) + frontend-админка `parser-frontend`
(Vue 3 + Vite, реальный API/WebSocket). Рассылки отправляются через Битрикс24 (базовая
отправка на захардкоженный адрес). RAG, полная интеграция с Битрикс24 (произвольные
получатели, маркетинговые кампании, статусы доставки) и планировщик в текущую реализацию не входят.

### Ключевые продуктовые решения

- Поиск идёт по **взвешенным словам и фразам** из `config/keywords.yaml`: приоритетные фразы
  (`алюминиевая лента`, `алюминиевая лента АД31`, `лента алюминиевая`, `лента из алюминия` и др.),
  связка «материал + продукт» (`алюминий`/`алюминиевый` + `лента`/`лист`/`профиль`/...),
  а также boost-термины (марки, покрытия, ГОСТ, отрасли). Словоформы — лемматизация pymorphy3,
  фразы — по последовательности лемм.
- Регион: **Россия**, русский язык.
- Источники: стартовый список в `config/sources.yaml` (Метапром, КУМЗ, РУСАЛ, Металлсервис,
  РЕАЛИТ, Алюмет) загружается в БД при первом запуске; дальше источники управляются через
  REST API и UI (создание, редактирование, включение/отключение, удаление с защитой истории).
- Компании: отдельная задача `company_search` ищет организации через четырёх провайдеров:
  **Checko API** (по кодам ОКВЭД и регионам; бесплатный тариф — 100 запросов/сутки, счётчик в Redis),
  **ProductCenter** и **Производитель.рф** (sitemap + карточки каталогов по ключевым словам, транслитерация slug),
  **Google Custom Search JSON API** (по ключевым словам, запросы вида `<слово> производитель`; 100 запросов/сутки,
  счётчик в Redis; из выдачи берутся сайты компаний, парсятся название, ИНН/ОГРН, e-mail, телефоны; соцсети,
  поисковики и маркетплейсы исключаются). Провайдеры реализованы через общий реестр `app/services/company_providers.py`
  (`CheckoProvider`, `CatalogProvider`, `GoogleProvider`). Результаты сохраняются в `companies` с дедупликацией
  по ИНН/домену/названию (case-insensitive для кириллицы) и связью с задачей (`run_companies`); контакты и сайт Checko
  догружаются по кнопке (`/company`, 1 запрос), затем из сайта компании создаётся источник парсера.
- Сферы (отрасли): дерево сфер любой глубины с ключевыми словами; товары связываются со сферами many-to-many
  (`item_industries`) автоматически по `keywords` при парсинге/пересчёте или вручную; ручные привязки не
  перезаписываются автоклассификацией.
- Поля товара: наименование, артикул, e-mail, телефон, описание, характеристики, URL страницы,
  источник, ключевые слова, скоринг (взвешенные баллы).
- Несколько e-mail/телефонов на странице: сохраняются все уникальные (в `emails`/`phones`), первые значения — также в `email`/`phone`.
- Авторизация: пользователи с ролями `admin` и `superadmin`. При старте из `.env` создаются
  `admin / admin` (роль `admin`) и `superadmin / 0757` (роль `superadmin`); пароли хранятся как scrypt-хэш.
  Access-JWT (1 сутки) передаётся в `Authorization: Bearer`; при входе с `remember=true` выдаётся
  refresh-JWT (30 суток) в HttpOnly-cookie `pf_refresh_token`, обновление — `POST /auth/refresh`.
- Рассылки: раздел «Рассылки» с черновиками и отправкой через Битрикс24 (`crm.activity.add`).
  Получатель захардкожен — `klavrenuk@yandex.ru`, отправитель в `MESSAGE_FROM` — `info@tdsm.ru`
  (фактический ящик отправки определяется настройками портала Битрикс24); в одной рассылке можно
  выбрать и товары, и компании одновременно; удалять можно только черновики.
- Доступ в UI: вкладка «Логи» в карточке задачи и страница «Мониторинг» доступны только роли
  `superadmin`; на уровне backend API логов/мониторинга доступно любому аутентифицированному пользователю.
- Запуск: ручной по API/кнопке; расписание — следующий этап.

---

## 2. Границы текущей реализации

### Входит

- FastAPI REST API + JWT-авторизация.
- WebSocket для статусов, прогресса, логов и отмены.
- Очередь задач Redis + ARQ worker.
- PostgreSQL 18 + SQLAlchemy async + Alembic.
- Конвейер: discovery → fetch → extract → normalize → filter → dedupe → save.
- Гибридная загрузка: `httpx` (основной режим) и Playwright Chromium (JS-сайты / fallback в режиме `auto`).
- Учёт `robots.txt`, задержки на домен, ретраи, файловый кэш HTML.
- Сессии источников: cookies/storage_state в зашифрованном виде, вход по форме через Playwright, проверка/переиспользование сессии, общий контекст браузера на источник в рамках запуска.
- Извлечение JSON-LD Product, HTML-фолбэк, CSS-селекторы для нетиповых сайтов.
- Сессии источников (`source_sessions`) с шифрованием и форменной авторизацией через Playwright; загрузка/сохранение cookies для httpx и storage_state для браузера.
- Экспорт CSV и XLSX.
- Рассылки: таблицы `mailings`/`mailing_recipients`/`mailing_items`/`mailing_companies`/`mailing_logs`,
  черновики, отправка через Битрикс24 (webhook, `crm.activity.add`), снимки товаров и компаний,
  фильтры/сортировки, история.
- Роли `admin`/`superadmin`, bootstrap обоих аккаунтов, refresh-JWT в HttpOnly-cookie, `/auth/refresh`, `/auth/logout`.
- Мониторинг: `GET /monitoring/overview` (система, активные задачи, статистика, ошибки, объёмы, источники) и UI-страница для суперадмина.
- Unit- и интеграционные тесты (pytest), `ruff`, `mypy`.

### Не входит

- RAG/embeddings/LLM-генерация карточек товаров.
- Полная интеграция с Битрикс24: произвольные получатели и ввод e-mail, маркетинговые кампании/сегменты, статусы доставки, лиды/компании. Сейчас реализована только базовая отправка одного письма на захардкоженный `klavrenuk@yandex.ru` через дело CRM.
- Генерация презентаций и вложений рассылки.
- Планировщик запусков по расписанию.
- Frontend-репозиторий `parser-frontend` уже реализован отдельно (Vue 3 + Vite); изменения UI — в его репозитории.
- Полноценная модель прав и управление пользователями (есть только роли `admin`/`superadmin`; API рассылок/логов/мониторинга не разграничивает их на backend).
- Продакшен-инфраструктура (Docker для всех сервисов, HTTPS, внешний мониторинг/алерты, бэкапы).

---

## 3. Сценарии использования

1. **Администратор входит** в систему (`POST /api/v1/auth/login`) и получает JWT.
2. **Запускает парсер** (`POST /api/v1/runs`, опционально с `source_keys`) — запуск получает статус `queued`, задача попадает в Redis/ARQ.
3. **Наблюдает выполнение** через WebSocket `/ws/runs/{run_id}`: `snapshot`, затем `status`, `stage`, `progress`, `log`, `result`.
4. **Смотрит результаты:** `GET /api/v1/items` или `/api/v1/runs/{id}/items` с фильтрами `run_id`, `source_id`, `q`, пагинацией.
5. **Отменяет запуск** через `POST /api/v1/runs/{id}/cancel` или WebSocket-команду `{"action":"cancel"}`.
6. **Выгружает результаты** в CSV/XLSX: `GET /api/v1/runs/{id}/export?format=csv|xlsx`.
7. **Создаёт рассылку** (`GET /mailings/recipients`, `POST /mailings`): получатель фиксирован (`klavrenuk@yandex.ru`), выбирает товары и/или компании, сохраняет черновик или отправляет письмо через Битрикс24; редактирует и удаляет черновики, смотрит историю.
8. **Суперадмин смотрит логи задачи** в её карточке (живые через WebSocket и историю через `GET /runs/{id}/logs`); обычный `admin` вкладку логов в UI не видит.
9. **Суперадмин открывает мониторинг** (`GET /api/v1/monitoring/overview`): статус системы, очередь, активные задачи, статистика за 24 часа/7 дней, последние ошибки, объёмы данных и проблемные источники.
10. Frontend открывает эти же API/WebSocket и показывает задачи, логи (только `superadmin`), рассылки, мониторинг (только `superadmin`) и остальные разделы.

---

## 4. Функциональные требования

### 4.1. Запуск и жизненный цикл

- Создание запуска: запись в `crawl_runs` (`queued`), параметры в `params` (`source_keys`, если передан), постановка ARQ-задачи `run_parser_job(run_id)` с `_job_id=f"run-{id}"`.
- Состояния: `queued → running → completed / failed / cancelled`.
- Если очередь недоступна, API возвращает `503`, запуск помечается `failed`.
- Перед стартом и между батчами проверяется отмена: флаг `cancel_requested` в БД и Redis-ключ `run:{id}:cancel` (TTL 86400). Если отмена запрошена до старта — запуск сразу `cancelled`. Отмена принимается только для задач в статусах `queued`/`running`; для завершённых задач `cancel_requested` не меняется, Redis-ключ не выставляется (`POST /runs/{id}/cancel` возвращает задачу как есть, WS-команда отвечает `status: "rejected"`).
- Ошибка источника/страницы не валит весь запуск: она логируется и увеличивает `errors_count`; при фатальной ошибке запуск получает `failed` с `error_message`.

### 4.2. Обход сайтов

- Старт с `start_urls` (по умолчанию `[base_url]`), канонизация URL: `http/https`, lowercasing scheme/netloc, удаление fragment и `utm_*`, сортировка query. Завершающий слэш пути сохраняется (важно для сайтов вроде `sibur.ru/ru/`).
- Остаёмся в пределах корневого домена источников (сравнение без `www.`). Внешние ссылки, `mailto:`, `tel:`, `javascript:` игнорируются.
- Ограничения: `max_pages` (иначе `DEFAULT_MAX_PAGES=500`), `max_depth` (иначе 5), `delay_seconds` (иначе 1.0).
- `include_patterns` (если заданы) и `exclude_patterns` (regex) фильтруют обнаруживаемые ссылки; по умолчанию исключаются расширения pdf/zip/rar/7z/офисные документы/изображения/медиа.
- Ссылки, матчащие `product_link_patterns`, добавляются в начало очереди (обходятся раньше).
- Загрузка батчами до `MAX_CONCURRENT_FETCHES=5`; задержка на домен реализована через `DomainRateLimiter` (сериализация запросов к домену).
- `robots.txt`: при `obey_robots: true` (по умолчанию) запрещённые URL пропускаются. Используется `urllib.robotparser`, кэш по origin; при недоступности robots.txt — доступ разрешается.
- HTTP: ретраи `HTTP_RETRIES=2` для сетевых ошибок и статусов 429/500/502/503/504 с экспоненциальной паузой; `REQUEST_TIMEOUT_SECONDS=20`; follow_redirects; User-Agent браузера + `ParserBot/0.1`.
- Playwright: headless Chromium; ограничение параллельности `PLAYWRIGHT_CONCURRENCY=1`; ожидание `domcontentloaded`, до 3 сек `networkidle`, 0.5 сек пауза, затем `page.content()`.
- Режимы источника: `http`, `browser`, `auto`. В `auto`: сначала httpx; Playwright используется, если страница выглядит клиентски-рендеримой (`#root`, `#app`, `__NEXT_DATA__`, `ng-version`, `__NUXT__`, много `<script>` при малом тексте), либо при 403/429/503 без данных, либо при ошибке httpx. Если браузер дал данные/существенно больший HTML, хост запоминается как browser-host до конца запуска.
- Сырой HTML сохраняется в `data/raw/<hash[:2]>/<sha256>.html` при статусе < 400 и `RAW_CACHE_ENABLED=true`. В `pages.content_hash` пишется SHA-256, даже если кэш отключён.

### 4.3. Извлечение данных

Порядок приоритета в `extract_items(html, url, selectors)`:

1. CSS-селекторы источника (`selectors.container`, `name`, `article`, `description`, `email`, `phone`) — если заданы и дали элементы.
2. JSON-LD (`<script type="application/ld+json">`), объекты с `@type`, содержащим `Product`; берутся `name`, `sku/mpn/productID/gtin*`, `description`, `additionalProperty` (name/value).
3. HTML-фолбэк: один элемент на страницу — имя из `h1` / `og:title` / `<title>`, описание = `meta description` + `og:description` + видимый текст (суммарно до 5000 символов; видимый текст дополняет meta, а не заменяется ею), артикул из `itemprop="sku"` или regex `Артикул|Код товара|SKU|Каталожный номер`, характеристики из таблиц и `<dl>`.

Контакты извлекаются со страницы целиком: `mailto:` + regex e-mail из текста, `tel:` + regex телефонов. Для селекторов контакты контейнера дополняют страничные.

Характеристики: пары из `table tr` (2+ ячейки), строки с `:` в одной ячейке, `dl dt/dd`. Ограничения: ключ ≤120, значение ≤500, до 40 пар; служебные заголовки вроде «Характеристика/Значение/Параметр/Наименование» отбрасываются. В HTML-фолбэке возможны шумовые пары из форм и таблиц (известное ограничение).

### 4.4. Нормализация

- Текст: схлопывание пробелов, trim.
- E-mail: lower-case, уникальные, regex, исключаются `example.com` и изображения.
- Телефоны: нормализация к `+7XXXXXXXXXX` для 10 цифр / 11 цифр на 7/8; прочие 10–15 цифр → `+<digits>`; уникальные.
- Артикул: trim, удаление пунктуации по краям, upper-case.
- URL: см. 4.2.

### 4.5. Фильтрация и скоринг по словам/фразам

Источник конфигурации: при создании запуска в `crawl_runs.params["search_config"]` сохраняется
снимок словаря — глобальная активная версия из `search_settings` (PostgreSQL) либо per-run override
из тела `POST /runs`. Воркер использует этот снимок; при его отсутствии/ошибке — активную версию
из БД, затем `config/keywords.yaml`.

Матчер `KeywordMatcher` применяет правила к полям `name`, `description`, `characteristics`
(характеристики склеиваются в текст key + value). Лемматизация — pymorphy3 (кэш), фразы
сравниваются по последовательности лемм; коды с цифрами (АД31, ГОСТ) в boost-терминах
сравниваются по сырым токенам (чтобы АД31Е не схлопывался в АД31).

Порядок правил:

1. **Приоритетные фразы (`priority_phrases`)** — список `{term, weight}`. Фраза ищется как
   непрерывная последовательность лемм в каждом поле. Вес поля: наименование ×1.5, описание ×1.0,
   характеристики ×1.0. Найденные фразы попадают в `keywords`, веса суммируются.
   Примеры приоритетов: `алюминиевая лента АД31` (14), `алюминиевая лента АД31Т1` (14),
   `алюминиевая лента` (10), `лента алюминиевая` (9), `лента из алюминия` (9),
   `алюминиевая катанка`/`алюминиевая катушка`/`алюминиевый рулон` (9), остальные продукты (6–8).
2. **Связка «материал + продукт» (fallback)** — срабатывает, только если ни одна приоритетная
   фраза не найдена: в товаре должен встретиться хотя бы один термин из `material_terms`
   (`алюминий`, `алюминиевый`, `aluminum`, `aluminium`, `al`) **и** хотя бы один из
   `product_terms` (`лента`, `рулон`, `лист`, `плита`, `фольга`, `профиль`, `труба`, `пруток`,
   `шина`, `полоса`, `штрипс`, `катанка`, `поковка`, `штамповка`, `биллет`, `сляб`, `слиток`,
   `заготовка`, `панель`, `кассета`). Базовый вес — `material_product_weight` (4.0), при
   наличии обоих в наименовании — ×1.5. Материал или продукт по отдельности не дают совпадения.
3. **Boost-термины (`boost_terms`)** — марки/сплавы (АД31, АМг2, Д16, 5052, 6063...),
   состояния/покрытия (PVDF, PUR, PE, RAL, анодирование, плакировка...), ГОСТы, отрасли
   (нефтехимия, теплообменники, вентиляция, фасады...). Каждый найденный boost добавляет
   `boost_weight` (1.0) к уже найденному совпадению; сами по себе boost-термины совпадение не дают.
   Коды марок матчатся по точному токену или префиксу (АД31 → АД31Т1, АМг2 → АМг2М).
4. **Legacy-термины (`terms`, `stop_words`)** — сохранены для обратной совместимости:
   плоский OR-список с лемматизацией/подстрокой (термины ≥5 символов), вес 2.0/1.0/1.0 по полям.
   В рабочем конфиге `terms` пуст.

Товар сохраняется, только если найден хотя бы один результат правил 1–4. `keywords` в ответе/БД —
список сработавших фраз/терминов/boost-терминов. `score` — взвешенные баллы (не процент),
округляется до 4 знаков; значение остаётся в API и экспорте, но в UI не отображается
(скрыто из списка товаров, карточки товара, выбора товаров для рассылки и предпросмотра настроек).

### 4.6. Дедупликация

- URL: очередь обхода хранит уникальные канонические URL.
- Товары в рамках одного источника/запуска: `DedupeTracker` — по нормализованному артикулу (casefold) и названию (casefold, длина ≥4).
- Между разными запусками дубликаты не удаляются (история запусков сохраняется).

### 4.7. Логи, статистика, события

- Счётчики запуска в `crawl_runs`: `pages_processed` (включая страницы с HTTP-ошибками), `items_found`, `errors_count`; обновляются после каждого батча.
- Логи пишутся в `run_logs` и публикуются событием `log`.
- События `progress` публикуются после каждого батча с ненулевыми изменениями; `stage` — старт/финиш источника; `status` — смена статуса; `result` — финальная сводка.
- Логи ошибок/предупреждений по страницам сохраняются в `run_logs` (может быть много записей при массовых ошибках).
- UI: вкладка «Логи» в карточке задачи отображается только роли `superadmin` (история из REST + live-события WebSocket); обычный `admin` вкладку не видит и запросов к `/runs/{id}/logs` не делает. На backend REST-эндпоинт логов и WebSocket-события логов не разграничены по роли — доступны любому аутентифицированному пользователю.

### 4.8. Экспорт

- CSV: UTF-8 с BOM (`utf-8-sig`), стандартный `csv`, заголовки на русском.
- XLSX: `openpyxl`, лист `items`.
- Колонки: ID, Наименование, Артикул, E-mail, Телефон, E-mail (все), Телефоны (все), Описание, Характеристики (JSON), URL страницы, Источник (`name (key)`), Ключевые слова, Сферы (имена через запятую), Скоринг, Дата.
- Защита от formula injection: строковые значения, начинающиеся с `=`, `+`, `-`, `@`, `\t`, `\r`, экранируются префиксом `'` в CSV и XLSX.
- `GET /api/v1/runs/{id}/export?format=csv|xlsx` — экспорт товаров конкретной задачи (404 если задачи нет).
- `GET /api/v1/items/export?run_id=&source_id=&q=&industry_id=&format=csv|xlsx` — экспорт товаров по тем же фильтрам,
  что и `GET /items` (без фильтров — все товары); файл `items.csv`/`items.xlsx`.
- Экспорт генерируется на лету и не сохраняется на диск.

### 4.9. Авторизация и безопасность

- Пользователи и роли: таблица `users` содержит поле `role` (`admin` / `superadmin`, по умолчанию `admin`). При старте `bootstrap_users` создаёт из `.env`:
  - `ADMIN_USERNAME`/`ADMIN_PASSWORD` (по умолчанию `admin / admin`) с ролью `admin`;
  - `SUPERADMIN_USERNAME`/`SUPERADMIN_PASSWORD` (по умолчанию `superadmin / 0757`) с ролью `superadmin`.
  Если пользователь уже есть, пароль не перезаписывается; существующему `superadmin` роль приводится к `superadmin`.
  Пароли хранятся как `scrypt`-хэш (`hashlib.scrypt`, соль 16 байт).
- Access-JWT: HS256, `sub=username`, `type=access`, срок `ACCESS_TOKEN_EXPIRE_MINUTES=1440` (24 ч), секрет `JWT_SECRET`. Передаётся в `Authorization: Bearer <token>`; WebSocket — в query `?token=` или заголовке `Authorization: Bearer`.
- Refresh-JWT: HS256, `sub=username`, `type=refresh`, `jti`, срок `REFRESH_TOKEN_EXPIRE_DAYS=30`; подписывается тем же `JWT_SECRET`; `decode_access_token` отклоняет токены с `type != access`, `decode_refresh_token` принимает только `type=refresh`.
- `POST /auth/login` принимает `{username, password, remember?: bool}`. При `remember=true` в ответе выставляется HttpOnly-cookie `pf_refresh_token` (`path=/api/v1/auth`, `SameSite` из `REFRESH_COOKIE_SAMESITE` (по умолчанию `lax`), `Secure` из `REFRESH_COOKIE_SECURE` (по умолчанию `false` для локального HTTP), `Max-Age` = `REFRESH_TOKEN_EXPIRE_DAYS`); при `remember=false` cookie удаляется.
- `POST /auth/refresh` читает refresh-cookie, проверяет подпись/тип/срок и активность пользователя, выдаёт новый access-token и перевыставляет refresh-cookie (скользящий срок), иначе `401`.
- `POST /auth/logout` (без обязательной авторизации) удаляет refresh-cookie, `204`.
- `GET /auth/me` возвращает `{id, username, role}`.
- Ограничений ролей на backend API нет: `get_current_user` проверяет только валидность access-token и активность пользователя. Роли используются в UI: вкладка «Логи» в карточке задачи и страница «Мониторинг» доступны только `superadmin`; маршрут `/monitoring` и пункт меню скрыты для `admin`.
- Refresh-токены stateless: отдельного blacklist/ротации с отзывом на сервере нет; отзыв происходит удалением cookie (logout/истечение срока) или сменой `JWT_SECRET`.
- WebSocket: невалидный токен → close code 4401, отсутствие запуска → 4404; при подключении snapshot содержит логи для любого аутентифицированного пользователя.
- Публичные эндпоинты: `/api/v1/health`, `/api/v1/health/ready`, `/api/v1/auth/login`, `/api/v1/auth/refresh`, `/api/v1/auth/logout`.
- CORS: `CORS_ORIGINS` (по умолчанию `http://localhost:5173`), `allow_credentials=true` (нужно для refresh-cookie).
- Значения по умолчанию (`admin/admin`, `superadmin/0757`, dev-JWT) допустимы только для локального запуска; перед продакшеном обязательна замена.

### 4.10. Сессии источников

- Сессии включаются только при наличии блока `auth` у источника в `sources.yaml`; для публичных сайтов поведение не меняется.
- `auth` (тип `form`): `login_url`, `username_env`, `password_env`, `username_selector`, `password_selector`, `submit_selector`, `success_selector`, `success_url_contains`, `check_url`, `check_selector`, `session_ttl_minutes`. Логин/пароль берутся из переменных окружения (имена — в конфиге), не хранятся в YAML/БД/логах.
- Сессия хранится в `source_sessions` (одна на источник) в поле `payload_encrypted` (Fernet, ключ `SESSION_ENCRYPTION_KEY`) и содержит `storage_state` Playwright и cookies для httpx; срок действия — `expires_at` (`session_ttl_minutes` или `SESSION_DEFAULT_TTL_MINUTES`).
- В начале источника: загрузить сессию из БД; если истекла/не расшифровалась — считать отсутствующей; при `check_url` проверить валидность через Playwright (`check_selector` должен быть виден); при невалидной — удалить и выполнить вход; при отсутствии сессии — выполнить вход по форме (`success_selector` и/или `success_url_contains` как критерии успеха), сохранить `storage_state` и cookies.
- Cookies загружаются в httpx-клиент перед обходом; Playwright-контекст на источник создаётся с `storage_state` и переиспользуется для всех страниц источника; в конце источника обновлённые `storage_state` и cookies сохраняются в БД.
- Если для источника с `auth` не заданы переменные окружения с логином/паролем — источник завершается ошибкой (`SourceAuthError`), запись в лог и `errors_count`.
- При ошибке сохранения сессии обход не прерывается (warning в лог). Контекст браузера и cookies httpx очищаются после каждого источника.

### 4.11. Сферы (отрасли, дерево) и привязка товаров

- Сферы хранятся в виде дерева: корневой узел (`parent_id = null`) может содержать подкатегории любой глубины; у одного узла может быть много дочерних.
- Поля сферы: `id`, `parent_id` (self-FK на `industries.id`, `ON DELETE RESTRICT`), `name` (обязательное, 1–255), `description` (опционально, текст), `keywords` (`JSONB`, список слов/фраз для автоклассификации, по умолчанию `[]`), `created_at`, `updated_at`. Поле `sort_order` отсутствует; соседи сортируются по `name` (case-insensitive, ICU-коллация `und-x-icu`), затем по `id`.
- Внутри одного родителя названия дочерних сфер не должны повторяться (case-insensitive, ICU-коллация до `lower()`); проверка на уровне сервиса → `409`. На разных уровнях/ветках одинаковые названия допустимы.
- Иерархия без циклов: при изменении `parent_id` запрещено делать родителем сам узел или любого его потомка (`409`).
- Удаление: только лист (без дочерних сфер); при наличии детей — `409`. Связи товаров с удаляемой сферой удаляются каскадно (`item_industries` FK `ON DELETE CASCADE`), сами товары сохраняются. Привязка компаний к сферам в текущей реализации не реализована.
- API:
  - `GET /api/v1/industries` — дерево: массив корневых узлов, у каждого `children` (рекурсивно), `items_count` (количество уникальных товаров в поддереве, включая дочерние сферы), `keywords`, `description`, `created_at`, `updated_at`;
  - `GET /api/v1/industries/{id}` — узел с `children`; `404` если нет;
  - `POST /api/v1/industries` — создать сферу/подкатегорию: `{name, parent_id?, description?, keywords?}`; `201`, ошибки `404` (родитель не найден), `409` (дубль имени у родителя), `422`;
  - `PUT /api/v1/industries/{id}` — изменить `name`, `parent_id`, `description`, `keywords`; проверка циклов и дублей; `200`/`404`/`409`/`422`;
  - `DELETE /api/v1/industries/{id}` — удалить лист; `204`/`404`/`409`.
- Связь товаров и сфер — **many-to-many** через `item_industries` (`item_id`, `industry_id`, `is_manual`, `created_at`; PK `(item_id, industry_id)`). У товара может быть несколько сфер; в `ItemResponse` — `industries: [{id, name}]`.
- **Автоматическая классификация:** `IndustryClassifier` (`app/parser/filter/industries.py`) сравнивает `name`, `description`, `characteristics` товара с `keywords` сфер (лемматизация pymorphy3, сравнение по последовательности лемм). Выбираются сферы с максимальным числом совпадений; при равенстве — более глубокая; если среди лидеров есть предок и потомок, предок отбрасывается (остаётся более конкретная сфера); результат ограничен 5 сферами. При сохранении товара в pipeline для товаров без ручного переопределения создаются auto-связи (`is_manual=false`).
- **Ручная привязка:** `PUT /api/v1/items/{id}/industries` с `{industry_ids: int[]}` заменяет набор сфер товара (пустой список допустим) и выставляет `is_manual=true` у связей и `items.industries_manual=true`; после этого автоклассификация и пересчёт не трогают товар. Проверка существования сфер: `422` при неизвестных id; `404` если товара нет.
- **Пересчёт существующих товаров:** при создании сферы с непустыми `keywords`, при изменении `keywords` или `parent_id`, а также при удалении сферы с непустыми `keywords` запускается `IndustryService.reclassify_items()`: товары без ручного переопределения обрабатываются батчами по 500, связи обновляются diff'ом (удаляются только исчезнувшие auto-связи и добавляются новые); товары вне батча, ручные привязки и новые товары, добавленные парсером параллельно, не затрагиваются. Пересчёт и ручное назначение сериализуются PostgreSQL advisory-lock (`727270`).
- **Фильтрация:** `GET /api/v1/items`, `GET /api/v1/runs/{id}/items`, `GET /api/v1/items/export` поддерживают `industry_id` — возвращаются товары выбранной сферы и всех её дочерних сфер (рекурсивный обход дерева). Несуществующий `industry_id` даёт пустую выдачу.
- Аутентификация: все эндпоинты `/industries`, изменение сфер товара и фильтры защищены JWT, как и остальные административные API.

### 4.12. Рассылки

- Получатель захардкожен — один контакт `klavrenuk@yandex.ru` (`bitrix_id="hardcoded"`, `name="klavrenuk"`); `GET /mailings/recipients` возвращает только его. Поле `recipient_ids` в запросе принимается для совместимости, но игнорируется; справочник контактов в UI не ведётся.
- Рассылка может содержать **товары и/или компании одновременно**: `item_ids` и `company_ids` независимы и оба необязательны (текстовая рассылка тоже допустима); поле `content_type` удалено миграцией `0009_drop_mailing_content_type`.
- При сохранении товары и компании фиксируются снимками в `mailing_items` (имя, артикул, URL, характеристики) и `mailing_companies` (название, ИНН, сайт, регион, e-mail, телефоны); FK на исходные записи — `ON DELETE SET NULL`, снимки сохраняются.
- Поля рассылки: `title` (обязательно), `subject` (обязательно), `body` (опционально), `action` (`draft` | `send`), `recipient_ids` (игнорируется), `item_ids`, `company_ids`. Неизвестные ID товаров/компаний → `422`; для `action=send` получатель в запросе не требуется (он захардкожен).
- Отправка через Битрикс24 (`app/services/bitrix24.py`): webhook из `BITRIX24_WEBHOOK_URL` (scope `crm`), запросы `application/x-www-form-urlencoded`. `send_email()` находит контакт по email (`crm.duplicate.findbycomm`), при отсутствии создаёт (`crm.contact.add`), получает ID пользователя вебхука (`profile`) и создаёт дело-письмо (`crm.activity.add`: `TYPE_ID=4`, `DIRECTION=2`, `COMPLETED=Y`, `OWNER_TYPE_ID=3`, `COMMUNICATIONS` с email, `SETTINGS.MESSAGE_FROM="Ступинский Торговый Дом <info@tdsm.ru>"`, `DISABLE_SENDING_MESSAGE_COPY=Y`). REST 3.0 `mail.message.send` на self-hosted портале недоступен (`ERROR_METHOD_NOT_FOUND`). Тело письма — HTML из текста рассылки и снимков товаров/компаний.
- Создание: статус `draft`, в рассылке сразу один получатель `pending` (`recipients_count=1`); при `action=send` синхронно выполняется отправка. Успех: рассылка `completed`, получатель `sent` (`sent_at`), `sent_count=1`, запись в `mailing_logs`. Ошибка Битрикса: рассылка `failed`, `error_count=1`, `error_message`, получатель `failed` с текстом ошибки, лог уровня `error`, API возвращает `502` (запись остаётся в БД). Поля `recipients_count`, `sent_count`, `error_count`, `error_message`, `started_at`, `finished_at` заполняются в БД.
- Редактировать и удалять можно только черновики (`status=draft`); для отправленной/завершённой/ошибочной рассылки `PUT`/`DELETE` возвращают `409`. При отправке черновика через `PUT` в случае ошибки Битрикса статус возвращается в `draft` (можно повторить отправку), ошибка и лог сохраняются.
- В Битриксе письмо видно как «Исходящее письмо» в таймлайне контакта `klavrenuk`; фактический ящик отправки определяется настройками портала (на рабочем портале письма уходят с `marketolog@tdsm.ru`, несмотря на `MESSAGE_FROM` с `info@tdsm.ru`). Статус доставки не отслеживается: `crm.activity.add` подтверждает создание дела и отправку (`IS_MESSAGE_SENT`).
- Список `GET /mailings` поддерживает фильтры `q` (по названию/теме), `status`, `content` (`products` | `companies` | `both`), `created_by`, `date_from`, `date_to`, сортировку `sort_by` (`created_at`, `id`, `title`, `status`, `created_by`, `sent_count`, `recipients_count`) и `sort_order` (`asc`/`desc`), пагинацию `limit`/`offset`.
- Список в UI показывает контент как «Товары: N · Компании: M» (или «—»), статусы — «Черновик» / «Отправлено» / «Ошибка»; карточка `/mailings/:id` показывает получателей, счётчики, товары, компании и логи.

### 4.13. Роли и доступ

- Роль хранится в `users.role` (`admin` / `superadmin`); миграция `0010_add_user_role` проставляет существующим пользователям `admin`.
- При старте создаются оба аккаунта из `.env`: `admin / admin` (роль `admin`) и `superadmin / 0757` (роль `superadmin`); `GET /auth/me` отдаёт `role`.
- Разграничение реализовано только в UI:
  - вкладка «Логи» в карточке задачи и запрос `GET /runs/{id}/logs` с фронтенда — только для `superadmin`; обычный `admin` видит вместо вкладок блок результатов (товары/компании) и логов не запрашивает;
  - пункт меню «Мониторинг» (в самом низу меню) и маршрут `/monitoring` — только для `superadmin`; при прямом переходе `admin` перенаправляется на `/tasks`.
- Backend API логов, рассылок и мониторинга доступны любому аутентифицированному пользователю (проверка только `get_current_user`); ограничений по роли на backend нет.

### 4.14. Мониторинг

- `GET /api/v1/monitoring/overview` (требует JWT; UI-страница `/monitoring` только для `superadmin`) возвращает одним запросом `MonitoringOverviewResponse`:
  - `generated_at`;
  - `system`: `status` (`ok` / `degraded`), `checks` по `api`, `database` (`SELECT 1`), `redis` (`PING`), `worker`, а также `queue_size` (`ZCARD arq:queue`). Статус worker определяется по ключу `arq:queue:health-check` (ARQ worker пишет его с `health_check_interval=30` секунд, TTL 31 секунда; в `detail` — строка `j_complete/j_failed/j_retried/j_ongoing/queued`);
  - `active_tasks`: до 50 задач в статусах `queued`/`running` с прогрессом, `last_log_at` и флагом `stale` (`running`, если с последнего лога/старта/создания прошло больше 15 минут);
  - `stats_24h` и `stats_7d`: агрегаты по `crawl_runs.created_at` за период — `runs_total`, `runs_completed`, `runs_failed`, `runs_cancelled`, `runs_active`, `pages_processed`, `items_found`, `errors_count`, `avg_duration_seconds` (среднее по завершённым запускам);
  - `recent_errors`: последние 30 записей `run_logs` с уровнями `warning`/`error` (новые первыми);
  - `volumes`: товары и компании всего/за 24ч/за 7д; рассылки всего/черновики/отправленные/с ошибками (`error_count > 0`);
  - `sources`: всего/включено и до 10 включённых источников без новых товаров за 7 дней (`without_items_7d`) с `items_total` и `last_item_at`.
- UI страницы мониторинга не имеет автообновления: данные обновляются кнопкой «Обновить».

---

## 5. Архитектура

### Слои

```
Presentation: FastAPI REST + WebSocket
        │
Application: AuthService, RunService, PipelineService, EventBus, ExportService
        │
        ├── Domain: parser (discovery, fetch, extract, normalize, filter, dedupe)
        │
        └── Infrastructure: repositories → PostgreSQL;
                            Redis (ARQ + Pub/Sub);
                            файловый кэш HTML, YAML-конфиги, логи
```

Зависимости направлены только вниз: `api/ws → services → parser / repositories → db`. Доменный парсер не импортирует FastAPI/БД/Redis. `repositories` — единственное место SQLAlchemy-запросов. Pydantic-схемы (`app/schemas`) отделены от ORM-моделей (`app/db/models`) и доменных dataclass-моделей (`app/parser/models`).

### Компоненты

- **`app/api`** — тонкие роутеры, зависимости (`get_current_user`, сессия БД, Redis, ARQ pool).
- **`app/ws`** — WebSocket-роутер, snapshot, подписка на Redis Pub/Sub, обработка команд, forward событий.
- **`app/services`** — бизнес-логика и оркестрация. `CompanySearchService` оркестрирует провайдеров компаний через реестр `company_providers.py` (`CheckoProvider`, `CatalogProvider` для ProductCenter/Производитель.рф, `GoogleProvider`); общие функции разбора карточек сайтов и HTTP-клиент — в `site_parsing.py`; `IndustryService` отвечает за дерево сфер, ручную привязку и батч-пересчёт товаров; `ExportService` — CSV/XLSX с экранированием формул; `MailingService` — рассылки (захардкоженный получатель, снимки товаров/компаний, сборка HTML-письма, отправка через `bitrix24.send_email`, статусы и логи); `bitrix24.py` — клиент Битрикс24 (webhook, `crm.activity.add`); `MonitoringService` — сводка состояния системы и парсера для `/monitoring/overview`.
- **`app/parser`** — независимый доменный слой парсинга.
- **`app/repositories`** — доступ к данным.
- **`app/db`** — engine/session (async SQLAlchemy + asyncpg), ORM-модели, enums.
- **`app/tasks`** — ARQ worker (`run_parser_job`, `run_company_search_job`), health-check (`health_check_interval=30`).
- **`app/core`** — настройки, JWT/пароли, логирование, очередь Redis, исключения.

### Поток задачи

1. API создаёт `crawl_runs` и кладёт `run_parser_job` в Redis (ARQ).
2. Worker (`arq app.tasks.worker.WorkerSettings`) поднимает задачу, создаёт `PipelineService` с отдельным Redis-клиентом.
3. Pipeline загружает запуск, переводит в `running`, читает включённые источники из таблицы `sources` (включая фильтр `source_keys`), загружает ключевые слова.
4. Для каждого источника: BFS-очередь URL → батч fetch/extract → запись страниц/товаров/статистики → discovery новых ссылок → события в Redis.
5. Завершение: `completed`/`cancelled`/`failed`, событие `result`.
6. FastAPI через Pub/Sub получает события и отправляет их WebSocket-клиентам; `snapshot` собирается из PostgreSQL.

### Инфраструктурные решения

- PostgreSQL используется с самого начала (не SQLite).
- Redis + ARQ используются для очереди и событий; Redis не является хранилищем данных.
- Сейчас в Docker работают только PostgreSQL и Redis; API и worker запускаются локально на Windows. Позже всё переносится в общий Docker Compose без изменения кода.
- `worker`: `max_jobs=2`, `job_timeout=4 часа`, `keep_result=3600`, `health_check_interval=30` (ключ `arq:queue:health-check` с TTL 31 с используется мониторингом).
- `arq` RedisSettings строятся из `REDIS_URL`; адреса localhost заменены на `127.0.0.1` из-за таймаутов подключения к IPv6 localhost на Windows.

---

## 6. Модель данных PostgreSQL

### `users`
`id`, `username` (unique), `password_hash`, `role` (`String(20)`, default `'admin'`, значения `admin` / `superadmin`), `is_active`, `created_at`.

### `sources`
`id`, `key` (unique), `name`, `base_url`, `start_urls` JSONB, `mode`, `max_pages`, `max_depth`, `delay_seconds`, `obey_robots`, `include_patterns` JSONB, `exclude_patterns` JSONB, `product_link_patterns` JSONB, `selectors` JSONB, `enabled`, `created_at`, `updated_at`.

Стартовые данные загружаются из `config/sources.yaml` только если таблица пуста (первый запуск). Дальше источник хранится в БД и управляется через API `GET/POST/PUT/DELETE /sources` (CRUD в UI); `pipeline_service` и `sync_configs` больше не перезаписывают правки из YAML.

### `crawl_runs`
`id`, `kind` (`crawl` | `company_search`), `status`, `trigger` (`manual`), `cancel_requested`, `pages_processed`, `items_found`, `errors_count`, `error_message`, `params` JSONB, `created_at`, `started_at`, `finished_at`.

Для `company_search`: `params` содержит `providers`, `okved_codes`, `keywords`, `regions` (список кодов регионов; пусто — вся Россия), `active_only`; `pages_processed` — количество запросов к Checko/шагов по каталогам, `items_found` — количество компаний, привязанных к задаче.

### `industries`
`id`, `parent_id` FK на `industries.id` RESTRICT nullable, `name`, `description`, `keywords` JSONB (список строк, по умолчанию `[]`), `created_at`, `updated_at`. Индекс по `parent_id`. `sort_order` отсутствует. Хранит дерево сфер/подкатегорий; подробности — в разделе 4.11.

### `item_industries`
`item_id` FK на `items.id` CASCADE, `industry_id` FK на `industries.id` CASCADE, `is_manual` boolean (по умолчанию `false`), `created_at`; PK (`item_id`, `industry_id`), индекс по `industry_id`. Связь many-to-many товаров и сфер; `is_manual=true` — ручная привязка (не перезаписывается автоклассификацией).

### `companies`
`id`, `inn` (unique nullable), `ogrn`, `name`, `full_name`, `status`, `okved_main`, `okved_codes` JSONB, `region`, `region_code`, `city`, `address`, `website`, `website_domain` (index), `emails` JSONB, `phones` JSONB, `origins` JSONB (список источников: `{provider, external_id, url}`), `source_id` FK SET NULL, `created_at`, `updated_at`. Поля `industry_id` нет (привязка компаний к сферам не реализована).

### `run_companies`
`run_id` FK CASCADE, `company_id` FK CASCADE, `provider`, `matched_okved`, `created_at`; PK (`run_id`, `company_id`). Связывает компании с задачей поиска и обеспечивает дедупликацию в выдаче задачи.

### `pages`
`id`, `run_id` FK CASCADE, `source_id` FK CASCADE, `url`, `final_url`, `status_code`, `fetch_mode`, `depth`, `content_hash`, `raw_path`, `is_relevant`, `created_at`.

### `items`
`id`, `run_id` FK CASCADE, `source_id` FK CASCADE, `page_id` FK SET NULL, `url`, `name`, `article`, `email`, `phone`, `emails` JSONB, `phones` JSONB, `description`, `characteristics` JSONB, `keywords` JSONB, `score`, `industries_manual` boolean (по умолчанию `false` — ручное переопределение сфер), `created_at`. Связь со сферами — через `item_industries`.

### `run_logs`
`id`, `run_id` FK CASCADE, `level`, `message`, `created_at`.

### `mailings`
`id`, `title`, `subject`, `body`, `status` (`draft` | `completed` | `failed`), `created_by`, `created_at`, `updated_at`, `started_at`, `finished_at`, `recipients_count`, `sent_count`, `error_count`, `error_message`. Поле `content_type` удалено миграцией `0009_drop_mailing_content_type` — товары и компании могут быть в одной рассылке.

### `mailing_recipients`
`id`, `mailing_id` FK CASCADE, `bitrix_id`, `name`, `email`, `department`, `status` (`pending` | `sent` | `failed`), `error`, `sent_at`, `created_at`. Для захардкоженного получателя `bitrix_id="hardcoded"`, `name="klavrenuk"`, `email="klavrenuk@yandex.ru"`.

### `mailing_items`
`id`, `mailing_id` FK CASCADE, `item_id` FK `items.id` SET NULL, `position`, `name`, `article`, `url`, `characteristics` JSONB, `created_at`.

### `mailing_companies`
`id`, `mailing_id` FK CASCADE, `company_id` FK `companies.id` SET NULL, `position`, `name`, `inn`, `website`, `region`, `emails` JSONB, `phones` JSONB, `created_at`.

### `mailing_logs`
`id`, `mailing_id` FK CASCADE, `level`, `message`, `created_at`.

### `source_sessions`
`id`, `source_id` FK CASCADE unique, `payload_encrypted` (зашифрованный JSON: `storage_state`, `http_cookies`), `status`, `expires_at`, `created_at`, `updated_at`.

### `search_settings`
`id`, `version` (unique), `config` JSONB (полный `KeywordConfig`: `priority_phrases`, `material_terms`, `product_terms`, `material_product_weight`, `boost_terms`, `boost_weight`, legacy `terms`/`stop_words`), `comment`, `created_by` (username), `created_at`, `is_active`.

Хранит все версии глобального словаря поиска; активна ровно одна версия (partial unique index
`uq_search_settings_active` по `is_active`). При первом старте создаётся версия 1 из
`config/keywords.yaml` (`created_by=system`).

Сырой HTML хранится в файлах `data/raw/`, не в БД. Экспорт — файлы на лету.

---

## 7. REST API

Префикс: `/api/v1`. Аутентификация: `Authorization: Bearer <JWT>` (кроме health и login).

| Метод | Путь | Описание |
|---|---|---|
| GET | `/health` | `{status, app, version}` |
| GET | `/health/ready` | Проверка `SELECT 1` в PostgreSQL и `PING` Redis; 200 или 503 |
| POST | `/auth/login` | `{username, password, remember?: bool}` → `{access_token, token_type}`; при `remember=true` ставит HttpOnly-cookie `pf_refresh_token`, при `false` удаляет cookie; 401 при ошибке |
| POST | `/auth/refresh` | Читает refresh-cookie, проверяет refresh-JWT и активность пользователя → новый `access_token` + перевыставленная refresh-cookie; 401 если cookie нет/невалидна |
| POST | `/auth/logout` | Удаляет refresh-cookie; 204 |
| GET | `/auth/me` | `{id, username, role}` (`role`: `admin` / `superadmin`) |
| POST | `/runs` | Создать задачу; для обхода — `{"source_keys": [...], "search_config": {...}}`, для поиска компаний — `{"kind": "company_search", "company_search": {"providers": ["checko", "productcenter", "proizvoditel_rf", "google"], "okved_codes": [...], "keywords": [...], "regions": ["77"], "active_only": true}}`; 201 `RunResponse`; 503 если очередь недоступна |
| GET | `/runs?limit&offset` | `{items: RunResponse[], total, limit, offset}` |
| GET | `/runs/{id}` | `RunResponse` или 404 |
| POST | `/runs/{id}/cancel` | Выставляет `cancel_requested` и Redis-ключ отмены только для `queued`/`running`; для завершённых задач возвращает запуск без изменений; возвращает запуск |
| GET | `/runs/{id}/logs?limit` | Логи запуска (последние N, в хронологическом порядке); доступны любому аутентифицированному пользователю, в UI вкладку видит только `superadmin` |
| GET | `/items?run_id&source_id&q&industry_id&limit&offset` | Товары; `q` ищет по name/description/article/email/url (ILIKE); `industry_id` фильтрует по сфере и всем её дочерним сферам |
| GET | `/runs/{id}/items?source_id&q&industry_id&limit&offset` | Товары запуска; 404 если запуска нет |
| PUT | `/items/{id}/industries` | Заменить сферы товара вручную (`{industry_ids: int[]}`); выставляет `industries_manual=true`; 200 `ItemResponse`; 404 если товара нет; 422 при неизвестных сферах |
| GET | `/sources` | Список источников |
| POST | `/sources` | Создать источник (`SourceCreateRequest`); 201; 409 при занятом `key`; 422 при ошибках валидации |
| GET | `/sources/{id}` | Источник по ID; 404 если нет |
| PUT | `/sources/{id}` | Полностью обновить источник (`SourceUpdateRequest`); 404/409/422 |
| DELETE | `/sources/{id}` | Удалить источник; 204; 404 если нет; 409 если у него уже есть страницы/товары (защита истории) |
| GET | `/companies?run_id&q&region&has_website&limit&offset` | Список сохранённых компаний (поиск по названию/ИНН/сайту, фильтры, привязка к задаче через `run_id`) |
| GET | `/companies/{id}` | Карточка компании; 404 если нет |
| POST | `/companies/{id}/enrich` | Загрузить контакты и сайт через Checko `/company` (тратит 1 запрос из дневного лимита); 429/502/503 при ошибках Checko |
| POST | `/companies/{id}/source` | Создать источник парсера из сайта компании (ключ `co-{ИНН}`, включает `include_patterns` по домену); 201 `SourceResponse`; 400 если сайт не указан |
| GET | `/industries` | Дерево сфер: корневые узлы с рекурсивным `children`, `items_count`, `keywords`; сортировка по `name` (ICU, case-insensitive), затем `id` |
| GET | `/industries/{id}` | Узел сферы с `children`; 404 если нет |
| POST | `/industries` | Создать сферу/подкатегорию (`{name, parent_id?, description?, keywords?}`); 201; 404/409/422 |
| PUT | `/industries/{id}` | Изменить сферу (название, родитель, описание, `keywords`); проверка циклов и дублей; 200/404/409/422; при смене `keywords`/`parent_id` запускается пересчёт товаров |
| DELETE | `/industries/{id}` | Удалить лист; связи с товарами удаляются каскадно; 204/404/409 (есть подкатегории) |
| GET | `/runs/{id}/export?format=csv\|xlsx` | Файл с `Content-Disposition: attachment`; 404 если запуска нет |
| GET | `/items/export?run_id&source_id&q&industry_id&format=csv\|xlsx` | Файл экспорта товаров по фильтрам (`items.csv`/`items.xlsx`) |
| GET | `/search-settings` | Активная версия глобального словаря + метаданные |
| PUT | `/search-settings` | `{config, comment?}` → валидация и новая активная версия словаря |
| GET | `/search-settings/history?limit&offset` | `{items: SearchSettingsResponse[], total}` — все версии (limit 1–200) |
| POST | `/search-settings/{version}/restore` | Создать новую версию на основе указанной; 404 если версии нет |
| POST | `/search-settings/preview` | `{name, description, characteristics, config?}` → `{keywords, score, matched}` без сохранения (config — для проверки несохранённых настроек) |
| GET | `/monitoring/overview` | Сводка мониторинга: `generated_at`, `system`, `active_tasks`, `stats_24h`, `stats_7d`, `recent_errors`, `volumes`, `sources` (см. 4.14) |
| GET | `/mailings/recipients` | Захардкоженный получатель `klavrenuk@yandex.ru` (`bitrix_id="hardcoded"`) |
| GET | `/mailings?q&status&content&created_by&date_from&date_to&sort_by&sort_order&limit&offset` | Список рассылок (`content`: `products` / `companies` / `both`); `{items, total, limit, offset}` |
| POST | `/mailings` | Создать рассылку: `{title, subject, body?, recipient_ids?, item_ids, company_ids, action: "draft" \| "send"}`; `recipient_ids` игнорируется (получатель захардкожен); при `send` — отправка через Битрикс24; 201 `MailingDetailResponse`; 422 при неизвестных ID товаров/компаний; 502 при ошибке отправки (рассылка сохраняется как `failed`) |
| GET | `/mailings/{id}` | Карточка рассылки с получателями, товарами, компаниями и логами; 404 если нет |
| PUT | `/mailings/{id}` | Полное обновление рассылки теми же полями; только для черновика (`draft`), иначе 409; 404/422; при `send` — отправка через Битрикс24, ошибка → 502 (статус остаётся `draft`) |
| DELETE | `/mailings/{id}` | Удалить черновик; 204; 404 если нет; 409 если рассылка не черновик |

Ограничения пагинации: `limit` для `/runs` 1–100, для items 1–500, для рассылок 1–100, offset ≥ 0, логи 1–1000.

`RunResponse`: `id, kind, status, trigger, cancel_requested, pages_processed, items_found, errors_count, error_message, params, created_at, started_at, finished_at`.

`ItemResponse`: `id, run_id, source_id, page_id, url, name, article, email, phone, emails, phones, description, characteristics, keywords, score, industries` (список `{id, name}`), `created_at`.

`SourceResponse`: поля `sources` + `created_at/updated_at`.
`SourceCreateRequest` / `SourceUpdateRequest`: `key` (латиница в нижнем регистре, цифры, `-`, `_`, до 100), `name`, `base_url` (`http/https`), `start_urls` (если пусто — `[base_url]`), `mode` (`auto`/`http`/`browser`), `max_pages` (1–100000 или null), `max_depth` (0–50 или null), `delay_seconds` (0–3600 или null), `obey_robots`, `include_patterns`, `exclude_patterns`, `product_link_patterns`, `selectors` (JSON-объект), `auth` (JSON-объект, валидируется по `SourceAuthConfig`), `enabled`.
`CompanyResponse`: `id, inn, ogrn, name, full_name, status, okved_main, okved_codes, region, region_code, city, address, website, website_domain, emails, phones, origins, source_id, created_at, updated_at`.
`IndustryResponse`: `id, parent_id, name, description, keywords, items_count, children` (рекурсивно), `created_at, updated_at`.
`IndustryCreateRequest` / `IndustryUpdateRequest`: `name` (1–255), `parent_id` (int | null), `description` (string | null; пустая строка нормализуется в null), `keywords` (список строк; trim, пустые отбрасываются, дубликаты без учёта регистра удаляются).
`ItemIndustriesUpdateRequest`: `industry_ids` (список int; дубликаты игнорируются; `[]` очищает ручной набор сфер).
`CompanySearchParams`: `providers` (`checko` / `productcenter` / `proizvoditel_rf` / `google`, минимум 1), `okved_codes` (обязательны при выбранном Checko), `keywords` (обязательны при выбранных ProductCenter/Производитель.рф/Google; передаются как есть, без автоматического маппинга по ОКВЭД), `regions` (список двухзначных кодов регионов; пусто — вся Россия; Checko делает отдельный запрос на каждый код ОКВЭД × регион), `active_only`.
`MailingResponse`: `id, title, subject, body, status, created_by, created_at, updated_at, started_at, finished_at, recipients_count, sent_count, error_count, error_message, items_count, companies_count`; `MailingDetailResponse` добавляет `recipients`, `items`, `companies`, `logs`. `MailingCreateRequest`: `title` (1–255), `subject` (1–500), `body`, `recipient_ids`, `item_ids`, `company_ids`, `action` (`send`/`draft`); дубликаты ID удаляются.
`MonitoringOverviewResponse`: `generated_at`, `system {status, checks[{key,name,status,detail}], queue_size}`, `active_tasks`, `stats_24h`, `stats_7d`, `recent_errors`, `volumes`, `sources` (см. 4.14).

Swagger UI: `/docs`, ReDoc: `/redoc`, OpenAPI: `/openapi.json`.

---

## 8. WebSocket

- URL: `ws://127.0.0.1:8000/ws/runs/{run_id}?token=<JWT>` (также поддерживается заголовок `Authorization: Bearer`).
- Сразу после подключения: `snapshot`:
  ```json
  {
    "type": "snapshot",
    "run_id": 1,
    "data": {
      "run": { "...RunResponse..." : "..." },
      "logs": [ { "id": 1, "run_id": 1, "level": "info", "message": "...", "created_at": "..." } ]
    }
  }
  ```
- Live-события (формат `WsEvent`):
  ```json
  {"seq": 1, "type": "progress", "run_id": 1, "data": {...}, "ts": "ISO8601"}
  ```
  `seq` — инкремент Redis-ключа `run:{id}:seq`; события публикуются в канал `run:{id}:events`.
- Типы: `status`, `stage`, `progress`, `log`, `result`, `error`.
- `progress` содержит `source_key` (когда есть), `pages_processed`, `items_found`, `errors_count`.
- `stage`: `{"stage":"source","source_key":"chemport","status":"started|finished"}`.
- Клиент → сервер: `{"action":"cancel"}`; для активной задачи сервер выставляет отмену в БД + Redis и отвечает `{"type":"command","run_id":...,"data":{"action":"cancel","status":"accepted"}}`; для завершённой — `status: "rejected"` без установки Redis-ключа.
- При переподключении страница снова получает `snapshot` из БД; live-события, пропущенные до подключения, не воспроизводятся (логи/статистика доступны из snapshot и REST).

---

## 9. Конфигурация

### `.env`

| Переменная | По умолчанию / значение |
|---|---|
| `APP_NAME` | Parser Backend |
| `ENVIRONMENT` | development |
| `API_PREFIX` | `/api/v1` |
| `CORS_ORIGINS` | `["http://localhost:5173"]` |
| `DATABASE_URL` | `postgresql+asyncpg://parser:1@127.0.0.1:5433/parser` |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` |
| `JWT_SECRET` | dev-секрет (заменить в продакшене) |
| `JWT_ALGORITHM` | HS256 |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 1440 |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 30 |
| `REFRESH_COOKIE_NAME` | `pf_refresh_token` (path `/api/v1/auth`) |
| `REFRESH_COOKIE_SECURE` | `false` (для HTTPS/продакшена — `true`) |
| `REFRESH_COOKIE_SAMESITE` | `lax` (`strict` / `none`; для cross-site нужен `none` + `secure=true`) |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | admin / admin (роль `admin`) |
| `SUPERADMIN_USERNAME` / `SUPERADMIN_PASSWORD` | superadmin / 0757 (роль `superadmin`) |
| `SESSION_ENCRYPTION_KEY` | ключ шифрования сессий (dev-значение заменить в продакшене) |
| `SESSION_DEFAULT_TTL_MINUTES` | 1440 |
| `SOURCES_CONFIG_PATH` | config/sources.yaml |
| `KEYWORDS_CONFIG_PATH` | config/keywords.yaml |
| `DATA_DIR` | data |
| `RAW_CACHE_ENABLED` | true |
| `MAX_CONCURRENT_FETCHES` | 5 |
| `PLAYWRIGHT_CONCURRENCY` | 1 |
| `REQUEST_TIMEOUT_SECONDS` | 20 |
| `HTTP_RETRIES` | 2 |
| `DEFAULT_MAX_PAGES` | 500 |
| `DEFAULT_MAX_DEPTH` | 5 |
| `DEFAULT_DELAY_SECONDS` | 1.0 |
| `CHECKO_API_KEY` | пусто; API-ключ Checko из личного кабинета (нужен для поиска компаний и enrich) |
| `CHECKO_BASE_URL` | `https://api.checko.ru/v2` |
| `CHECKO_DAILY_LIMIT` | 100 (счётчик `checko:requests:YYYY-MM-DD` в Redis, TTL 2 суток) |
| `GOOGLE_API_KEY` | пусто; API-ключ Google Custom Search JSON API |
| `GOOGLE_CSE_CX` | пусто; ID Programmable Search Engine (`cx`) |
| `GOOGLE_BASE_URL` | `https://www.googleapis.com/customsearch/v1` |
| `GOOGLE_DAILY_LIMIT` | 100 (счётчик `google:requests:YYYY-MM-DD` в Redis, TTL 2 суток) |
| `BITRIX24_WEBHOOK_URL` | пусто; URL входящего вебхука Битрикс24 (scope `crm`) для отправки рассылок |

`.env` исключён из git; в репозитории есть `.env.example`.

### `config/sources.yaml`

Стартовые источники (загружаются в БД только при первом запуске на пустой таблице; дальше редактируются через API/UI):

1. `metaprom` — `https://metaprom.ru/`, `http`, 25 страниц, глубина 2.
2. `kumz` — `https://www.kumz.ru/products/`, `http`, 35 страниц, глубина 2, приоритет `/products/`, `/customers/`.
3. `rusal` — `https://rusal.ru/clients/catalog/`, `http`, 35 страниц, глубина 2, include и приоритет `/clients/catalog/`.
4. `mc` — `https://mc.ru/metalloprokat/cvetnoj`, `http`, 30 страниц, глубина 2, include `cvetnoj` и алюминиевые разделы `/metalloprokat/.*(alyumin|alyuminy)`.
5. `realit` — `https://realit.ru/produktsiya/`, `http`, 30 страниц, глубина 2, приоритет `/produktsiya/`, `/materialy/`.
6. `alumet` — `https://alumet.ru/katalog/`, `http`, 25 страниц, глубина 2, приоритет `/katalog/`.

Все: `delay_seconds: 0.7`, `obey_robots: true`, исключения на upload/search/bitrix и файловые расширения.

`selectors` (все опциональны): `container`, `name`, `article`, `description`, `email`, `phone` — CSS-селекторы.

`auth` (опционально, для закрытых сайтов) — параметры входа по форме; пример:

```yaml
    auth:
      type: form
      login_url: "https://site.ru/login"
      username_env: SITE_LOGIN
      password_env: SITE_PASSWORD
      username_selector: "input[name=login]"
      password_selector: "input[name=password]"
      submit_selector: "button[type=submit]"
      success_selector: ".account"
      check_url: "https://site.ru/catalog"
      check_selector: ".catalog"
      session_ttl_minutes: 120
```

### `config/keywords.yaml`

Стартовый seed для `search_settings` версии 1 (дальше активный словарь редактируется через API/UI
и хранится в PostgreSQL; YAML — fallback, если снимок/активная версия недоступны).

Взвешенный поиск по алюминиевой тематике (СТД):

- `priority_phrases`: список `{term, weight}` — приоритетные фразы.
  Верхний приоритет: `алюминиевая лента АД31` (14), `алюминиевая лента АД31Т1` (14),
  `алюминиевая лента` (10), `лента алюминиевая` (9), `лента из алюминия` (9),
  `алюминиевая лента в рулонах` (10), `рулон алюминиевой ленты` (10),
  `алюминиевая лента 0,5 мм` (10), `алюминиевая лента 1 мм` (10),
  `алюминиевая лента ГОСТ 13726-2023` (10); далее `алюминиевая катанка/катушка/заготовка`,
  `алюминиевый рулон`, `лист`, `плита`, `фольга`, `профиль`, `труба`, `пруток`, `шина`,
  `полоса`, `штрипс`, `поковки`, `штамповки`, `биллет`, `сляб`, `слиток` (6–8).
- `material_terms`: `алюминий`, `алюминиевый`, `aluminum`, `aluminium`, `al`.
- `product_terms`: `лента`, `рулон`, `лист`, `плита`, `фольга`, `профиль`, `труба`, `пруток`,
  `шина`, `полоса`, `штрипс`, `катанка`, `поковка`, `штамповка`, `биллет`, `сляб`, `слиток`,
  `заготовка`, `панель`, `кассета`.
- `material_product_weight`: `4.0`; `boost_weight`: `1.0`.
- `boost_terms`: марки/сплавы (АД31, АМг2/3/5/6, Д16, В95, 5052, 6063, 6082...),
  покрытия/обработка (PVDF, PUR, PE, RAL, анодирование, плакировка, рифление...),
  ГОСТы/стандарты, отрасли/применение (нефтехимия, теплообменники, вентиляция, фасады...).
- `terms`/`stop_words` — legacy-поля для плоского OR-поиска; в рабочем конфиге пусты.

Файл — стартовый seed; правка словаря выполняется через раздел «Настройки поиска» (БД, версии)
или `PUT /api/v1/search-settings`; изменения применяются к следующим запускам без перезапуска API/воркера.

---

## 10. Запуск и эксплуатация

### Требования

- Windows 10/11, Python 3.12, uv.
- Docker Desktop (WSL2 или Hyper-V backend) — для PostgreSQL/Redis в контейнерах.
- Playwright Chromium — для JS-сайтов.

### Docker-вариант (целевой)

`docker-compose.yml`:

- `postgres:18`, порт хоста `5433 → 5432`, БД `parser`, пользователь `parser`, пароль `1`, том `parser_pgdata`, healthcheck `pg_isready`.
- `redis:8-alpine`, порт `6379`, `--appendonly yes`, том `parser_redis_data`, healthcheck `redis-cli ping`.

Команды:

```powershell
uv sync
Copy-Item .env.example .env
docker compose up -d
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
uv run arq app.tasks.worker.WorkerSettings
uv run playwright install chromium   # один раз, при необходимости
```

### Локальный вариант без Docker

- PostgreSQL 18 на `127.0.0.1:5433` (можно отдельный кластер в пользовательской папке через `initdb`/`pg_ctl`/`createdb`; существующую службу и пароли не трогать).
- Redis на `127.0.0.1:6379` (портативный Windows-совместимый Redis/Valkey/Memurai).
- Остальные команды те же (без `docker compose up -d`).

### Проверка

- `/api/v1/health`, `/api/v1/health/ready`
- Swagger `/docs`
- `alembic upgrade head` применяет миграции `0001_initial` … `0010_add_user_role` (включая `0007_mailings`, `0008_mailing_companies`, `0009_drop_mailing_content_type`, `0010_add_user_role`).

---

## 11. Тестирование и качество

### Unit-тесты

`uv run pytest -q` (маркер `unit`/без маркера; не требуют БД/Redis):

- нормализация URL/телефонов/e-mail/артикулов;
- ссылки и паттерны обхода;
- экстракторы на HTML-фикстурах (`test_extract.py`);
- фильтр и скоринг по словарю (приоритетные фразы, материал+продукция, boost);
- дедупликация товаров;
- `security` (пароли, JWT), шифрование сессий источников, cookies httpx;
- конфиг источников (`auth`), схемы `SourceCreateRequest`/`SourceUpdateRequest`, `source_to_config`;
- классификатор сфер (`test_industry_classifier.py`): лемматизация, выбор самой глубокой сферы, отбрасывание предка при совпадении с потомком, несколько лидеров, выбор по числу совпадений, пустой результат;
- Google Custom Search (`test_google_search.py`): запрос и фильтрация хостов, клиент (параметры запроса, дневной лимит в Redis, отсутствие ключей), парсинг карточки сайта, провайдер (повтор упавшего домена, пропуск уже обработанного);
- клиент Битрикс24 (`test_bitrix24.py`): захардкоженные отправитель `info@tdsm.ru` и получатель `klavrenuk@yandex.ru`, поиск/создание контакта, поля `crm.activity.add`, ошибки при отсутствии webhook/ответе Битрикса, form-urlencoded-кодирование вложенных полей.

### Интеграционные тесты API

`tests/test_api_integration.py`, `tests/test_companies_integration.py`, `tests/test_google_search.py` — FastAPI-приложение через `httpx.ASGITransport` с тестовой PostgreSQL:

- отдельная временная схема PostgreSQL (имя уникально на тест, создаётся из `Base.metadata`, удаляется `DROP SCHEMA ... CASCADE`; схема `public` и рабочие данные не затрагиваются);
- зависимости `get_session`, `get_settings`, `get_redis`, `get_arq_pool` переопределяются; Redis и ARQ-очередь — фейки (без реального worker и Redis);
- авторизация: `POST /auth/login` (200/401), `/auth/me` (возвращает `role`), доступ без токена/с неверным токеном → 401;
- рассылки: создание/список/карточка/обновление/удаление, фильтры и сортировки, снимки товаров и компаний одновременно, захардкоженный получатель `klavrenuk@yandex.ru`, валидация ID товаров/компаний, редактирование и удаление только черновиков, отправка через мок `send_email` (`completed`), ошибка Битрикса → `502`/`failed` (черновик при `PUT` остаётся `draft`);
- источники: `POST /sources` (201, дубликат `key` → 409, невалидный payload → 422), `GET /sources`, `GET /sources/{id}`, `PUT /sources/{id}`, `DELETE /sources/{id}` (204); удаление источника с существующими `pages`/`items` → 409 (защита истории);
- настройки поиска: seed v1 при `GET /search-settings`, `PUT` создаёт новую активную версию, `GET /history` содержит все версии, `POST /{version}/restore` создаёт новую версию, `POST /preview` возвращает совпадение/скоринг, пустые правила → 422; все эндпоинты защищены JWT;
- запуски: `POST /runs` (201, задача помещается в фейковый ARQ pool, в `params` сохраняются `search_config` и версия словаря), `GET /runs`, `GET /runs/{id}`, `POST /runs/{id}/cancel` (в т.ч. отмена завершённой задачи не выставляет Redis-ключ);
- компании: `POST /runs` с `kind=company_search` (очередь `run_company_search_job`, в т.ч. провайдер `google`; валидация `keywords` для Google), `CompanySearchService` с фейковым Checko (upsert и дедупликация по ИНН, `run_companies`, статистика, логи, ошибки → `failed`), клиент Checko (парсинг, параметры запроса, дневной лимит в Redis, отсутствие ключа), `GET /companies`, `POST /companies/{id}/enrich`, `POST /companies/{id}/source`; дедупликация по названию для кириллицы (`find_by_name`);
- каталоги ProductCenter и Производитель.рф (`tests/test_catalog_search.py`): нормализация ключевых слов из задачи, sitemap-поиск по транслитерированным slug, парсинг карточек (ИНН/ОГРН/сайт/контакты/город), объединение и дедупликация с Checko по ИНН/домену в одной задаче; валидация обязательности `okved_codes` для Checko и `keywords` для каталогов; реестр провайдеров `company_providers.py`;
- сферы: тесты API дерева (`GET/POST/PUT/DELETE /industries`), вложенность нескольких уровней, сортировка по названию, запрет дублей имён у родителя, запрет циклов и самородительства, запрет удаления узла с детьми, `keywords` и `items_count` (с учётом подкатегорий), ручная привязка товаров (`PUT /items/{id}/industries`), фильтр товаров/запуска/экспорта по `industry_id` с потомками, каскадное удаление связей, пересчёт существующих товаров при изменении `keywords`/`parent_id` с сохранением ручных привязок;
- экспорт: экранирование formula injection в CSV и XLSX, колонка «Сферы»;
- настройки поиска: параллельные сохранения версий сериализуются и не создают несколько активных версий.

### Интеграционные тесты Pipeline

`tests/test_pipeline_integration.py` — `PipelineService` с тестовой PostgreSQL-схемой, фейковым Redis/EventBus и локальным HTTP-сервером на `127.0.0.1` (HTML-фикстуры):

- источник читается из БД (не из YAML), обход идёт по `start_urls`/`include_patterns`/`exclude_patterns`/`max_pages`/`max_depth`;
- `robots.txt`: запрещённый URL пропускается;
- внешние ссылки и ссылки на скачивание файлов не обходятся;
- извлечение карточки (JSON-LD/HTML), контакты, характеристики, запись `pages`, `items`, `run_logs`, статистики запуска;
- поиск использует снимок `crawl_runs.params["search_config"]` (индивидуальный словарь), а не активный глобальный;
- дедупликация: две страницы с одинаковым товаром дают один `item`;
- выключенные источники в обход не попадают; запуск завершается `completed`.

### Запуск проверок

- `uv run pytest -q` — требует PostgreSQL из `.env` для интеграционных тестов (всего 80 тестов); unit-тесты можно запустить отдельно `uv run pytest -q -m "not integration"`;
- `uv run ruff check .`;
- `uv run mypy app` (strict-ish настройки, `ignore_missing_imports=true`).

E2E-тесты в браузере и CI пока вне текущего этапа.

Ручная интеграционная проверка на временном PostgreSQL 18 + Redis (23.12.2026):

- миграции Alembic применились;
- API login/sources/items/export/health — работают;
- запуск `chemport` отдельно: 25 страниц → 7 товаров, 0 ошибок;
- общий запуск 4 источников: 88 страниц → 8 товаров, 4 ошибки, ~68 сек;
- WebSocket: получены `snapshot`, `progress`, `stage`, `log`, `status`, `result`;
- отмена запуска: статус `cancelled`, 0 страниц;
- экспорт CSV (67 КБ) и XLSX (29 КБ) — 200 OK;
- СИБУР: после исправления канонизации (сохранение завершающего `/`) — 30 страниц, 0 ошибок, 0 товаров по ключевому слову.

---

## 12. Принятые решения и история

- **Два репозитория:** `parser-backend` и `parser-frontend`. Frontend — Vue 3 + Vite + TypeScript, Ant Design Vue 4, Pinia, TanStack Query, axios, нативный WebSocket; интегрирован с реальным backend и авторизацией JWT.
- **Поиск переориентирован на алюминиевую продукцию СТД:** взвешенные `priority_phrases` (в т.ч. «алюминиевая лента АД31»), связка `material_terms` + `product_terms`, boost-термины (марки/покрытия/ГОСТ/отрасли); старые `terms`/`stop_words` сохранены как legacy.
- **Экспорт товаров по фильтрам:** `GET /items/export` (run_id, source_id, q, industry_id, csv/xlsx) для страницы «Товары» и сфер; в выгрузке есть колонка «Сферы», строки с ведущими `=`, `+`, `-`, `@`, `\t`, `\r` экранируются апострофом.
- **Сферы (отрасли):** дерево `industries` (`name`, `description`, `keywords`, `parent_id`; без `sort_order`), связь many-to-many `item_industries` с флагом `is_manual`, ручное назначение (`PUT /items/{id}/industries`, `items.industries_manual`) и автоклассификация по `keywords` (pymorphy3); пересчёт существующих товаров батчами по 500 с diff-обновлением связей и advisory-lock, запускается при создании/изменении/удалении сфер с ключевыми словами. Привязка компаний к сферам пока не реализована.
- **Четвёртый провайдер компаний — Google Custom Search JSON API:** провайдер `google`, запросы `<слово> производитель`, лимит 100 запросов/сутки (Redis `google:requests:YYYY-MM-DD`), парсинг сайтов из выдачи; провайдеры вынесены в реестр `company_providers.py`, общие парсеры карточек — `site_parsing.py`.
- **Надёжность/безопасность:** advisory-lock для версий `search_settings` и пересчёта сфер, отмена завершённых задач отклоняется без установки Redis-ключа, экспорт защищён от formula injection, дедупликация компаний по названию учитывает ICU-коллацию для кириллицы.
- **Скоринг — взвешенные баллы, не процент:** `score` остаётся в API и экспорте, но в UI скрыт (удалён из таблиц товаров, карточки товара, выбора товаров для рассылки и предпросмотра настроек поиска).
- **Настройки поиска (глобальные + per-run):** добавлена таблица `search_settings` (версии, активная версия, автор, комментарий), API `GET/PUT /search-settings`, `/history`, `/{version}/restore`, `/preview`; `POST /runs` принимает `search_config` (снимок для конкретного запуска), глобальный снимок также сохраняется в `crawl_runs.params["search_config"]`; воркер использует снимок.
- **JWT и роли:** все административные эндпоинты защищены JWT (`get_current_user`); добавлены роли `admin`/`superadmin` (миграция `0010_add_user_role`), аккаунты `admin/admin` и `superadmin/0757`. На backend разграничения прав по ролям нет; роли используются в UI (логи в карточке задачи и страница мониторинга — только `superadmin`).
- **Refresh-token авторизация:** при входе с `remember=true` выдаётся refresh-JWT (30 суток) в HttpOnly-cookie `pf_refresh_token`; `POST /auth/refresh` обновляет access-token и cookie, `POST /auth/logout` удаляет cookie. Пароль в `localStorage` не хранится (старый ключ `pf_remembered_login` очищается на frontend).
- **Рассылки:** добавлены таблицы `mailings`, `mailing_recipients`, `mailing_items`, `mailing_companies`, `mailing_logs` (миграции `0007`–`0009`); в одной рассылке допустимы и товары, и компании одновременно (`content_type` удалён); получатель захардкожен (`klavrenuk@yandex.ru`), отправка выполняется через Битрикс24 (`crm.activity.add`, `MESSAGE_FROM` — `info@tdsm.ru`), ошибки Битрикса → `failed`/`502`; редактировать/удалять можно только черновики.
- **Мониторинг:** `GET /monitoring/overview` и UI-страница `/monitoring` только для `superadmin` (без автообновления); worker публикует health-check `arq:queue:health-check` раз в 30 секунд.
- **История версий:** да, лёгкая (снимки конфига с версией/автором/комментарием и восстановлением), без сложного diff.
- **Ветка:** `feature/parser-mvp`; push — только по явной команде пользователя.
- **PostgreSQL сразу**, не SQLite: PostgreSQL 18 в Docker, но из-за задержки с WSL2 тестировали на временном локальном кластере PostgreSQL 18 на порту 5433.
- **Redis + ARQ сразу:** обосновано необходимостью сохранять запуски при перезапуске API и масштабировать воркеры; Redis не хранит постоянные данные.
- **Docker пока только для БД/Redis**, backend и worker локально; один-кнопочный запуск всего через Docker — позже.
- **Сессии источников** реализованы на уровне инфраструктуры: `source_sessions` + шифрование Fernet (`cryptography`), форменный вход через Playwright, проверка через `check_url`, переиспользование контекста браузера на источник и сохранение cookies/storage_state. Конкретные закрытые сайты-источники ещё не подключены.
- **pandas исключён из зависимостей:** в venv на сетевом диске Windows numpy не загрузил DLL (`_multiarray_umath`); экспорт переписан на стандартный `csv` + `openpyxl`, что надёжнее и легче.
- **Канонизация URL сохраняет завершающий `/`:** иначе `sibur.ru/ru/` превращался в `sibur.ru/ru` и давал 404.
- **localhost → 127.0.0.1:** на Windows подключения к `localhost` зависали/таймаутили на IPv6; в `DATABASE_URL` и `REDIS_URL` используется `127.0.0.1`.
- **`auto`-режим** определяет JS-рендеринг по эвристикам и запоминает browser-host на время запуска.
- **Парсер — доменный слой без зависимостей от FastAPI/БД**; всё взаимодействие через интерфейсы/repositories.
- **RAG, полная интеграция с Битрикс24 (произвольные получатели, маркетинговые кампании, статусы доставки), планировщик** сознательно отложены; базовая отправка рассылки через Битрикс24 уже реализована (`crm.activity.add`, захардкоженные получатель/отправитель); архитектура оставляет точки расширения (`services`, задачи ARQ, новые таблицы/модули).
- **Из реальных источников ChemPort.Ru дал релевантные товары/новости**; остальные требуют настройки селекторов/стартовых страниц или большего лимита страниц. Текущий HTML-фолбэк может выдавать новостные/информационные страницы как «товар» — для точности нужны адаптеры/селекторы.
- **Баг generic-экстрактора:** при наличии `meta description` описание игнорировало видимый текст, из-за чего ключевые слова в теле страницы не находились. Исправлено: meta/og description + видимый текст до 5000 символов; добавлен тест.
- Текущая проверка качества поиска: для алюминиевых источников нужны селекторы карточек товаров; для компаний по ОКВЭД 23.20 уже работают каталоги ProductCenter/Производитель.рф (15 компаний в задаче #16) и Checko после добавления `CHECKO_API_KEY`. В карточке задачи во frontend вкладка «Логи» доступна только `superadmin`; обычный `admin` видит только результаты («Компании»/«Товары задачи»).

### Текущее состояние на 28.12.2026

- Backend и SPA-админка `parser-frontend` (Vue 3 + Vite) реализованы и интегрированы; frontend использует реальную JWT/refresh-авторизацию, REST API, WebSocket и экспорт.
- Локально запущены PostgreSQL 18 (:5433), Redis (:6379), uvicorn API (:8000) и ARQ worker; health/ready — ok.
- Применены миграции `0001`–`0010` (`0005_industries`, `0006_industry_manual_flags`, `0007_mailings`, `0008_mailing_companies`, `0009_drop_mailing_content_type`, `0010_add_user_role`); источники управляются через UI (CRUD), добавлены алюминиевые источники (Метапром, КУМЗ, РУСАЛ, Металлсервис, РЕАЛИТ, Алюмет).
- Реализованы сферы (отрасли): дерево, `keywords`, автоклассификация товаров при парсинге и пересчёт существующих товаров, ручная привязка в карточке товара, фильтр товаров/экспорта по сфере с подкатегориями, колонка «Сферы» в экспорте. В локальной БД сфера «алюминий» после пересчёта содержит 50 товаров.
- Поиск компаний (`kind=company_search`) поддерживает четырёх провайдеров: Checko API (по ОКВЭД и регионам, лимит 100 запросов/сутки), ProductCenter и Производитель.рф (sitemap + карточки по ключевым словам), Google Custom Search JSON API (по ключевым словам, лимит 100 запросов/сутки; для работы нужны `GOOGLE_API_KEY` и `GOOGLE_CSE_CX`). Ошибка одного провайдера логируется и не останавливает остальных.
- Контакты и сайт компании догружаются из Checko по кнопке (`/company`, 1 запрос), из сайта компании создаётся источник парсера.
- Реализованы рассылки: черновики и реальная отправка через Битрикс24 (`crm.activity.add`, webhook со scope `crm` в `BITRIX24_WEBHOOK_URL`), захардкоженные получатель `klavrenuk@yandex.ru` и отправитель `info@tdsm.ru` (фактически письма уходят с ящика портала — на рабочем портале `marketolog@tdsm.ru`), товары и компании в одной рассылке, фильтры/сортировки, отдельная страница карточки; удаление и редактирование только черновиков; ошибка отправки → `failed`/`502`.
- Добавлены роли `admin` и `superadmin` (`superadmin/0757` создаётся при старте), refresh-JWT в HttpOnly-cookie по галочке «Сохранить вход», `/auth/refresh` и `/auth/logout`.
- В карточке задачи суперадмин видит вкладку «Логи» (история + live WebSocket); обычный `admin` логов на UI не видит. Добавлена страница «Мониторинг» (`/monitoring`, внизу меню, только `superadmin`, без автообновления) и endpoint `/monitoring/overview`.
- Автотесты backend: **80 тестов** (unit + интеграционные: API на тестовой схеме PostgreSQL, Pipeline на локальном HTTP-стенде, компании/Checko/каталоги/Google, сферы, рассылки/Битрикс24, экспорт, конкурентные операции); запуск проверок — по явной просьбе.

---

## 13. Roadmap

1. **Инфраструктура:** перезагрузить Windows, запустить Docker Desktop, поднять `docker compose up -d`, применить миграции, прогнать end-to-end на контейнерных PostgreSQL/Redis; скрипт/кнопка запуска.
2. **Frontend (`parser-frontend`):** реализован на Vue 3 + Vite + TypeScript (Ant Design Vue 4, Pinia, TanStack Query, axios, WebSocket); работает с реальным backend.
3. **Качество парсинга:** адаптеры/селекторы под конкретные сайты, расширение/актуализация списка источников под алюминиевую тематику, улучшение дедупликации и классификации «товар vs новость», тесты на реальных HTML-страницах.
3a. **Сферы:** привязка компаний к сферам и фильтр `/companies?industry_id=`, вынос пересчёта сфер в фоновую задачу, при необходимости — поиск через Яндекс.
4. **Планировщик:** запуск по расписанию (ARQ cron/APScheduler) без изменения API/парсера.
5. **RAG:** embeddings, векторный индекс, генерация карточек товаров через LLM, валидация и ссылки на источник.
6. **Битрикс24:** базовый webhook (scope `crm`) и отправка письма на захардкоженный адрес реализованы (`crm.activity.add`); далее — произвольные получатели/ввод e-mail, лиды/контакты/компании, поля товара, сегменты, маркетинговые кампании.
7. **Рассылка:** базовая отправка e-mail через Битрикс24 реализована (получатель `klavrenuk@yandex.ru`, отправитель `info@tdsm.ru`); далее — несколько получателей, статусы доставки, вложения/презентация, подключение ящика-отправителя `info@tdsm.ru`.
8. **Продакшен:** всё в Docker Compose, HTTPS/reverse proxy, смена секретов, бэкапы, внешний мониторинг/алерты, масштабирование worker'ов.

---

## 14. Известные ограничения и риски

- HTML-фолбэк извлекает одну сущность на страницу и может сохранять информационные/новостные страницы, если они содержат ключевое слово; для карточек товаров нужны селекторы адаптеров.
- Несколько источников на одном крупном домене (например, поддомены СИБУР) могут пересекаться по ссылкам; стоит задавать разные `include_patterns`/`start_urls`.
- Антибот-защита, капчи, JS-сайты: Playwright помогает, но не гарантирует обход; возможны внешние ограничения.
- `robots.txt` по умолчанию соблюдается; задержка 0.7 сек на источник настраивается, но на больших сайтах обход может занимать минуты/часы.
- В кэше `data/raw` нет автоматической очистки — нужно следить за размером на диске.
- Авторизация: есть две роли (`admin` / `superadmin`), но нет управления пользователями и разграничения прав на backend API (логи, рассылки, мониторинг доступны любому аутентифицированному пользователю; скрытие логов и мониторинга для `admin` реализовано только в UI). Для продакшена нужна полноценная модель пользователей и проверка ролей на API.
- Refresh-токены stateless: нет серверного списка отозванных токенов/ротации с инвалидацией; отзыв — удаление cookie при logout/истечении или смена `JWT_SECRET`.
- Рассылки: получатель захардкожен (`klavrenuk@yandex.ru`), отправитель в `MESSAGE_FROM` — `info@tdsm.ru`; фактический ящик отправки определяет портал Битрикс24 (на рабочем портале письма уходят с `marketolog@tdsm.ru`). Статус доставки не отслеживается (`crm.activity.add` подтверждает создание дела и отправку, `IS_MESSAGE_SENT`); маркетинговые рассылки/сегменты Битрикс24 не используются. Секрет вебхука хранится в `.env`.
- Секреты по умолчанию (`admin/admin`, `superadmin/0757`, dev JWT, пароль БД `1`) не предназначены для продакшена; cookie refresh в локальном HTTP работает с `Secure=false`, в продакшене нужно `REFRESH_COOKIE_SECURE=true` (и `SameSite=None` при cross-site).
- E2E-тесты в реальном браузере и CI пока не автоматизированы; интеграционные тесты API/Pipeline требуют доступного PostgreSQL (используется отдельная временная схема) и не запускают реальный ARQ/Redis.
- События WebSocket не буферизуются для переподключившихся клиентов: доступны snapshot и REST-логи; live-события, пропущенные до подключения, не воспроизводятся.
- Привязка компаний к сферам и фильтр компаний по сфере не реализованы (сферы связаны только с товарами через `item_industries`).
- Пересчёт сфер по существующим товарам выполняется синхронно в HTTP-запросе батчами по 500 с advisory-lock; на очень больших объёмах товаров его стоит вынести в фоновую ARQ-задачу.
- Google-провайдер требует `GOOGLE_API_KEY` и `GOOGLE_CSE_CX` и расходует общий лимит 100 запросов/сутки; поиск через Яндекс не реализован.
- Проверка `find_by_name`/поиск по сферам опираются на ICU-коллацию `und-x-icu` (доступна в PostgreSQL); на другой СУБД потребуется адаптация.
