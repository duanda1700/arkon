"""限流：per (profile, server) 滑动窗口计数（内存实现，单容器进程内有效）。

窗口 60 秒；limit<=0 表示不限流。
"""
import collections
import time

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self, limit_per_min: int) -> None:
        self.limit = limit_per_min
        self._hits: dict[tuple[str, str], collections.deque] = {}

    def allow(self, profile_key: str, server_name: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        key = (profile_key, server_name)
        dq = self._hits.setdefault(key, collections.deque())
        while dq and dq[0] <= now - WINDOW_SECONDS:
            dq.popleft()
        if len(dq) >= self.limit:
            return False
        dq.append(now)
        return True

    def current(self, profile_key: str, server_name: str) -> int:
        """当前窗口内已计入的请求数（用于错误提示）。"""
        dq = self._hits.get((profile_key, server_name))
        if not dq:
            return 0
        now = time.monotonic()
        return sum(1 for t in dq if t > now - WINDOW_SECONDS)
