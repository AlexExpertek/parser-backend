# Parser Backend

Backend веб-парсера по сайтам нефтехимической отрасли. Сервис обходит сайты-источники, ищет релевантные страницы и товары по ключевым словам («нефтехимия» и словоформы), извлекает контактные и товарные данные, сохраняет их в PostgreSQL и отдаёт через REST API и WebSocket для админ-панели.

## О проекте

Что умеет MVP:

- обход сайтов по внутренним ссылкам с лимитами глубины и числа страниц;
- загрузка страниц через `httpx` и Playwright (для JS-сайтов, в режиме `auto` или `browser`);
- учёт `robots.txt`, задержки на домен, ретраи, кэш сырого HTML;
- извлечение наименования, артикула, e-mail, телефонов, описания, характеристик и URL страницы;
- фильтрация по ключевым словам с лемматизацией (pymorphy3), скоринг релевантности;
- дедупликация по артикулу и названию в рамках источника;
- сохранение запусков, страниц, товаров и логов в PostgreSQL;
- очередь фоновых задач через Redis + ARQ worker;
- статусы, прогресс и логи запуска в реальном времени через WebSocket;
- авторизация администратора по JWT (`admin/admin` по умолчанию);
- экспорт найденных товаров в CSV и XLSX;
- ручной запуск парсера через API (кнопка в будущей админке).

В текущую версию не входят: RAG-генерация карточек, интеграция с Битрикс24, рассылка и планировщик по расписанию — они добавляются следующими этапами поверх этого backend.

## Архитектура

```
                 Frontend / API-клиент
                    │ REST        │ WebSocket
                    ▼             ▼
┌──────────────────── FastAPI ────────────────────┐
│  REST API              WebSocket                │
│  /auth, /runs,         /ws/runs/{id}            │
│  /items, /sources,     snapshot + события       │
│  /export, /health                               │
└────────────────────────┬────────────────────────┘
                         ▼
               Сервисный слой (services)
   AuthService · RunService · PipelineService
   EventBus · ExportService
                         │
        ┌────────────────┼─────────────────┐
        ▼                ▼                 ▼
   Доменный слой     Репозитории      Инфраструктура
   parser            PostgreSQL        Redis (ARQ очередь,
   discovery         (SQLAlchemy)      Pub/Sub событий)
   fetch             │                 файловый кэш HTML
   extract           ▼                 конфиги, логи
   normalize     crawl_runs, sources,
   filter        pages, items, run_logs, users
   dedupe
```

Конвейер парсинга: `discovery → fetch → extract → normalize → filter → dedupe → save`.

Запуск:

1. `POST /api/v1/runs` создаёт запись запуска в PostgreSQL (`queued`) и ставит задачу в Redis через ARQ.
2. ARQ worker забирает задачу, переводит запуск в `running` и запускает `PipelineService`.
3. Парсер обходит источники, сохраняет страницы/товары/статистику в PostgreSQL.
4. События (`status`, `stage`, `progress`, `log`, `result`, `error`) публикуются в Redis-канал `run:{id}:events`.
5. FastAPI пересылает события подключённым WebSocket-клиентам.
6. При завершении запуск получает статус `completed`, `failed` или `cancelled`.

Слои разделены по зависимостям: `api/ws → services → parser / repositories → db`. Доменный слой `parser` не зависит от FastAPI и БД, репозитории — единственное место SQL-запросов.

## Стек

- Python 3.12, FastAPI, Uvicorn
- PostgreSQL 18, SQLAlchemy 2 async, asyncpg, Alembic
- Redis 8 + ARQ worker
- httpx, BeautifulSoup4, lxml, Playwright Chromium
- pymorphy3, PyYAML, Pydantic v2 / pydantic-settings, PyJWT
- openpyxl + стандартный csv (экспорт)
- pytest, ruff, mypy

## Структура проекта

