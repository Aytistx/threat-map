-- Откуда пришёл человек: метка из start_param ссылки на Mini App (t.me/<бот>?startapp=TR_seo).
-- NULL — без метки (карта, бот, пересланная ссылка). У пользователя — первый вход, у подписки — вход,
-- в котором её оформили: так видно, сколько подписчиков дали страницы стран для поисковиков.
ALTER TABLE users ADD COLUMN ref TEXT;
ALTER TABLE subs ADD COLUMN ref TEXT;
