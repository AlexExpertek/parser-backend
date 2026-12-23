# Спецификация проекта Parser Backend

**Дата:** 23.12.2026  
**Репозиторий:** `parser-backend` (ветка `dev`)  
**Статус:** реализован backend MVP (парсер + API/WebSocket + PostgreSQL + Redis/ARQ). Frontend, RAG, Битрикс24 и рассылка — следующие этапы.

Документ является источником истины по требованиям, архитектуре и принятым решениям. `README.md` — краткая инструкция для быстрого старта.

---

## 1. Контекст и цель

Проект — веб-парсер по сайтам нефтехимической отрасли России с последующей обработкой данных и рассылкой.

Долгосрочная схема:

1. Парсер обходит сайты нефтехимии/поставщиков и ищет информацию по ключевым словам.
2. Извлекает данные: наименование, артикул, e-mail, телефон, описание/характеристики, ссылку на страницу.
3. Фильтрует по ключевым словам и сохраняет в БД.
4. RAG/LLM формирует описание и карточку товара по собранным данным.
5. Формируется рассылка по отделам/пользователям (e-mail, телефон, презентация).
6. Рассылка/лиды планируются через Битрикс24 (CRM + REST API/webhook).

**Текущий этап (MVP):** только backend парсера — обход, извлечение, фильтрация, PostgreSQL, очередь Redis, WebSocket, экспорт. RAG, Битрикс24, рассылка, планировщик и frontend в текущую реализацию не входят.

### Ключевые продуктовые решения

- Ключевое слово: **«нефтехимия»** и словоформы: `нефтехим`, `нефтехимический`, `нефтехимическая`, `нефтехимическое`, `нефтехимические` (плюс лемматизация pymorphy3). «Невтехим» отдельным брендом не ищем.
- Регион: **Россия**, русский язык.
- Источники: стартовый список из 4 российских сайтов подобран исполнителем: СИБУР, Neftegaz.RU, ChemPort.Ru, Метапром. Список расширяемый через YAML.
- Поля товара: наименование, артикул, e-mail, телефон, описание, характеристики, URL страницы, источник, ключевые слова, скоринг.
- Несколько e-mail/телефонов на странице: сохраняются все уникальные (в `emails`/`phones`), первые значения — также в `email`/`phone`.
- Авторизация MVP: один администратор `admin / admin` (значения из `.env`, создаётся при старте).
- Запуск: ручной по API/кнопке; расписание — следующий этап.

---

## 2. Границы текущего MVP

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
- Unit-тесты, `ruff`, `mypy`.

### Не входит

- RAG/embeddings/LLM-генерация карточек товаров.
- Интеграция с Битрикс24 (webhook, лиды, контакты, компании, сегменты).
- E-mail-рассылка и генерация презентаций.
- Планировщик запусков по расписанию.
- Frontend-репозиторий `parser-frontend` (React + Vite) — ещё не создан.
- Роли пользователей и полноценная модель прав.
- Продакшен-инфраструктура (Docker для всех сервисов, HTTPS, мониторинг, бэкапы).

---

## 3. Сценарии использования

1. **Администратор входит** в систему (`POST /api/v1/auth/login`) и получает JWT.
2. **Запускает парсер** (`POST /api/v1/runs`, опционально с `source_keys`) — запуск получает статус `queued`, задача попадает в Redis/ARQ.
3. **Наблюдает выполнение** через WebSocket `/ws/runs/{run_id}`: `snapshot`, затем `status`, `stage`, `progress`, `log`, `result`.
4. **Смотрит результаты:** `GET /api/v1/items` или `/api/v1/runs/{id}/items` с фильтрами `run_id`, `source_id`, `q`, пагинацией.
5. **Отменяет запуск** через `POST /api/v1/runs/{id}/cancel` или WebSocket-команду `{"action":"cancel"}`.
6. **Выгружает результаты** в CSV/XLSX: `GET /api/v1/runs/{id}/export?format=csv|xlsx`.
7. В будущем frontend открывает эти же API/WebSocket и показывает таблицу/логи/кнопку.

