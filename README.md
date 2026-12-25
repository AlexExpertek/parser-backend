# Parser Backend

Backend веб-парсера для Ступинского Торгового дома (СТД): обходит источники, ищет страницы и товары по приоритетным словам/фразам (алюминиевая лента, лист, профиль и т.д.), извлекает контактные и товарные данные, сохраняет их в PostgreSQL и предоставляет REST API и WebSocket для админ-панели.

## Возможности

- обход сайтов по внутренним ссылкам с настраиваемыми лимитами глубины и страниц;
- загрузка через `httpx` и Playwright (fallback для JS-сайтов);
- учёт `robots.txt`, задержки на домен, ретраи, кэш HTML;
- извлечение JSON-LD Product, HTML-фолбэк и CSS-селекторы;
- фильтрация по ключевым словам с лемматизацией (pymorphy3) и скорингом;
- дедупликация и сохранение в PostgreSQL;
- фоновые задачи Redis + ARQ;
- статусы, прогресс и логи в реальном времени через WebSocket;
- JWT-авторизация администратора;
- хранение сессий источников (cookies + storage_state Playwright) в зашифрованном виде, вход по форме через Playwright;
- экспорт результатов в CSV и XLSX.

## Стек

Python 3.12 · FastAPI · PostgreSQL 18 · SQLAlchemy 2 (async) + asyncpg · Alembic · Redis + ARQ · httpx · BeautifulSoup4/lxml · Playwright · pymorphy3 · Pydantic v2 · PyJWT · cryptography · openpyxl · pytest · ruff · mypy.

## Архитектура

```
Frontend / API-клиент
   │ REST + WebSocket
   ▼
FastAPI (api/, ws/)
   ▼
services (AuthService, RunService, PipelineService, EventBus, ExportService)
   ├──► parser (discovery → fetch → extract → normalize → filter → dedupe)
   └──► repositories → PostgreSQL
Redis: ARQ-очередь задач + Pub/Sub событий WebSocket
```

Подробная архитектура и требования — в [SPEC.md](SPEC.md).

## Структура

```
app/
  api/            # REST-роутеры и зависимости
  ws/             # WebSocket и протокол событий
  schemas/        # Pydantic-схемы
  services/       # бизнес-логика и оркестрация
  parser/         # discovery, fetch, extract, normalize, filter, dedupe
  repositories/   # доступ к данным
  db/             # сессии и ORM-модели
  core/           # настройки, безопасность, логирование
  tasks/          # ARQ worker
alembic/          # миграции
config/           # sources.yaml, keywords.yaml
tests/            # unit- и интеграционные тесты
```

## Быстрый старт

Требования: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker Desktop с WSL2/Hyper-V (или локальные PostgreSQL 18 и Redis).

```powershell
uv sync
Copy-Item .env.example .env
docker compose up -d              # PostgreSQL :5433 и Redis :6379
uv run alembic upgrade head

# Терминал 1 — API
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# Терминал 2 — worker
uv run arq app.tasks.worker.WorkerSettings

# Один раз, если нужен fallback для JS-сайтов
uv run playwright install chromium
```

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- Health: http://127.0.0.1:8000/api/v1/health
- Готовность (БД + Redis): http://127.0.0.1:8000/api/v1/health/ready
- Администратор по умолчанию: `admin / admin`

Без Docker: запустите PostgreSQL 18 на `127.0.0.1:5433` и Redis на `127.0.0.1:6379`, затем выполните шаги 1, 2 и 4–7 без `docker compose up -d`.

## Конфигурация

- `.env` (пример — `.env.example`): подключения к PostgreSQL/Redis, JWT, ключ шифрования сессий, администратор, лимиты парсера.
- `config/sources.yaml`: **стартовый** список источников (URL, режим `http`/`browser`/`auto`, лимиты, `robots.txt`, regex-фильтры, CSS-селекторы, опциональная `auth`). Загружается в PostgreSQL только при первом запуске на пустой таблице `sources`; дальше источники создаются, редактируются и удаляются через API/UI (`/api/v1/sources`).
- `config/keywords.yaml`: приоритетные слова/фразы (`priority_phrases`), материал/продукция для связки, boost-термины (марки, покрытия, ГОСТ, отрасли).
- `.env`: `CHECKO_API_KEY` — ключ Checko API (бесплатный тариф «Лайт» до 100 запросов/сутки); `CHECKO_BASE_URL`, `CHECKO_DAILY_LIMIT`. Ключ используется для Checko в задаче «Поиск компаний» и загрузки контактов компании. Каталоги ProductCenter и Производитель.рф работают без ключа — через свои sitemap и карточки компаний по ключевым словам, которые задаются при запуске задачи.

Сессии источников (`cookies` + `storage_state`) хранятся зашифрованными в таблице `source_sessions`; учётные данные сайтов задаются не в YAML, а через переменные окружения, имена которых указаны в `auth.username_env` / `auth.password_env`.

## API и WebSocket

Основные эндпоинты:

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/v1/auth/login` | Вход, выдача JWT |
| POST | `/api/v1/runs` | Запуск задачи: обход источников (`kind=crawl`) или поиск компаний (`kind=company_search`, `company_search.okved_codes`) |
| GET | `/api/v1/runs` | История задач |
| GET | `/api/v1/runs/{id}` | Статус и статистика задачи |
| POST | `/api/v1/runs/{id}/cancel` | Отмена задачи |
| GET | `/api/v1/runs/{id}/logs` | Логи задачи |
| GET | `/api/v1/items` | Товары с фильтрами и поиском |
| GET | `/api/v1/runs/{id}/export?format=csv\|xlsx` | Экспорт результатов |
| GET/POST | `/api/v1/sources` | Список / создание источника |
| GET/PUT/DELETE | `/api/v1/sources/{id}` | Просмотр / изменение / удаление источника |
| GET/POST | `/api/v1/industries` | Дерево отраслей / создание отрасли или подотрасли |
| GET/PUT/DELETE | `/api/v1/industries/{id}` | Просмотр / изменение / удаление отрасли (лист без компаний) |
| PUT | `/api/v1/companies/{id}/industry` | Привязать компанию к отрасли/подотрасли |
| GET | `/api/v1/companies` | Список найденных компаний (`run_id`, `q`, `has_website`, `region`) |
| GET | `/api/v1/companies/{id}` | Карточка компании |
| POST | `/api/v1/companies/{id}/enrich` | Загрузить сайт и контакты компании из Checko (1 запрос к API) |
| POST | `/api/v1/companies/{id}/source` | Создать источник парсера из сайта компании |

WebSocket: `ws://127.0.0.1:8000/ws/runs/{run_id}?token=<jwt>` — snapshot при подключении, затем события `status`, `stage`, `progress`, `log`, `result`, `error`; команда отмены: `{"action": "cancel"}`.

Полное описание API, событий, схемы БД и конфигурации — в [SPEC.md](SPEC.md).

## Проверки

```powershell
uv run ruff check .
uv run mypy app
uv run pytest -q
```

## Статус и планы

Реализованы backend MVP и frontend-админка (Vue 3 + Vite). В следующих этапах: адаптация источников и селекторов под алюминиевую тематику, Docker-инфраструктура для всех сервисов, планировщик по расписанию, RAG-карточки товаров, интеграция с Битрикс24 и рассылка.

Детали, ограничения и roadmap — в [SPEC.md](SPEC.md).
