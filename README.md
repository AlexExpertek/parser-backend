# Parser Backend

Backend веб-парсера по сайтам нефтехимической отрасли: обход сайтов, извлечение товаров/контактов, фильтрация по ключевым словам, хранение в PostgreSQL, статусы и логи через WebSocket, экспорт CSV/XLSX.

## Стек

- Python 3.12, FastAPI, Uvicorn
- PostgreSQL 18, SQLAlchemy 2 (async), asyncpg, Alembic
- Redis + ARQ worker
- httpx + BeautifulSoup4/lxml + Playwright (fallback для JS-сайтов)
- pymorphy3 (словоформы ключевых слов)
- Pydantic v2 / pydantic-settings, PyJWT
- openpyxl + стандартный csv (экспорт)
- pytest, ruff, mypy

## Архитектура

```
FastAPI API + WebSocket
        │
        ▼
Сервисный слой: AuthService, RunService, PipelineService, EventBus, ExportService
        │
        ├──► Доменный слой: parser
        │      discovery → fetch → extract → normalize → filter → dedupe
        │
        └──► Инфраструктура: repositories → PostgreSQL,
                              Redis (ARQ очередь + Pub/Sub), кэш HTML, конфиги, логи
```

Запуск парсера:

1. `POST /api/v1/runs` создаёт запуск (`queued`) и ставит задачу в Redis (ARQ).
2. Worker забирает задачу, переводит запуск в `running` и выполняет конвейер.
3. События `status`, `stage`, `progress`, `log`, `result`, `error` публикуются в Redis-канал `run:{id}:events`.
4. API пересылает события подключённым WebSocket-клиентам.
5. Результаты и логи сохраняются в PostgreSQL.

## Структура

```
app/
  main.py
  api/            # REST-роутеры, зависимости
  ws/             # WebSocket-роутер, протокол
  schemas/        # Pydantic-схемы API/WS
  services/       # бизнес-логика и оркестрация
  parser/
    discovery/    # ссылки, фильтр URL
    fetch/        # http, playwright, robots, кэш, rate limit
    extract/      # общий экстрактор (JSON-LD, meta, таблицы, селекторы)
    normalize/    # текст, телефоны, e-mail, артикулы
    filter/       # ключевые слова (pymorphy3)
    dedupe/       # дедупликация
  repositories/   # доступ к данным
  db/             # сессии, ORM-модели
  core/           # настройки, безопасность, логирование, очередь
  tasks/          # ARQ worker
alembic/          # миграции
config/           # sources.yaml, keywords.yaml
tests/            # unit-тесты
```

## Локальный запуск

Требования: Python 3.12, `uv`, Docker (для PostgreSQL и Redis), браузер Chromium для Playwright (опционально, для JS-сайтов).

```powershell
# 1. Зависимости
uv sync

# 2. Окружение
Copy-Item .env.example .env

# 3. PostgreSQL и Redis в Docker
docker compose up -d

# 4. Миграции
uv run alembic upgrade head

# 5. API (терминал 1)
uv run uvicorn app.main:app --reload --port 8000

# 6. Worker (терминал 2)
uv run arq app.tasks.worker.WorkerSettings

# 7. Браузеры Playwright (один раз, если нужен fallback для JS-сайтов)
uv run playwright install chromium
```

- Swagger: http://localhost:8000/docs
- Health: http://localhost:8000/api/v1/health
- Readiness (PostgreSQL + Redis): http://localhost:8000/api/v1/health/ready
- Админ по умолчанию: `admin / admin` (из `.env`)

## Основные эндпоинты

| Метод | Путь | Описание |
|---|---|---|
| POST | `/api/v1/auth/login` | Вход, возвращает JWT |
| GET | `/api/v1/auth/me` | Текущий пользователь |
| POST | `/api/v1/runs` | Запустить парсер (ставит задачу в очередь) |
| GET | `/api/v1/runs` | История запусков |
| GET | `/api/v1/runs/{id}` | Статус запуска |
| POST | `/api/v1/runs/{id}/cancel` | Отменить запуск |
| GET | `/api/v1/runs/{id}/logs` | Логи запуска |
| GET | `/api/v1/items` | Товары с фильтрами `run_id`, `source_id`, `q`, пагинацией |
| GET | `/api/v1/runs/{id}/items` | Товары конкретного запуска |
| GET | `/api/v1/sources` | Источники |
| GET | `/api/v1/runs/{id}/export?format=csv\|xlsx` | Экспорт результатов |

Все эндпоинты кроме `/health*` и `/auth/login` требуют `Authorization: Bearer <token>`.

## WebSocket

`ws://localhost:8000/ws/runs/{run_id}?token=<jwt>`

При подключении сервер отправляет `snapshot` с текущим состоянием запуска и последними логами. Далее идут события:

```json
{"seq": 1, "type": "progress", "run_id": 1, "data": {"pages_processed": 10, "items_found": 2, "errors_count": 0}, "ts": "..."}
```

Типы событий: `status`, `stage`, `progress`, `log`, `result`, `error`.
Команда от клиента: `{"action": "cancel"}`.

## Конфигурация

- `config/sources.yaml` — источники, стартовые URL, режим (`http` / `browser` / `auto`), лимиты, `robots.txt`, шаблоны include/exclude, приоритетные ссылки на товары, CSS-селекторы.
- `config/keywords.yaml` — ключевые слова и стоп-слова. Словоформы учитываются лемматизацией pymorphy3.
- `.env` — строка подключения к PostgreSQL, Redis, JWT, админ, лимиты парсера.

Поля товара: наименование, артикул, e-mail, телефон (плюс полные списки `emails`/`phones`), описание, характеристики, URL страницы, источник, ключевые слова, скоринг.

## Проверки

```powershell
uv run ruff check .
uv run mypy app
uv run pytest -q
```

## Примечания

- Сырой HTML кэшируется в `data/raw/` (отключается `RAW_CACHE_ENABLED=false`).
- Экспорт формируется по запросу (CSV UTF-8 с BOM для Excel; XLSX).
- В MVP запуск парсера ручной (кнопка/API), расписание — следующий этап.
- Redis используется как очередь задач и Pub/Sub; постоянные данные хранятся только в PostgreSQL.
