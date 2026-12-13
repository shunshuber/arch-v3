# Railway — переезд с GitHub Actions

На Actions бот живёт кусками по 5ч45м, а состояние каждый раз шифруется в кэш и
распаковывается на новом раннере. На Railway это один постоянный процесс, а сессии,
подписки, платежи, промокоды и метрики лежат на томе `/data`.

Что это меняет по факту:

- нет 5–6-минутных дыр между прогонами и гонки двух поллеров;
- нет `state.enc`, `STATE_KEY` и шага `pack state` — файлы пишутся сразу на том;
- деплой по `git push` или `railway up`, простой на редеплое — секунды;
- `/backup` отдаёт архив состояния в личку, потому что кэша, из которого можно
  восстановиться, больше нет.

Цена: Hobby $5/мес (включает $5 usage). Бот занимает ~0.1 vCPU и ~300 МБ, так что
укладывается в базовые $5. Пробный кредит $5 даётся один раз.

## Состояние на сейчас

- проект `arch-v3` (`a03b0088-2f78-4f93-9810-bd8e6e7e14c9`), сервис `arch-v3`,
  том `arch-v3-volume` смонтирован в `/data`;
- переменные стоят все: `BOT_TOKEN`, `CASHIER_TOKEN`, `XROCKET_API_KEY`,
  `TG_API_ID`, `TG_API_HASH`, `ADMIN_IDS=8661362112`, `DATA_DIR=/data`,
  `RAILWAY_DEPLOYMENT_OVERLAP_SECONDS=0`;
- бот переехал: `online as @Arch_V3Bot`, 29 сессий, `paid: 19`, канал привязан,
  карточный и крипто-поллеры запущены;
- `bot.yml` — `disabled_manually`; кэш `state-48983354317-1` остаётся точкой отката.

## Возврат на GitHub Actions (13.12.2026)

Railway закрыл деплой на пробном плане: последний деплой — `FAILED`,
`runtimePick.reason = feature_rejected`, правило `pre-deploy-trial-free`,
причина — том в сервисе. То есть сервис больше не поднимается, а состояние на
томе оттуда не выгружается: `railway ssh` не настроен, деплой отклоняется,
команды скачивания тома в API нет (есть только backup/restore внутри Railway).

Поэтому хостинг вернулся на Actions:

- источник состояния — кэш `state-48983354317-1` (записан 12.12 в 14:37, это
  момент переезда на Railway). Всё, что успело появиться на Railway за ~9 часов
  работы, в кэш не попало: Railway-логи хранят только последние ~1.5 часа, а том
  недоступен. Платёж, оформленный в этом окне, нужно выдать вручную;
- `bot.yml` включён заново и запущен через `workflow_dispatch`; сервис Railway
  остановлен (`deploymentStopped: true`), повторный деплой невозможен, так что
  второй поллер на тот же токен не появится;
- `DATA_DIR` на Actions не задан: состояние снова живёт в каталоге репозитория и
  шифруется в кэш шагом `pack state`. `Dockerfile`, `docker-entrypoint.sh`,
  `railway.json` остаются в репозитории как готовый переезд на Railway Hobby,
  если пробный план разблокируют.

Проверка после возврата:

```powershell
gh workflow list --repo shunshuber/arch-v3
gh run list --repo shunshuber/arch-v3 --workflow arch-v3 --limit 3
gh run view <run-id> --repo shunshuber/arch-v3 --log | Select-String "online as|paid:|sessions:"
```


---

## Что уже лежит в репозитории

| Файл | Зачем |
|---|---|
| `Dockerfile` | python:3.11-slim, `requirements.txt`, `/app`, том `/data` |
| `docker-entrypoint.sh` | первый запуск: разворачивает `seed/` в `/data`, подхватывает `SESSIONS_B64`, копирует `grants.json` и `forever.json` |
| `railway.json` | сборка из Dockerfile, рестарт `ALWAYS` |
| `.dockerignore`, `.railwayignore` | в образ не попадают `.env`, логи, старые сессии; `seed/` наоборот остаётся |
| `config.py` | `DATA_DIR` — корень состояния; на Actions переменная не задана и всё остаётся как было |
| `.github/workflows/export-state.yml` | разово выгружает живое состояние из кэша Actions в артефакт |
| `tools/prepare-railway.ps1` | собирает `staging/` = репозиторий + распакованный `seed/` |
| `main.py` | `/backup` — архив состояния документом в личку админу |