---

## 4. Функциональные требования

### 4.1. Запуск и жизненный цикл

- Создание запуска: запись в `crawl_runs` (`queued`), параметры в `params` (`source_keys`, если передан), постановка ARQ-задачи `run_parser_job(run_id)` с `_job_id=f"run-{id}"`.
- Состояния: `queued → running → completed / failed / cancelled`.
- Если очередь недоступна, API возвращает `503`, запуск помечается `failed`.
- Перед стартом и между батчами проверяется отмена: флаг `cancel_requested` в БД и Redis-ключ `run:{id}:cancel` (TTL 86400). Если отмена запрошена до старта — запуск сразу `cancelled`.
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
3. HTML-фолбэк: один элемент на страницу — имя из `h1` / `og:title` / `<title>`, описание из `meta description` / `og:description` / видимого текста (до 5000 символов), артикул из `itemprop="sku"` или regex `Артикул|Код товара|SKU|Каталожный номер`, характеристики из таблиц и `<dl>`.

Контакты извлекаются со страницы целиком: `mailto:` + regex e-mail из текста, `tel:` + regex телефонов. Для селекторов контакты контейнера дополняют страничные.

Характеристики: пары из `table tr` (2+ ячейки), строки с `:` в одной ячейке, `dl dt/dd`. Ограничения: ключ ≤120, значение ≤500, до 40 пар; служебные заголовки вроде «Характеристика/Значение/Параметр/Наименование» отбрасываются. В HTML-фолбэке возможны шумовые пары из форм и таблиц (известное ограничение).

### 4.4. Нормализация

- Текст: схлопывание пробелов, trim.
- E-mail: lower-case, уникальные, regex, исключаются `example.com` и изображения.
- Телефоны: нормализация к `+7XXXXXXXXXX` для 10 цифр / 11 цифр на 7/8; прочие 10–15 цифр → `+<digits>`; уникальные.
- Артикул: trim, удаление пунктуации по краям, upper-case.
- URL: см. 4.2.

### 4.5. Фильтрация по ключевым словам

- `KeywordMatcher` из `config/keywords.yaml` (`terms`, `stop_words`).
- Лемматизация через pymorphy3 с кэшем; сравнение по нормальным формам токенов и подстроке терминов длиной ≥5.
- Стоп-слова исключаются из набора лемм текста.
- Скоринг: совпадение термина в наименовании +2.0, в описании +1.0, в характеристиках +1.0 (за каждое совпадение в поле).
- Товар сохраняется, только если найден хотя бы один термин.
- `keywords` в ответе/БД — список сработавших настроенных терминов.

### 4.6. Дедупликация

- URL: очередь обхода хранит уникальные канонические URL.
- Товары в рамках одного источника/запуска: `DedupeTracker` — по нормализованному артикулу (casefold) и названию (casefold, длина ≥4).
- Между разными запусками дубликаты не удаляются (история запусков сохраняется).

### 4.7. Логи, статистика, события

- Счётчики запуска в `crawl_runs`: `pages_processed` (включая страницы с HTTP-ошибками), `items_found`, `errors_count`; обновляются после каждого батча.
- Логи пишутся в `run_logs` и публикуются событием `log`.
- События `progress` публикуются после каждого батча с ненулевыми изменениями; `stage` — старт/финиш источника; `status` — смена статуса; `result` — финальная сводка.
- Логи ошибок/предупреждений по страницам сохраняются в `run_logs` (может быть много записей при массовых ошибках).

### 4.8. Экспорт

- CSV: UTF-8 с BOM (`utf-8-sig`), стандартный `csv`, заголовки на русском.
- XLSX: `openpyxl`, лист `items`.
- Колонки: ID, Наименование, Артикул, E-mail, Телефон, E-mail (все), Телефоны (все), Описание, Характеристики (JSON), URL страницы, Источник (`name (key)`), Ключевые слова, Скоринг, Дата.
- Экспорт генерируется на лету и не сохраняется на диск.

### 4.9. Авторизация и безопасность