```
parser-backend/
  app/
    main.py              # FastAPI app, lifespan, CORS, роутеры
    api/                 # REST-роутеры и зависимости
    ws/                  # WebSocket-роутер и протокол
    schemas/             # Pydantic-схемы API/WS
    services/            # AuthService, RunService, PipelineService, EventBus, ExportService
    parser/
      models.py
      discovery/         # извлечение ссылок и фильтр URL
      fetch/             # http_fetcher, browser_fetcher, robots, cache, rate_limit
      extract/           # generic extractor + адаптеры сайтов
      normalize/         # текст, телефоны, e-mail, артикулы
      filter/            # ключевые слова (pymorphy3)
      dedupe/
    repositories/        # доступ к данным
    db/                  # сессии, ORM-модели, enums
    core/                # настройки, безопасность, логи, очередь
    tasks/               # ARQ worker
  alembic/               # миграции
  config/
    sources.yaml         # источники и лимиты обхода
    keywords.yaml        # ключевые слова и стоп-слова
  tests/                 # unit-тесты и HTML-фикстуры
  docker-compose.yml     # PostgreSQL и Redis
  .env.example
```

## Требования

- Python 3.12 и [uv](https://docs.astral.sh/uv/)
- Docker Desktop с WSL2 или Hyper-V (для PostgreSQL и Redis в контейнерах) **или** локальные PostgreSQL 18 и Redis
- Браузер Playwright Chromium — нужен только для JS-сайтов

## Быстрый старт (Docker: PostgreSQL + Redis)

```powershell
# 1. Зависимости Python
uv sync

# 2. Локальное окружение
Copy-Item .env.example .env

# 3. Поднять PostgreSQL (порт 5433) и Redis (порт 6379)
docker compose up -d

# 4. Применить миграции
uv run alembic upgrade head

# 5. Терминал 1 — API
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# 6. Терминал 2 — ARQ worker
uv run arq app.tasks.worker.WorkerSettings

# 7. Один раз установить браузер для Playwright (если нужен fallback JS)
uv run playwright install chromium
```

Проверка:

- Swagger UI: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/api/v1/health
- Готовность (БД + Redis): http://127.0.0.1:8000/api/v1/health/ready
- Вход по умолчанию: `admin / admin`

> Docker Desktop на Windows требует включённых WSL2 или Hyper-V и перезагрузки после включения компонентов Windows.

## Локальный запуск без Docker

Backend можно запустить на локальных PostgreSQL и Redis, без контейнеров.

1. Запустите PostgreSQL 18 на `127.0.0.1:5433` (или измените `DATABASE_URL` в `.env`), создайте базу `parser` и пользователя `parser` с паролем `1`.
2. Запустите Redis на `127.0.0.1:6379`.
3. Выполните шаги 1, 2, 4–7 из раздела «Быстрый старт», пропустив `docker compose up -d`.

Для отдельного пользовательского кластера PostgreSQL на Windows (без изменения существующей службы) можно использовать бинарники из `C:\Program Files\PostgreSQL\18\bin`: `initdb`, `pg_ctl start -o "-p 5433 -h 127.0.0.1"`, `createdb`.

## Конфигурация

### `.env`

Основные параметры (см. `.env.example`):

- `DATABASE_URL` — строка подключения SQLAlchemy (по умолчанию `postgresql+asyncpg://parser:1@127.0.0.1:5433/parser`);
- `REDIS_URL` — адрес Redis;
- `JWT_SECRET`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES` — авторизация;
- `ADMIN_USERNAME`, `ADMIN_PASSWORD` — администратор, создаётся при старте;
- `SOURCES_CONFIG_PATH`, `KEYWORDS_CONFIG_PATH` — пути к YAML;
- `MAX_CONCURRENT_FETCHES`, `PLAYWRIGHT_CONCURRENCY`, `REQUEST_TIMEOUT_SECONDS`, `HTTP_RETRIES`;
- `DEFAULT_MAX_PAGES`, `DEFAULT_MAX_DEPTH`, `DEFAULT_DELAY_SECONDS`;
- `DATA_DIR`, `RAW_CACHE_ENABLED`.

### `config/sources.yaml`

Для каждого источника задаются:

- `key`, `name`, `base_url`, `start_urls`;
- `mode`: `http` | `browser` | `auto`;
- `max_pages`, `max_depth`, `delay_seconds`, `obey_robots`;
- `include_patterns`, `exclude_patterns`, `product_link_patterns` (регулярные выражения);
- `selectors` — CSS-селекторы для нестандартной вёрстки (`container`, `name`, `article`, `description`, `email`, `phone`);
- `enabled`.

В репозитории настроены 4 российских источника для MVP: СИБУР, Neftegaz.RU, ChemPort.Ru, Метапром. Лимиты небольшие; при необходимости их можно увеличить.

### `config/keywords.yaml`

- `terms` — ключевые слова и формы («нефтехимия», «нефтехим», «нефтехимический» и т.д.);
- `stop_words` — стоп-слова.

Словоформы дополнительно покрываются лемматизацией pymorphy3: например, «нефтехимической» сопоставляется с «нефтехимический».

## Данные и экспорт

Таблицы PostgreSQL:

- `sources` — источники и параметры обхода;
- `crawl_runs` — статусы, время, счётчики, ошибки;
- `pages` — обработанные страницы, режим загрузки, хэш и путь к кэшу;
- `items` — товары: наименование, артикул, e-mail, телефон, полные списки `emails`/`phones`, описание, характеристики (`JSONB`), ключевые слова, скоринг, URL;
- `run_logs` — логи запусков;
- `users` — администраторы.

Сырой HTML сохраняется в `data/raw/` (отключается через `RAW_CACHE_ENABLED=false`). Экспорт генерируется по запросу: CSV в UTF-8 с BOM для Excel и XLSX.

## API

Все эндпоинты, кроме `/api/v1/health*` и `/api/v1/auth/login`, требуют заголовок `Authorization: Bearer <token>`.

| Метод | Путь | Описание |
|---|---|---|
| GET | `/api/v1/health` | Liveness |
| GET | `/api/v1/health/ready` | Проверка PostgreSQL и Redis |
| POST | `/api/v1/auth/login` | Вход, возвращает JWT (`username`, `password`) |
| GET | `/api/v1/auth/me` | Текущий пользователь |
| POST | `/api/v1/runs` | Запустить обход; тело опционально: `{"source_keys": ["chemport"]}` |
| GET | `/api/v1/runs?limit=20&offset=0` | История запусков |
| GET | `/api/v1/runs/{id}` | Статус и статистика запуска |
| POST | `/api/v1/runs/{id}/cancel` | Запросить отмену |
| GET | `/api/v1/runs/{id}/logs?limit=200` | Логи запуска |
| GET | `/api/v1/items?run_id=&source_id=&q=&limit=&offset=` | Товары с фильтрами и поиском |
| GET | `/api/v1/runs/{id}/items?...` | Товары конкретного запуска |
| GET | `/api/v1/sources` | Список источников |
| GET | `/api/v1/runs/{id}/export?format=csv\|xlsx` | Скачать CSV или XLSX |

## WebSocket

`ws://127.0.0.1:8000/ws/runs/{run_id}?token=<jwt>`

При подключении сервер отправляет `snapshot` с текущим состоянием запуска и последними логами. Далее приходят события:

```json
{
  "seq": 1,
  "type": "progress",
  "run_id": 2,
  "data": {
    "source_key": "chemport",
    "pages_processed": 10,
    "items_found": 2,
    "errors_count": 0
  },
  "ts": "2026-12-23T11:17:40.000000+00:00"
}
```

Типы событий: `status`, `stage`, `progress`, `log`, `result`, `error`. Команда от клиента:

```json
{"action": "cancel"}
```

## Проверки

```powershell
uv run ruff check .
uv run mypy app
uv run pytest -q
```

Unit-тесты покрывают нормализацию, фильтр ключевых слов, извлечение JSON-LD/HTML/селекторов, дедупликацию, фильтр ссылок, безопасность (JWT/пароли) и кэш.

## Ограничения MVP и следующие шаги

- Запуск парсера ручной (API/кнопка); планировщик по расписанию — следующий этап.
- RAG-карточки товаров, Битрикс24 и рассылка ещё не реализованы.
- Для каждого нетипового сайта может понадобиться адаптер или CSS-селекторы в `sources.yaml`.
- Сайты с сильной антибот-защитой могут требовать прокси/дополнительные настройки Playwright.
- Перед продакшеном: сменить `admin/admin` и `JWT_SECRET`, развернуть PostgreSQL/Redis в защищённом контуре, настроить HTTPS, резервное копирование и мониторинг.