---

## 0. CLI

```powershell
npm i -g @railway/cli
railway --version
railway login
```

`railway login` открывает браузер. Если браузера нет: `railway login --browserless`
печатает ссылку и код, подтверждение вводится на телефоне. Аккаунт — railway.com,
вход через GitHub.

---

## 1. Снять состояние с Actions

Пока прогон идёт, кэш не обновляется до его завершения. Отменённый прогон всё равно
выполняет `pack state` (так и появился `state-48977526865` после cancel), поэтому
порядок такой:

```powershell
gh run list -R shunshuber/arch-v3 --workflow bot.yml --limit 3
gh run cancel <id> -R shunshuber/arch-v3
gh run list -R shunshuber/arch-v3 --workflow bot.yml --limit 2   # дождаться, пока не останется in_progress
```

```powershell
gh workflow run export-state.yml -R shunshuber/arch-v3
gh run list -R shunshuber/arch-v3 --workflow export-state.yml --limit 1
gh run watch <id> -R shunshuber/arch-v3
gh run download <id> -R shunshuber/arch-v3 -n state-plain -D migrate
```

Получится `migrate\state.tar.gz` (~350 КБ): `sessions/`, `subs.json`,
`payments.jsonl`, `promos.json`, `notes.json`, `metrics.json`, `users.json`,
`refs.json`, `channel.json`, `monitors.json`, `verified.json`, pending-файлы и
последние 100 логов.

На это время бот офлайн. Непрочитанные апдейты Telegram держит 24 часа, так что
короткое окно ничего не теряет.

---

## 2. Погасить GitHub — до первого старта Railway

```powershell
gh workflow disable bot.yml -R shunshuber/arch-v3
gh run list -R shunshuber/arch-v3 --workflow bot.yml --limit 2
```

Два поллера на один токен — это 409 и потерянные апдейты. Сначала гасим Actions,
только потом поднимаем Railway. Обратно: `gh workflow enable bot.yml`.

---

## 3. Проект, сервис, том, переменные

Команды проверены на CLI 5.81.1 (npm-пакет `@railway/cli`).

```powershell
powershell -File tools\prepare-railway.ps1
cd staging
railway init -n arch-v3        # проект + линк на текущую папку
railway add -s arch-v3         # пустой сервис без источника
railway variable set BOT_TOKEN=... CASHIER_TOKEN=... XROCKET_API_KEY=... `
    ADMIN_IDS=8661362112 DATA_DIR=/data RAILWAY_DEPLOYMENT_OVERLAP_SECONDS=0 `
    --service arch-v3 --skip-deploys
```

`railway variable set` принимает несколько пар сразу, `--skip-deploys` не даёт
сервису стартовать раньше времени. То же самое можно вставить в dashboard:
**Variables → Raw Editor**.

Том в CLI 5.x не создаётся, только через dashboard: сервис `arch-v3` →
**Settings → Volumes → Add Volume**, mount path **`/data`**. Сделать до первого
деплоя: если том забыть, `seed/` всё равно развернётся на чистом томе при
следующем старте, но записи между деплоями потеряются.

Переменные:

```
BOT_TOKEN=...
CASHIER_TOKEN=...
XROCKET_API_KEY=...
ADMIN_IDS=8661362112
DATA_DIR=/data
RAILWAY_DEPLOYMENT_OVERLAP_SECONDS=0
```

`CLOUDTIPS_LAYOUT`, `LOG_CHAT_ID`, `CHANNEL_LINK`, `LOG_FEED`, `TG_API_ID`,
`TG_API_HASH` — необязательные, дефолты те же, что в `config.py`.
`SESSIONS_B64` / `EXTRA_SESSIONS_B64` — только если том пришёл пустым без `seed/`.

`RUN_DEADLINE` не ставить: `0` (дефолт) — работать без остановки.
`RAILWAY_DEPLOYMENT_OVERLAP_SECONDS=0` не даёт старому и новому контейнеру
пересекаться, иначе оба поллят токен.