- Один админ создаётся при старте из `ADMIN_USERNAME`/`ADMIN_PASSWORD`, пароль хранится как `scrypt`-хэш (`hashlib.scrypt`, соль 16 байт).
- JWT: HS256, `sub=username`, срок `ACCESS_TOKEN_EXPIRE_MINUTES=1440` (24 ч), секрет `JWT_SECRET`.
- REST: `Authorization: Bearer <token>`.
- WebSocket: JWT в query `?token=` или заголовок `Authorization: Bearer`; невалидный токен → close code 4401, отсутствие запуска → 4404.
- Публичные эндпоинты: `/api/v1/health`, `/api/v1/health/ready`, `/api/v1/auth/login`.
- CORS: `CORS_ORIGINS` (по умолчанию `http://localhost:5173`).
- Значения по умолчанию `admin/admin` и dev-JWT допустимы только для локального MVP; перед продакшеном обязательна замена.

### 4.10. Сессии источников

- Сессии включаются только при наличии блока `auth` у источника в `sources.yaml`; для публичных сайтов поведение не меняется.
- `auth` (тип `form`): `login_url`, `username_env`, `password_env`, `username_selector`, `password_selector`, `submit_selector`, `success_selector`, `success_url_contains`, `check_url`, `check_selector`, `session_ttl_minutes`. Логин/пароль берутся из переменных окружения (имена — в конфиге), не хранятся в YAML/БД/логах.
- Сессия хранится в `source_sessions` (одна на источник) в поле `payload_encrypted` (Fernet, ключ `SESSION_ENCRYPTION_KEY`) и содержит `storage_state` Playwright и cookies для httpx; срок действия — `expires_at` (`session_ttl_minutes` или `SESSION_DEFAULT_TTL_MINUTES`).
- В начале источника: загрузить сессию из БД; если истекла/не расшифровалась — считать отсутствующей; при `check_url` проверить валидность через Playwright (`check_selector` должен быть виден); при невалидной — удалить и выполнить вход; при отсутствии сессии — выполнить вход по форме (`success_selector` и/или `success_url_contains` как критерии успеха), сохранить `storage_state` и cookies.
- Cookies загружаются в httpx-клиент перед обходом; Playwright-контекст на источник создаётся с `storage_state` и переиспользуется для всех страниц источника; в конце источника обновлённые `storage_state` и cookies сохраняются в БД.
- Если для источника с `auth` не заданы переменные окружения с логином/паролем — источник завершается ошибкой (`SourceAuthError`), запись в лог и `errors_count`.
- При ошибке сохранения сессии обход не прерывается (warning в лог). Контекст браузера и cookies httpx очищаются после каждого источника.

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
- **`app/services`** — бизнес-логика и оркестрация.
- **`app/parser`** — независимый доменный слой парсинга.
- **`app/repositories`** — доступ к данным.
- **`app/db`** — engine/session (async SQLAlchemy + asyncpg), ORM-модели, enums.
- **`app/tasks`** — ARQ worker и задача `run_parser_job`.
- **`app/core`** — настройки, JWT/пароли, логирование, очередь Redis, исключения.

### Поток задачи

1. API создаёт `crawl_runs` и кладёт `run_parser_job` в Redis (ARQ).
2. Worker (`arq app.tasks.worker.WorkerSettings`) поднимает задачу, создаёт `PipelineService` с отдельным Redis-клиентом.
3. Pipeline загружает запуск, переводит в `running`, синхронизирует источники из YAML с таблицей `sources`, загружает ключевые слова.
4. Для каждого источника: BFS-очередь URL → батч fetch/extract → запись страниц/товаров/статистики → discovery новых ссылок → события в Redis.
5. Завершение: `completed`/`cancelled`/`failed`, событие `result`.
6. FastAPI через Pub/Sub получает события и отправляет их WebSocket-клиентам; `snapshot` собирается из PostgreSQL.

### Инфраструктурные решения

