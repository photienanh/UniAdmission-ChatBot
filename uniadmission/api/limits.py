"""Giới hạn số request. Bộ đếm nằm trong bộ nhớ: đủ cho một tiến trình, khởi động lại thì đếm lại từ đầu."""

import math
import time
from collections import deque
from typing import Hashable

from fastapi import HTTPException

MAX_KEYS = 10_000


class RateLimit:
    """Tối đa `limit` lượt trong `seconds` giây gần nhất cho mỗi key."""

    def __init__(self, limit: int, seconds: int, message: str):
        self.limit, self.seconds, self.message = limit, seconds, message
        self._used: dict[Hashable, deque[float]] = {}

    def take(self, key: Hashable) -> None:
        """Tính một lượt; ném lỗi 429 nếu đã hết. Lượt bị từ chối không được tính."""
        now = time.monotonic()
        if len(self._used) >= MAX_KEYS:
            self._used = {k: times for k, times in self._used.items() if times and now - times[-1] < self.seconds}
        times = self._used.setdefault(key, deque())
        while times and now - times[0] >= self.seconds:
            times.popleft()
        if len(times) >= self.limit:
            wait = math.ceil(self.seconds - (now - times[0]))
            shown = f"{wait} giây" if wait < 60 else f"{math.ceil(wait / 60)} phút"
            raise HTTPException(429, f"{self.message} Vui lòng thử lại sau {shown}.", {"Retry-After": str(wait)})
        times.append(now)

    def give_back(self, key: Hashable) -> None:
        """Trả lại lượt vừa tính."""
        if times := self._used.get(key):
            times.pop()

    def clear(self) -> None:
        self._used.clear()


_WRONG_PASSWORD = "Bạn đã nhập sai quá nhiều lần."
password_by_account = RateLimit(10, 15 * 60, _WRONG_PASSWORD)  # Key: (IP, tài khoản)
password_by_ip = RateLimit(50, 15 * 60, _WRONG_PASSWORD)  # Rộng hơn vì cả trường có thể chung một IP
register_by_ip = RateLimit(20, 60 * 60, "Có quá nhiều lượt đăng ký từ mạng này.")
chat_by_user = RateLimit(10, 60, "Bạn hỏi hơi nhanh, mỗi phút chỉ hỏi được 10 câu.")
