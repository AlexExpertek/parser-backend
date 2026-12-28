# Parser Backend

Backend веб-парсера для Ступинского Торгового дома (СТД): обходит источники, ищет страницы и товары по приоритетным словам/фразам (алюминиевая лента, лист, профиль и т.д.), извлекает контактные и товарные данные, сохраняет их в PostgreSQL и предоставляет REST API и WebSocket для админ-панели. Есть рассылки с отправкой через Битрикс24, роли `admin`/`superadmin`, refresh-cookie и сводка мониторинга.

## Возможности

- обход сайтов по внутренним ссылкам с настраиваемыми лимитами глубины и страниц;
- загрузка через `httpx` и Playwright (fallback для JS-сайтов);
- учёт `robots.txt`, задержки на домен, ретраи, кэш HTML;
- извлечение JSON-LD Product, HTML-фолбэк и CSS-селекторы;
- фильтрация по ключевым словам с лемматизацией (pymorphy3) и скорингом;
- дерево сфер (отраслей) с ключевыми словами: автоклассификация товаров, ручная привязка, пересчёт существующих товаров, фильтр по сфере с подкатегориями;
- поиск компаний через Checko, ProductCenter, Производитель.рф и Google Custom Search;
- дедупликация и сохранение в PostgreSQL;
- фоновые задачи Redis + ARQ (health-check worker для мониторинга);
- статусы, прогресс и логи в реальном времени через WebSocket;
- авторизация по JWT с ролями `admin` / `superadmin` (`GET /auth/me` возвращает `role`), refresh-JWT в HttpOnly-cookie (`/auth/refresh`, `/auth/logout`);
- контакты: сбор e-mail/телефонов из найденных товаров и компаний (Checko, Google, каталоги, enrich) с источником и контекстом, фильтры, экспорт CSV/XLSX;
- рассылки: черновики и отправка через Битрикс24 (`crm.activity.add`), получатели — найденные контакты и/или e-mail (в UI по умолчанию `klavrenuk@yandex.ru`), HTML-текст письма, вложения (файлы/презентации до 10 МБ, до 10 штук), фильтры/сортировки, редактирование и удаление только черновиков;
- мониторинг: `GET /monitoring/overview` — проверки системы и очереди, активные задачи, статистика за 24ч/7д, последние ошибки, объёмы данных, проблемные источники;
- хранение сессий источников (cookies + storage_state Playwright) в зашифрованном виде, вход по форме через Playwright;
- экспорт результатов в CSV и XLSX (включая сферы товара и защиту от formula injection).

## Стек

Python 3.12 · FastAPI · PostgreSQL 18 · SQLAlchemy 2 (async) + asyncpg · Alembic · Redis + ARQ · httpx · BeautifulSoup4/lxml · Playwright · pymorphy3 · Pydantic v2 · PyJWT · cryptography · openpyxl · pytest · ruff · mypy.

## Архитектура