- PostgreSQL используется с самого начала (не SQLite).
- Redis + ARQ используются уже в MVP для очереди и событий; Redis не является хранилищем данных.
- Сейчас в Docker работают только PostgreSQL и Redis; API и worker запускаются локально на Windows. Позже всё переносится в общий Docker Compose без изменения кода.
- `worker`: `max_jobs=2`, `job_timeout=4 часа`, `keep_result=3600`.
- `arq` RedisSettings строятся из `REDIS_URL`; адреса localhost заменены на `127.0.0.1` из-за таймаутов подключения к IPv6 localhost на Windows.

---

## 6. Модель данных PostgreSQL

### `users`
`id`, `username` (unique), `password_hash`, `is_active`, `created_at`.

### `sources`
`id`, `key` (unique), `name`, `base_url`, `start_urls` JSONB, `mode`, `max_pages`, `max_depth`, `delay_seconds`, `obey_robots`, `include_patterns` JSONB, `exclude_patterns` JSONB, `product_link_patterns` JSONB, `selectors` JSONB, `enabled`, `created_at`, `updated_at`.

Синхронизируется из YAML при старте API и в начале каждого запуска (upsert по `key`).

### `crawl_runs`
`id`, `status`, `trigger` (`manual`), `cancel_requested`, `pages_processed`, `items_found`, `errors_count`, `error_message`, `params` JSONB, `created_at`, `started_at`, `finished_at`.

### `pages`
`id`, `run_id` FK CASCADE, `source_id` FK CASCADE, `url`, `final_url`, `status_code`, `fetch_mode`, `depth`, `content_hash`, `raw_path`, `is_relevant`, `created_at`.

### `items`
`id`, `run_id` FK CASCADE, `source_id` FK CASCADE, `page_id` FK SET NULL, `url`, `name`, `article`, `email`, `phone`, `emails` JSONB, `phones` JSONB, `description`, `characteristics` JSONB, `keywords` JSONB, `score`, `created_at`.

### `run_logs`
`id`, `run_id` FK CASCADE, `level`, `message`, `created_at`.

### `source_sessions`
`id`, `source_id` FK CASCADE unique, `payload_encrypted` (зашифрованный JSON: `storage_state`, `http_cookies`), `status`, `expires_at`, `created_at`, `updated_at`.

Сырой HTML хранится в файлах `data/raw/`, не в БД. Экспорт — файлы на лету.

---

## 7. REST API

Префикс: `/api/v1`. Аутентификация: `Authorization: Bearer <JWT>` (кроме health и login).

| Метод | Путь | Описание |
|---|---|---|
| GET | `/health` | `{status, app, version}` |
| GET | `/health/ready` | Проверка `SELECT 1` в PostgreSQL и `PING` Redis; 200 или 503 |
| POST | `/auth/login` | `{username, password}` → `{access_token, token_type}`; 401 при ошибке |
| GET | `/auth/me` | `{id, username}` |
| POST | `/runs` | Создать запуск; тело `{"source_keys": [...]}` или пустое; 201 `RunResponse`; 503 если очередь недоступна |
| GET | `/runs?limit&offset` | `{items: RunResponse[], total, limit, offset}` |
| GET | `/runs/{id}` | `RunResponse` или 404 |
| POST | `/runs/{id}/cancel` | Выставляет `cancel_requested`, Redis-ключ отмены; возвращает запуск |
| GET | `/runs/{id}/logs?limit` | Логи запуска (последние N, в хронологическом порядке) |
| GET | `/items?run_id&source_id&q&limit&offset` | Товары; `q` ищет по name/description/article/email/url (ILIKE) |
| GET | `/runs/{id}/items?source_id&q&limit&offset` | Товары запуска; 404 если запуска нет |
| GET | `/sources` | Список источников |
| GET | `/runs/{id}/export?format=csv\|xlsx` | Файл с `Content-Disposition: attachment`; 404 если запуска нет |

Ограничения пагинации: `limit` для `/runs` 1–100, для items 1–500, offset ≥ 0, логи 1–1000.

`RunResponse`: `id, status, trigger, cancel_requested, pages_processed, items_found, errors_count, error_message, params, created_at, started_at, finished_at`.

