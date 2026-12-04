# Trip or Skip (репозиторий threat-map, прежнее название — Threat Map)

Сбор официальных travel advisories (МИДы США, UK, DE, CA, NL, NZ, FI, TW, AT, JP + EASA, Израиль отдельным слоем)
→ общая шкала 0..3 → статичная карта на GitHub Pages, открываемая как Telegram Mini App.
Серверов нет: сбор и сборка в GitHub Actions.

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

## Коммиты
- Автор — владелец репозитория: `git config user.name "Aytistx"`, `user.email "192043167+Aytistx@users.noreply.github.com"`.
  Не `vadym@users.noreply.github.com`: этот адрес GitHub привязывает к чужому аккаунту `vadym`.

## Фикстуры
Реальные ответы источников снимает workflow `fetch-fixtures` в ветку `fixtures`.