Settings → **Serverless / App Sleeping — выключено**, реплика одна.

Первый деплой:

```powershell
cd staging
railway up -s arch-v3
railway logs
railway logs -b          # если сборка упала
```

В логах должно быть:

```
state: restored N sessions from the migration bundle
state: N sessions, 1.2M on disk in /data
online as @Arch_V3Bot (id ...), sessions: N, channel: ..., paid: N
```

---

## 4. Проверка

- `/start` — меню, гейт, баннер.
- `/admin` — DAU, выручка, конверсия: цифры должны совпасть с тем, что было до
  переезда (они читаются из `payments.jsonl` и `metrics.json` на томе).
- `🎟 Промокод` — бейдж `@ArchV3Here` и список кодов на месте.
- `/backup` — приходит `state_backup_*.tar.gz`, открой и убедись, что внутри
  `subs.json` и `sessions/`.
- Один тестовый платёж картой (копеечный хвост) и один крипто-инвойс.

---

## 5. Автодеплой с GitHub (после первого seed-деплоя)

Railway → сервис → **Settings → Source → Connect Repo** → `shunshuber/arch-v3`,
ветка `main`. Дальше `git push` деплоит сам, `railway up` больше не нужен.

Важно: подключать репозиторий **после** того, как том засеян. Иначе первый
автодеплой стартует без `seed/`, создаст пустое состояние и поставит `.seeded`.

`bot.yml` после переезда можно удалить — он больше не нужен. Пока оставлен
выключенным, чтобы был путь отката.

---

## 6. Откат

```powershell
gh workflow enable bot.yml -R shunshuber/arch-v3
gh workflow run bot.yml -R shunshuber/arch-v3
```

Кэш Actions на момент миграции. Всё, что произошло на Railway после, в нём
отсутствует: подписки и платежи за этот период придётся вернуть вручную
(`/grant`, промокоды), поэтому реальный откат возможен только сразу после переезда.
Если откат нужен позже — сначала `/backup` на Railway, но распаковать архив в кэш
нельзя, проще остаться на Railway.

---

## 7. Бэкап и восстановление

`/backup` собирает `/data` без `logs/` и отдаёт документом в личку. Делать раз в
сутки или перед крупными выдачами: тома Railway не версионируются.

Восстановление:

1. Скачать архив.
2. В `staging/seed/` распаковать его содержимое:
   `tar -xzf state_backup.tar.gz -C staging/seed`.
3. Удалить том (или создать новый сервис с чистым томом `/data`).
4. `railway up -s arch-v3` — entrypoint развернёт seed в пустой том.

Сессии, если Telegram их отозвал при смене IP: перелогиниться локально через
`session_login.py`, собрать `*.session` в tar.gz и прислать боту документом —
`accept_archive` принимает архивы от админа.

---

## 8. Диагностика

```powershell
railway status
railway logs
railway logs -b
railway variable list --kv
railway open
```

| Симптом | Причина |
|---|---|
| `409 Conflict` в логах | второй поллер: активный прогон Actions или пересечение деплоя |
| `state: 0 sessions` | `seed/` не попал в контекст: пересобрать `-Force`, проверить `.railwayignore` |
| После редеплоя пустые подписки | том не смонтирован в `/data` или `DATA_DIR` не совпадает |
| Сборка упала на `tgcrypto` | в образе есть `gcc`; смотреть `railway logs -b` |
| `dockerfile invalid: docker VOLUME` | Railway монтирует том сам, `VOLUME` в Dockerfile запрещён |
| Сервис «спит» | включён Serverless / App Sleeping |

---

## Чек-лист

- [ ] `export-state.yml` прогнан, `migrate\state.tar.gz` скачан
- [ ] `gh workflow disable bot.yml`, активных прогонов нет
- [ ] проект и сервис `arch-v3`, том `/data`, переменные залиты
- [ ] первый `railway up` с `seed/`, в логах `restored N sessions`
- [ ] `/admin`, `/backup`, тестовый платёж
- [ ] Serverless выключен, реплика одна
- [ ] (опционально) подключён репозиторий для автодеплоя
