-- Функции Plus: поездки, районы и города, группы, недельная сводка, оплата Telegram Stars.

-- Оплаченный Plus действует до этой даты (ISO); plan = 'plus' — бессрочно (выдан вручную)
ALTER TABLE users ADD COLUMN plus_until TEXT;
-- Когда ушла последняя недельная сводка: рассылка идёт каждый час, сводка — раз в неделю
ALTER TABLE users ADD COLUMN last_weekly TEXT;

CREATE TABLE trips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  -- {"TR": "Турция", "EG": "Египет"} — названия на языке пользователя, как в subs
  countries TEXT NOT NULL,
  start_day TEXT NOT NULL, -- YYYY-MM-DD
  end_day TEXT NOT NULL,
  -- Сводка за 3 дня до вылета уходит один раз
  summary_sent INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX trips_chat ON trips (chat_id);
CREATE INDEX trips_days ON trips (start_day, end_day);

CREATE TABLE places (
  chat_id INTEGER NOT NULL,
  country TEXT NOT NULL,
  place TEXT NOT NULL,
  -- Последний увиденный уровень района (эвристика по фразам МИДов); NULL — ещё не смотрели
  last_level INTEGER,
  created_at TEXT NOT NULL,
  PRIMARY KEY (chat_id, country, place)
);

-- Группы, куда дублируются уведомления владельца (Plus)
CREATE TABLE chat_groups (
  chat_id INTEGER NOT NULL,
  group_id INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (chat_id, group_id)
);
CREATE INDEX chat_groups_group ON chat_groups (group_id);

-- Одноразовый код для команды /connect в группе: связывает группу с владельцем
CREATE TABLE link_codes (
  code TEXT PRIMARY KEY,
  chat_id INTEGER NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE payments (
  charge_id TEXT PRIMARY KEY,
  chat_id INTEGER NOT NULL,
  stars INTEGER NOT NULL,
  plus_until TEXT NOT NULL,
  created_at TEXT NOT NULL
);
