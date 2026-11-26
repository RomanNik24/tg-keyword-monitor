from __future__ import annotations

import hashlib
import re
import time
from collections import OrderedDict
from typing import Callable

_SPACES = re.compile(r"\s+")


class Deduplicator:
    """Помнит тексты за последние `minutes` минут, чтобы один репост
    из разных чатов не приходил несколько раз."""

    def __init__(self, minutes: int, clock: Callable[[], float] = time.monotonic):
        self._ttl = minutes * 60
        self._clock = clock
        self._seen: OrderedDict[str, float] = OrderedDict()

    @staticmethod
    def _key(text: str) -> str:
        normalized = _SPACES.sub(" ", text.casefold().replace("ё", "е")).strip()
        return hashlib.sha1(normalized.encode("utf-8")).hexdigest()

    def is_duplicate(self, text: str) -> bool:
        """Возвращает True, если такой текст уже был; иначе запоминает его."""
        if self._ttl <= 0:
            return False
        now = self._clock()
        while self._seen and next(iter(self._seen.values())) <= now - self._ttl:
            self._seen.popitem(last=False)
        key = self._key(text)
        if key in self._seen:
            return True
        self._seen[key] = now
        return False
