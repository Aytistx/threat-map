"""Общие для адаптеров чистые функции сборки Advisory."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from threatmap.core.models import Advisory
from threatmap.core.normalize import merge_readings
from threatmap.core.reasons import REASON_TAGS
from threatmap.core.text import text_hash

EXCERPT_MAX_LEN = 300


def merge_by_country(advisories: Iterable[Advisory]) -> list[Advisory]:
    """Сливает записи одного источника с одинаковой страной в одну."""
    groups: dict[str, list[Advisory]] = defaultdict(list)
    for adv in advisories:
        groups[adv.country].append(adv)
    merged: list[Advisory] = []
    for country, items in groups.items():
        if len(items) == 1:
            merged.append(items[0])
            continue
        # Ссылка и порядок — от самой тревожной записи: её пользователь захочет проверить первой
        items.sort(key=lambda a: -1 if a.reading.level is None else a.reading.level, reverse=True)
        tags = {t for a in items for t in a.reason_tags}
        text = "\n".join(a.text for a in items)
        published = [a.published_at for a in items if a.published_at is not None]
        merged.append(
            Advisory(
                source=items[0].source,
                country=country,
                raw_level=" | ".join(a.raw_level for a in items),
                reading=merge_readings([a.reading for a in items]),
                text=text,
                text_hash=text_hash(text),
                url=items[0].url,
                published_at=max(published) if published else None,
                fetched_at=items[0].fetched_at,
                excerpt=" | ".join(a.excerpt for a in items if a.excerpt),
                reason_tags=tuple(t for t in REASON_TAGS if t in tags),
                regions=tuple(dict.fromkeys(r for a in items for r in a.regions)),
            )
        )
    return sorted(merged, key=lambda a: a.country)