`ItemResponse`: `id, run_id, source_id, page_id, url, name, article, email, phone, emails, phones, description, characteristics, keywords, score, created_at`.

`SourceResponse`: поля `sources` + `created_at/updated_at`.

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
- Клиент → сервер: `{"action":"cancel"}`; сервер выставляет отмену в БД + Redis и отвечает `{"type":"command","run_id":...,"data":{"action":"cancel","status":"accepted"}}`.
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
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | admin / admin |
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

`.env` исключён из git; в репозитории есть `.env.example`.

### `config/sources.yaml`

Текущие источники MVP:

1. `sibur` — `https://www.sibur.ru/ru/`, `auto`, 30 страниц, глубина 2, задержка 0.7 сек, приоритет `/products/`, `/clients/`, `/industry-solutions/`, `/about/`.
2. `neftegaz` — `https://neftegaz.ru/`, `http`, 40 страниц, глубина 2, include `/news|articles|tags/`.
3. `chemport` — `https://chemport.ru/`, `http`, 25 страниц, глубина 2.
4. `metaprom` — `https://metaprom.ru/`, `http`, 25 страниц, глубина 2.

Все: `obey_robots: true`, исключения на upload/search/bitrix и файловые расширения. Параметры можно менять в YAML без изменения кода; синхронизация в БД происходит при старте API / старте задачи.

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

`terms`: `нефтехимия`, `нефтехим`, `нефтехимический`, `нефтехимическая`, `нефтехимическое`, `нефтехимические`.  
`stop_words`: `нефтехимик`.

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
- `alembic upgrade head` создаёт таблицы начальной миграцией `0001_initial`.

---

## 11. Тестирование и качество

- `uv run pytest -q` — 27 unit-тестов (нормализация, фильтр, экстракторы на HTML-фикстурах, дедуп, ссылки, security, кэш/детекция SPA, шифрование сессий, конфиг auth, cookies httpx).
- `uv run ruff check .`
- `uv run mypy app` (strict-ish настройки, `ignore_missing_imports=true`).
- Тесты не требуют БД/Redis.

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

- **Два репозитория:** `parser-backend` и `parser-frontend`. Второй пока не создан; frontend — React + Vite + TypeScript (в будущем).
- **Ветка:** `dev`; коммиты только локально, push — только по отдельной команде.
- **PostgreSQL сразу**, не SQLite: PostgreSQL 18 в Docker, но из-за задержки с WSL2 тестировали на временном локальном кластере PostgreSQL 18 на порту 5433.
- **Redis + ARQ сразу:** обосновано необходимостью сохранять запуски при перезапуске API и масштабировать воркеры; Redis не хранит постоянные данные.
- **Docker пока только для БД/Redis**, backend и worker локально; один-кнопочный запуск всего через Docker — позже.
- **Сессии источников** реализованы на уровне инфраструктуры: `source_sessions` + шифрование Fernet (`cryptography`), форменный вход через Playwright, проверка через `check_url`, переиспользование контекста браузера на источник и сохранение cookies/storage_state. Конкретные закрытые сайты-источники ещё не подключены.
- **pandas исключён из зависимостей:** в venv на сетевом диске Windows numpy не загрузил DLL (`_multiarray_umath`); экспорт переписан на стандартный `csv` + `openpyxl`, что надёжнее и легче.
- **Канонизация URL сохраняет завершающий `/`:** иначе `sibur.ru/ru/` превращался в `sibur.ru/ru` и давал 404.
- **localhost → 127.0.0.1:** на Windows подключения к `localhost` зависали/таймаутили на IPv6; в `DATABASE_URL` и `REDIS_URL` используется `127.0.0.1`.
- **`auto`-режим** определяет JS-рендеринг по эвристикам и запоминает browser-host на время запуска.
- **Парсер — доменный слой без зависимостей от FastAPI/БД**; всё взаимодействие через интерфейсы/repositories.
- **RAG, Битрикс24, рассылка, планировщик** сознательно отложены; архитектура под них оставляет точки расширения (`services`, задачи ARQ, новые таблицы/модули).
- **Из реальных источников ChemPort.Ru дал релевантные товары/новости**; остальные требуют настройки селекторов/стартовых страниц или большего лимита страниц. Текущий HTML-фолбэк может выдавать новостные/информационные страницы как «товар» — для точности нужны адаптеры/селекторы.

