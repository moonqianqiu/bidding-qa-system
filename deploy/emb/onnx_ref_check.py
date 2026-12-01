"""本地 ONNX 嵌入服务 vs 远端参考向量一致性检查。

用法：
    python onnx_ref_check.py [--url http://127.0.0.1:8003/v1/embeddings] [--ref data/processed/emb_ref_remote.json]

输出：dense 余弦（min/mean）、sparse 余弦与 top-k 重合、单条延迟 p50/p95。
判定：dense min >= 0.97 且 sparse mean >= 0.99（int8 动态量化的经验阈值；
fp32 ONNX 实测 dense/sparse 均 >=0.9999）。**最终验收以三套检索金集指标为准**——
本脚本只做向量级冒烟，不替代 retrieval eval。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]


def _key() -> str:
    key = os.environ.get("EMB_API_KEY", "").strip()
    if key:
        return key
    for path in (BASE / "data/run/emb-api-key.txt",):
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    raise SystemExit("missing EMB_API_KEY / data/run/emb-api-key.txt")


def _post(url: str, key: str, text: str) -> dict:
    body = json.dumps({"model": "BAAI/bge-m3", "input": text},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)["data"][0]


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _sparse_cos(a: dict[int, float], b: dict[int, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(a.get(k, 0.0) * b.get(k, 0.0) for k in set(a) | set(b))
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8003/v1/embeddings")
    ap.add_argument("--ref", default=str(BASE / "deploy/emb/reference/emb_ref_remote.json"))
    args = ap.parse_args()
    key = _key()
    ref = json.loads(Path(args.ref).read_text(encoding="utf-8"))

    dense_cos: list[float] = []
    sparse_cos: list[float] = []
    topk_overlap: list[float] = []
    lat: list[float] = []
    for item in ref["items"]:
        t0 = time.perf_counter()
        got = _post(args.url, key, item["text"])
        lat.append((time.perf_counter() - t0) * 1000)
        dense_cos.append(_cos(item["dense"], got["embedding"]))
        a = dict(zip(item["sparse"]["indices"], item["sparse"]["values"]))
        b = dict(zip(got["sparse_embedding"]["indices"],
                     got["sparse_embedding"]["values"]))
        sparse_cos.append(_sparse_cos(a, b))
        top_a = {k for k, _ in sorted(a.items(), key=lambda kv: kv[1], reverse=True)[:10]}
        top_b = {k for k, _ in sorted(b.items(), key=lambda kv: kv[1], reverse=True)[:10]}
        topk_overlap.append(len(top_a & top_b) / max(len(top_a | top_b), 1))

    ordered = sorted(lat)
    print(f"items={len(dense_cos)}")
    print(f"dense_cos  min={min(dense_cos):.6f} mean={sum(dense_cos)/len(dense_cos):.6f}")
    print(f"sparse_cos min={min(sparse_cos):.6f} mean={sum(sparse_cos)/len(sparse_cos):.6f}")
    print(f"sparse_top10_jaccard mean={sum(topk_overlap)/len(topk_overlap):.4f}")
    print(f"latency_ms p50={ordered[len(ordered)//2]:.1f} "
          f"p95={ordered[int(len(ordered)*0.95)-1]:.1f} max={max(ordered):.1f}")
    ok = min(dense_cos) >= 0.97 and (sum(sparse_cos) / len(sparse_cos)) >= 0.99
    print("PARITY", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
