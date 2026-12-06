"""自适应内存限流与按用户串行锁。

图片处理会同时占用解码缓冲、输出画布与编码缓冲。全局并发不固定，
而是按 Linux 的 MemAvailable 动态计算：

    limit = min(IMAGE_MAX_CONCURRENCY,
                floor((available_mb - IMAGE_MEMORY_RESERVE_MB)
                      / IMAGE_MEMORY_PER_TASK_MB))

可用内存紧张时 limit 自动降到 2/1；低于“预留 + 单任务估算”时不再启动
新任务，等待最多 IMAGE_MEMORY_WAIT_TIMEOUT 秒后回复繁忙提示（不扣费）。
已在运行的任务不会被中断，限制只作用于新任务。
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from nonebot import logger

from src.plugins.image import texts
from src.plugins.image.config import MEMORY_CHECK_INTERVAL, SETTINGS
from src.plugins.image.errors import ImageBusyError

# 按 (群号, 成员 QQ 号) 缓存的用户锁
_user_locks: dict[tuple[int, int], asyncio.Lock] = {}


def available_memory_mb() -> int | None:
    """读取 Linux 的系统可用内存（MB）；非 Linux 或读取失败时返回 None。"""
    try:
        with Path("/proc/meminfo").open(encoding="ascii") as file:
            for line in file:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


class AdaptiveMemoryLimiter:
    """按系统可用内存动态计算并发上限的异步槽位。"""

    def __init__(
        self,
        *,
        max_concurrency: int,
        reserve_mb: int,
        per_task_mb: int,
        wait_timeout: int,
    ) -> None:
        self._max_concurrency = max_concurrency
        self._reserve_mb = reserve_mb
        self._per_task_mb = per_task_mb
        self._wait_timeout = wait_timeout
        self._active = 0
        self._condition: asyncio.Condition | None = None
        self._last_limit: int | None = None

    def _get_condition(self) -> asyncio.Condition:
        """懒创建 Condition（首次使用时处于事件循环内）。"""
        if self._condition is None:
            self._condition = asyncio.Condition()
        return self._condition

    def _limit(self, available_mb: int | None) -> int:
        """按可用内存计算本次允许的并发上限（0 表示不启动新任务）。"""
        if available_mb is None:
            return self._max_concurrency
        dynamic = (available_mb - self._reserve_mb) // self._per_task_mb
        return max(0, min(self._max_concurrency, dynamic))

    def snapshot(self) -> tuple[int | None, int]:
        """返回当前 (可用内存 MB, 并发上限)，供启动日志与测试使用。"""
        available = available_memory_mb()
        return available, self._limit(available)

    async def _acquire(self) -> None:
        """获取一个内存槽；等待超时抛 ImageBusyError。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._wait_timeout
        condition = self._get_condition()
        async with condition:
            while True:
                available = available_memory_mb()
                limit = self._limit(available)
                if limit != self._last_limit:
                    logger.debug(
                        f"图片编辑并发上限更新：{self._last_limit} -> {limit}"
                        f"（可用内存 {available} MB，运行中 {self._active}）"
                    )
                    self._last_limit = limit
                if self._active < limit:
                    self._active += 1
                    return
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise ImageBusyError(texts.BUSY)
                try:
                    await asyncio.wait_for(
                        condition.wait(),
                        timeout=min(MEMORY_CHECK_INTERVAL, remaining),
                    )
                except TimeoutError:
                    continue

    async def _release(self) -> None:
        """释放一个内存槽并唤醒等待者。"""
        condition = self._get_condition()
        async with condition:
            if self._active > 0:
                self._active -= 1
            condition.notify_all()

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """占用一个内存槽的上下文管理器（退出时释放）。"""
        await self._acquire()
        try:
            yield
        finally:
            await self._release()


@asynccontextmanager
async def user_lock(group_id: int, user_id: int) -> AsyncIterator[None]:
    """按 (群号, 成员 QQ 号) 串行化同一成员的图片编辑。"""
    key = (group_id, user_id)
    lock = _user_locks.get(key)
    if lock is None:
        lock = _user_locks[key] = asyncio.Lock()
    async with lock:
        yield


memory_limiter = AdaptiveMemoryLimiter(
    max_concurrency=SETTINGS.max_concurrency,
    reserve_mb=SETTINGS.memory_reserve_mb,
    per_task_mb=SETTINGS.memory_per_task_mb,
    wait_timeout=SETTINGS.memory_wait_timeout,
)