### Текущее состояние на 23.12.2026

- Коммиты в `dev`: `e3a12fb` (backend MVP), `bf2cf22` (подробный README), `5d1d3ea` (SPEC.md и сокращённый README). Ветка `feature/parser-mvp` создана от `dev` для текущих изменений (сессии источников).
- Docker Desktop установлен; компоненты WSL (`Microsoft-Windows-Subsystem-Linux`, `VirtualMachinePlatform`) включены, WSL 3.0.5 установлен, но **требуется перезагрузка Windows**. До перезагрузки Docker-движок недоступен.
- Временные процессы API/worker/PostgreSQL/Redis после проверки остановлены.
- Frontend-репозиторий ещё не создан.

После добавления сессий проверено на временном PostgreSQL 18 + Redis: миграция `0002_source_sessions` применилась, `SessionService` сохраняет/читает/удаляет зашифрованную сессию, запуск `chemport` после изменений завершился успешно (25 страниц, 7 товаров, 0 ошибок), `ruff`/`mypy`/`pytest` проходят (27 тестов).

---

## 13. Roadmap

1. **Инфраструктура:** перезагрузить Windows, запустить Docker Desktop, поднять `docker compose up -d`, применить миграции, прогнать end-to-end на контейнерных PostgreSQL/Redis; скрипт/кнопка запуска.
2. **Frontend (`parser-frontend`):** React + Vite + TypeScript; страница входа, кнопка «Запустить», статус/логи через WebSocket, таблица товаров с фильтрами/пагинацией, экспорт, история запусков.
3. **Качество парсинга:** адаптеры/селекторы под конкретные сайты, улучшение дедупликации и классификации «товар vs новость», тесты на реальных HTML-страницах.
4. **Планировщик:** запуск по расписанию (ARQ cron/APScheduler) без изменения API/парсера.
5. **RAG:** embeddings, векторный индекс, генерация карточек товаров через LLM, валидация и ссылки на источник.
6. **Битрикс24:** REST webhook, создание лидов/контактов/компаний, поля товара, сегменты, черновики рассылки.
7. **Рассылка:** e-mail и презентация/файлы, статусы доставки.
8. **Продакшен:** всё в Docker Compose, HTTPS/reverse proxy, смена секретов, бэкапы, мониторинг, масштабирование worker'ов.

---

## 14. Известные ограничения и риски

- HTML-фолбэк извлекает одну сущность на страницу и может сохранять информационные/новостные страницы, если они содержат ключевое слово; для карточек товаров нужны селекторы адаптеров.
- Несколько источников на одном крупном домене (например, поддомены СИБУР) могут пересекаться по ссылкам; стоит задавать разные `include_patterns`/`start_urls`.
- Антибот-защита, капчи, JS-сайты: Playwright помогает, но не гарантирует обход; возможны внешние ограничения.
- `robots.txt` по умолчанию соблюдается; задержка 0.7 сек на источник настраивается, но на больших сайтах обход может занимать минуты/часы.
- В кэше `data/raw` нет автоматической очистки — нужно следить за размером на диске.
- Текущая авторизация — один пользователь без ролей; для продакшена нужна полноценная модель пользователей.
- Секреты по умолчанию (`admin/admin`, dev JWT, пароль БД `1`) не предназначены для продакшена.
- Нет автоматических интеграционных тестов с БД/Redis в репозитории (проверка выполнялась вручную); при желании добавить `pytest` с маркером интеграционных тестов и временной БД.
- События WebSocket не буферизуются для переподключившихся клиентов: доступны snapshot и REST-логи; live-события, пропущенные до подключения, не воспроизводятся.
