"""P2-4：共享进程缓存（检索 FIFO / Tavily WebCache）必须线程安全。

两个缓存都被 API 工作线程并发读写；无锁时 dict/OrderedDict 的「取→改→淘汰」
可能交错，最坏是 put 淘汰时 `next(iter(...))` 撞上空表抛 StopIteration。
这里用多线程高并发压测，断言不抛异常且容量始终有界。
"""

from __future__ import annotations

import threading

from bidqa.clients.tavily import WebCache
from bidqa.rag.retrieve import _FIFO


def _hammer(fn, threads: int = 8, rounds: int = 800) -> list[BaseException]:
    errors: list[BaseException] = []
    barrier = threading.Barrier(threads)

    def worker(tid: int) -> None:
        try:
            barrier.wait(timeout=5)
            for i in range(rounds):
                fn(tid, i)
        except BaseException as exc:  # noqa: BLE001 - 收集后统一断言
            errors.append(exc)

    ts = [threading.Thread(target=worker, args=(t,)) for t in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=20)
    return errors


def test_fifo_concurrent_put_get_stays_bounded() -> None:
    cache = _FIFO(size=3)

    def op(tid: int, i: int) -> None:
        cache.put((tid, i), {"v": i})
        got = cache.get((tid, i - 1))
        assert got is None or got["v"] == i - 1

    errors = _hammer(op)
    assert errors == []
    assert len(cache._data) <= 3


def test_web_cache_concurrent_put_get_stays_bounded() -> None:
    cache = WebCache()
    cache.SIZE = 4  # 实例属性覆盖类默认，压小窗口放大交错

    def op(tid: int, i: int) -> None:
        key = ("search", f"q-{tid}-{i}", "tavily", "basic")
        cache.put(key, [{"title": str(i)}])
        cache.get(key)

    errors = _hammer(op)
    assert errors == []
    assert len(cache._data) <= 4
