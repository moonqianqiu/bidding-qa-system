"""P2-6：同一会话并发落库不得丢问答对（读-改-写串行化）。"""

from __future__ import annotations

import threading
import time

from bidqa.agent.loop import LoopResult
from bidqa.application.chat.history import persist_result


class SlowStore:
    """get 故意慢，放大「两个线程同时读到同一旧快照」的窗口。"""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self.lock = threading.Lock()

    def get_conversation(self, conv_id: str):
        with self.lock:
            items = list(self.items)
        time.sleep(0.05)
        return {"id": conv_id, "title": "t",
                "messages": {"schema_v": 2, "items": items}}

    def upsert_conversation(self, conv_id, title, messages, provider,
                            user_id=None, machine_domain=False) -> None:
        with self.lock:
            self.items = list(messages["items"])


def test_concurrent_persist_keeps_both_exchanges() -> None:
    store = SlowStore()
    barrier = threading.Barrier(2)

    def run(q: str, a: str) -> None:
        barrier.wait(timeout=5)
        persist_result(store, "c-p2-6", q, LoopResult(answer=a), "", "")

    ts = [threading.Thread(target=run, args=("问A", "答A")),
          threading.Thread(target=run, args=("问B", "答B"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)

    contents = [(i["role"], i["content"]) for i in store.items]
    assert ("user", "问A") in contents and ("assistant", "答A") in contents
    assert ("user", "问B") in contents and ("assistant", "答B") in contents
    assert len(store.items) == 4
