# Trip or Skip (репозиторий threat-map, прежнее название — Threat Map)

Сбор официальных travel advisories (МИДы США, UK, DE, CA, NL, NZ, FI, TW, AT, JP + EASA, Израиль отдельным слоем)
→ общая шкала 0..3 → статичная карта на GitHub Pages, открываемая как Telegram Mini App.
Сбор и сборка — в GitHub Actions. Единственный сервер — воркер подписок на Cloudflare (`worker/`):
вебхук бота @triporskipbot, API для Mini App, база D1. Рассылку уведомлений делает шаг notify в
collect.yml (`threatmap/notify.py`), а не воркер: у бесплатного воркера 50 подзапросов на вызов.

Подробное ТЗ и правки к нему — в Project «Карта Угроз» (PDF ТЗ + «Правки к ТЗ v1»).

## Правила
- Python 3.12, type hints везде; `ruff check`, `ruff format`, `mypy` (strict для `threatmap/core`), `pytest` — зелёные перед коммитом.
- `threatmap/core/` — без I/O: ни сети, ни файлов, ни `datetime.now()` (время — аргументом).
- Адаптер = fetch (сеть) + parse (чистая функция). Нормализация уровней — только в `core/normalize.py`.
- Непонятный ответ источника → `level=None` / ошибка в журнале запусков, никогда не уровень 0.
- Сводный балл и теги причин — эвристика, так и подписываются в UI.
- Полные тексты advisory не публикуем: уровень, короткая выдержка, ссылка на первоисточник.
- UI: en / es / ru / uk, все строки в `site/i18n.js`; выдержки переводятся на все эти языки.
- Комментарии на русском — «почему», а не «что».
- Воркер: чистый JS без сборки, тесты `cd worker && node --test test/*.test.js` (Node 22, `node:sqlite` вместо D1).
  Подписчиков (Telegram ID) в репозитории и в логах Actions не держим — лог публичный.
- Платные категории уведомлений — `PAID_CATS` в `worker/src/logic.js` и `threatmap/core/notify.py`, должны совпадать.
- Plus: поездки, районы/города, группы, недельная сводка, «было / стало», GDACS — данные в D1 (миграция 0002),
  рассылка — шаги `step_*` в `threatmap/notify.py`. Оплата Telegram Stars выключена, пока нет спроса
  (переменная репозитория `PAYMENTS_ENABLED=1` включает). Plus без оплаты — секрет `PLUS_CHAT_IDS`.
  Срочное (призыв уехать, эвакуация, посольство, рост сводного уровня) за оплату не прятать.
- Метки источника: `start_param` вида `TR_seo` → `users.ref` (первый вход) и `subs.ref` (миграция 0003).
  Допустимые метки — `REFS` в `worker/src/logic.js`; метку воркер берёт из подписанного initData, не из тела запроса.

- Карта районов (TR EG TH MX IN + CO PH ID PE): ручная привязка фраз МИДов к провинциям — `config/districts.json`,
  логика — `threatmap/core/districts.py`, границы — `site/data/admin1/XX.geojson` (`scripts/prepare_admin1.py`).
  Если у МИДа появилась фраза без правила или правило осталось без фразы — его районы не рисуются (`stale`,
  предупреждение в журнале сбора). Тогда дописать правило по новой фразе из карточки страны.

## Коммиты
- Автор — владелец репозитория: `git config user.name "Aytistx"`, `user.email "192043167+Aytistx@users.noreply.github.com"`.
  Не `vadym@users.noreply.github.com`: этот адрес GitHub привязывает к чужому аккаунту `vadym`.

## Фикстуры
Реальные ответы источников снимает workflow `fetch-fixtures` в ветку `fixtures`.
