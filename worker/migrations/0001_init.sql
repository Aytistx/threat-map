-- Подписчики бота. chat_id приватного чата = id пользователя Telegram.
CREATE TABLE users (
  chat_id INTEGER PRIMARY KEY,
  lang TEXT NOT NULL DEFAULT 'en',
  plan TEXT NOT NULL DEFAULT 'free',
  settings TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  -- 1 — пользователь остановил бота: рассылка ему падает с 403, не тратим на него запросы
  blocked INTEGER NOT NULL DEFAULT 0,
  -- Нажал «Сообщить, когда откроется» — одна рассылка, когда появится оплата
  notify_me_at TEXT
);

CREATE TABLE subs (
  chat_id INTEGER NOT NULL,
  country TEXT NOT NULL,
  -- Название страны на языке пользователя присылает Mini App (Intl.DisplayNames):
  -- в Python на сборке локализованных названий нет
  name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (chat_id, country)
);
CREATE INDEX subs_country ON subs (country);

-- Спрос на платную подписку: нажатия по дням и уникальные пользователи
CREATE TABLE counters (
  name TEXT NOT NULL,
  day TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (name, day)
);
CREATE TABLE clicks (
  chat_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  first_at TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (chat_id, name)
);
