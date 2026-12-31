"""Bộ nhớ tạm trong RAM có hạn dùng, mất khi khởi động lại app."""

import time
from collections import OrderedDict
from typing import Generic, Hashable, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    def __init__(self, seconds: float, size: int):
        self._seconds, self._size = seconds, size
        self._items: OrderedDict[Hashable, tuple[float, T]] = OrderedDict()  # Lâu không dùng nhất đứng đầu

    def get(self, key: Hashable) -> T | None:
        saved, value = self._items.get(key, (0, None))
        if value is None:
            return None
        if time.monotonic() - saved > self._seconds:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    def put(self, key: Hashable, value: T) -> None:
        self._items[key] = (time.monotonic(), value)
        self._items.move_to_end(key)
        if len(self._items) > self._size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()