```
Frontend / API-клиент
   │ REST + WebSocket
   ▼
FastAPI (api/, ws/)
   ▼
services (AuthService, RunService, PipelineService, EventBus, ExportService,
          MailingService, MonitoringService)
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
- Пользователи по умолчанию: `admin / admin` (роль `admin`) и `superadmin / 0757` (роль `superadmin`) — значения из `.env`

Без Docker: запустите PostgreSQL 18 на `127.0.0.1:5433` и Redis на `127.0.0.1:6379`, затем выполните шаги 1, 2 и 4–7 без `docker compose up -d`.

## Конфигурация

- `.env` (пример — `.env.example`): подключения к PostgreSQL/Redis, JWT и refresh-cookie (`REFRESH_TOKEN_EXPIRE_DAYS=30`, `REFRESH_COOKIE_SECURE`, `REFRESH_COOKIE_SAMESITE`), ключ шифрования сессий, пользователи (`ADMIN_USERNAME`/`ADMIN_PASSWORD`, `SUPERADMIN_USERNAME`/`SUPERADMIN_PASSWORD`), лимиты парсера, `BITRIX24_WEBHOOK_URL` — URL входящего вебхука Битрикс24 (scope `crm`) для отправки рассылок. При старте создаются оба пользователя, существующим паролям не перезаписываются.
- `config/sources.yaml`: **стартовый** список источников (URL, режим `http`/`browser`/`auto`, лимиты, `robots.txt`, regex-фильтры, CSS-селекторы, опциональная `auth`). Загружается в PostgreSQL только при первом запуске на пустой таблице `sources`; дальше источники создаются, редактируются и удаляются через API/UI (`/api/v1/sources`).
- `config/keywords.yaml`: приоритетные слова/фразы (`priority_phrases`), материал/продукция для связки, boost-термины (марки, покрытия, ГОСТ, отрасли).
- `.env`: `CHECKO_API_KEY` — ключ Checko API (бесплатный тариф «Лайт» до 100 запросов/сутки); `CHECKO_BASE_URL`, `CHECKO_DAILY_LIMIT`. Ключ используется для Checko в задаче «Поиск компаний» и загрузки контактов компании. Каталоги ProductCenter и Производитель.рф работают без ключа — через свои sitemap и карточки компаний по ключевым словам, которые задаются при запуске задачи.
- `.env`: `GOOGLE_API_KEY`, `GOOGLE_CSE_CX` — ключ и ID поисковой системы Google Custom Search JSON API (бесплатно 100 запросов/сутки); `GOOGLE_BASE_URL`, `GOOGLE_DAILY_LIMIT`. Провайдер `google` ищет компании по ключевым словам (`<слово> производитель`) и парсит найденные сайты.

Сессии источников (`cookies` + `storage_state`) хранятся зашифрованными в таблице `source_sessions`; учётные данные сайтов задаются не в YAML, а через переменные окружения, имена которых указаны в `auth.username_env` / `auth.password_env`.

## API и WebSocket

Основные эндпоинты:

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/v1/auth/login` | Вход `{username, password, remember?}`: выдача access-JWT; при `remember=true` — HttpOnly refresh-cookie |
| POST | `/api/v1/auth/refresh` | Обновить access-JWT по refresh-cookie (перевыставляет cookie); 401 без валидной cookie |
| POST | `/api/v1/auth/logout` | Удалить refresh-cookie; 204 |
| GET | `/api/v1/auth/me` | Текущий пользователь `{id, username, role}` |
| POST | `/api/v1/runs` | Запуск задачи: обход источников (`kind=crawl`) или поиск компаний (`kind=company_search`, провайдеры `checko`/`productcenter`/`proizvoditel_rf`/`google`) |
| GET | `/api/v1/runs` | История задач |
| GET | `/api/v1/runs/{id}` | Статус и статистика задачи |
| POST | `/api/v1/runs/{id}/cancel` | Отмена задачи |
| GET | `/api/v1/runs/{id}/logs` | Логи задачи |
| GET | `/api/v1/items` | Товары с фильтрами (`run_id`, `source_id`, `q`, `industry_id` — с подкатегориями) |
| PUT | `/api/v1/items/{id}/industries` | Ручная привязка сфер к товару (`{industry_ids: int[]}`) |
| GET | `/api/v1/runs/{id}/export?format=csv\|xlsx` | Экспорт результатов |
| GET | `/api/v1/items/export` | Экспорт товаров по фильтрам (`run_id`, `source_id`, `q`, `industry_id`, `format`) |
| GET/POST | `/api/v1/sources` | Список / создание источника |
| GET/PUT/DELETE | `/api/v1/sources/{id}` | Просмотр / изменение / удаление источника |
| GET/POST | `/api/v1/industries` | Дерево сфер / создание сферы или подкатегории (`name`, `parent_id`, `description`, `keywords`) |
| GET/PUT/DELETE | `/api/v1/industries/{id}` | Просмотр / изменение / удаление сферы (удаляется только лист; связи с товарами удаляются каскадно) |
| GET | `/api/v1/companies` | Список найденных компаний (`run_id`, `q`, `has_website`, `region`) |
| GET | `/api/v1/companies/{id}` | Карточка компании |
| POST | `/api/v1/companies/{id}/enrich` | Загрузить сайт и контакты компании из Checko (1 запрос к API) |
| POST | `/api/v1/companies/{id}/source` | Создать источник парсера из сайта компании |
| GET | `/api/v1/contacts` | Контакты найденных товаров и компаний: фильтры `run_id`, `company_id`, `q`, `source_type`, `email_only`, пагинация |
| GET | `/api/v1/contacts/export` | Экспорт контактов CSV/XLSX с теми же фильтрами |
| GET/POST | `/api/v1/mailings` | Список рассылок (фильтры `q`, `status`, `content`, `created_by`, даты, сортировка, пагинация) / создание (`title`, `subject`, `body?`, `contact_ids`, `emails`, `attachment_ids`, `item_ids`, `company_ids`, `action: draft\|send`); для `send` нужен получатель; отправка через Битрикс24 каждому получателю с вложениями (полная ошибка → 502, рассылка `failed`) |
| POST | `/api/v1/mailings/attachments` | Загрузка вложения (base64, до 10 МБ) для рассылки |
| GET/PUT/DELETE | `/api/v1/mailings/{id}` | Карточка (получатели, товары, компании, логи) / обновление и удаление только черновика (иначе 409); `PUT` с `action=send` отправляет черновик через Битрикс24 (ошибка → 502, статус остаётся `draft`) |
| GET | `/api/v1/mailings/recipients` | Захардкоженный получатель `klavrenuk@yandex.ru` (в форме не используется) |
| GET | `/api/v1/monitoring/overview` | Сводка мониторинга: система и очередь, активные задачи, статистика 24ч/7д, последние ошибки, объёмы, источники |

WebSocket: `ws://127.0.0.1:8000/ws/runs/{run_id}?token=<jwt>` — snapshot при подключении, затем события `status`, `stage`, `progress`, `log`, `result`, `error`; команда отмены: `{"action": "cancel"}`.
В UI вкладка «Логи» в карточке задачи и страница «Мониторинг» доступны только роли `superadmin`; на backend API логов/мониторинга проверяет только валидность JWT.

Полное описание API, событий, схемы БД и конфигурации — в [SPEC.md](SPEC.md).

## Проверки

```powershell
uv run ruff check .
uv run mypy app
uv run pytest -q
```

## Статус и планы

Реализованы backend и frontend-админка (Vue 3 + Vite), включая сферы (отрасли) с классификацией товаров, поиск компаний через Checko, ProductCenter, Производитель.рф и Google, контакты из найденных товаров и компаний, отправку рассылок через Битрикс24 выбранным контактам и/или на e-mail, роли `admin`/`superadmin`, refresh-cookie и мониторинг. В следующих этапах: адаптация источников и селекторов под алюминиевую тематику, Docker-инфраструктура для всех сервисов, планировщик по расписанию, RAG-карточки товаров, полная интеграция с Битрикс24 (маркетинговые кампании, вложения, статусы доставки).

Детали, ограничения и roadmap — в [SPEC.md](SPEC.md).
