"""本地 bge-m3 ONNX 嵌入服务（CPU）：OpenAI 兼容 /embeddings，dense + 学习型 sparse。

与远端 `deploy/emb/server.py` **响应形状逐字段对齐**：

    data[i] = {"object": "embedding", "index": i,
               "embedding": [1024 floats],
               "sparse_embedding": {"indices": [int...], "values": [float...]}}

模型：`yuniko-software/bge-m3-onnx`（dense + lexical_weights + colbert 三输出，
与官方 FlagEmbedding 同图），本地用动态 int8 量化以降低 CPU 延迟与内存。
分词用 `BAAI/bge-m3` 的 `tokenizer.json`（HF tokenizers，无 torch 依赖）。

关键口径（与 FlagEmbedding 对齐）：
- dense：取 [CLS] 隐状态后 L2 归一；
- sparse：`sparse_linear` 输出按 token 取正权重的最大值，按 token id 聚合取 max；
  过滤特殊 token（PAD/UNK/CLS/SEP = 0/1/2/3）；
- 批量：右侧 pad（pad_id=1），sparse 聚合按 attention_mask 过滤。

进程内串行（与远端单卡串行一致）：一次一个 batch，避免 CPU 线程争抢。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from tokenizers import Tokenizer

BASE = Path(__file__).resolve().parents[2]
MODEL_DIR = Path(os.environ.get("EMB_MODEL_DIR", str(BASE / "data/models/bge-m3-onnx")))
MODEL_PATH = Path(os.environ.get("EMB_ONNX_MODEL", str(MODEL_DIR / "model_int8.onnx")))
TOKENIZER_PATH = Path(os.environ.get("EMB_TOKENIZER",
                                     str(BASE / "data/models/bge-m3/tokenizer.json")))
MAX_LENGTH = int(os.environ.get("EMB_MAX_LENGTH", "2048"))
MAX_INPUTS = int(os.environ.get("EMB_MAX_INPUTS", "256"))
THREADS = int(os.environ.get("EMB_THREADS", "6"))
PAD_ID = 1
SPECIAL_IDS = {0, 1, 2, 3}  # [PAD], [UNK], [CLS], [SEP]


def _load_api_key() -> str:
    key = os.environ.get("EMB_API_KEY", "").strip()
    if key:
        return key
    key_file = Path(os.environ.get("EMB_API_KEY_FILE", str(BASE / "data/run/emb-api-key.txt")))
    if not key_file.is_file():
        raise RuntimeError(f"EMB_API_KEY / {key_file} 均未提供密钥")
    for line in key_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    raise RuntimeError(f"{key_file} 里没有有效密钥行")


API_KEY = _load_api_key()

_tokenizer = Tokenizer.from_file(str(TOKENIZER_PATH))
_tokenizer.enable_truncation(max_length=MAX_LENGTH)

_options = ort.SessionOptions()
_options.intra_op_num_threads = THREADS
_options.inter_op_num_threads = 1
_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
_options.log_severity_level = 2
_session = ort.InferenceSession(str(MODEL_PATH), sess_options=_options,
                                providers=["CPUExecutionProvider"])
_encode_lock = threading.Lock()
_started_at = time.time()

app = FastAPI(title="bge-m3 ONNX embeddings", version="1.0")


class EmbeddingRequest(BaseModel):
    model: str | None = None
    input: str | list[str]
    encoding_format: str | None = "float"
    dimensions: int | None = None
    max_length: int | None = None


def _require(authorization: str | None) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail={"error": "missing bearer token"})
    if authorization[7:].strip() != API_KEY:
        raise HTTPException(status_code=401, detail={"error": "invalid api key"})


def _batch_inputs(texts: list[str], max_length: int) -> tuple[np.ndarray, np.ndarray]:
    encs = _tokenizer.encode_batch(texts)
    maxlen = max(len(e.ids) for e in encs)
    maxlen = min(maxlen, max_length)
    input_ids = np.full((len(encs), maxlen), PAD_ID, dtype=np.int64)
    attention = np.zeros((len(encs), maxlen), dtype=np.int64)
    for i, enc in enumerate(encs):
        ids = enc.ids[:maxlen]
        input_ids[i, :len(ids)] = ids
        attention[i, :len(ids)] = 1
    return input_ids, attention


# 冷启动预热：首次 forward 含图初始化/线程池建立，实测可到数秒；用一条短文本先跑一遍，
# 避免把冷启动成本转嫁给第一个真实请求（与远端 GPU 服务的行为对齐）。
try:
    _warm_ids, _warm_mask = _batch_inputs(["预热"], MAX_LENGTH)
    _session.run(None, {"input_ids": _warm_ids, "attention_mask": _warm_mask})
except Exception:
    pass


def _to_sparse(weights: np.ndarray, ids: np.ndarray, mask: np.ndarray
               ) -> tuple[list[int], list[float]]:
    """token 级权重 → (indices, values)；按 token id 聚合取 max，滤掉非正权重。"""
    values = np.max(weights, axis=-1) if weights.ndim > 1 else weights
    agg: dict[int, float] = {}
    for i, token_id in enumerate(ids):
        if mask[i] != 1:
            continue
        tid = int(token_id)
        if tid in SPECIAL_IDS:
            continue
        w = float(values[i])
        if w > 0.0 and np.isfinite(w):
            agg[tid] = max(agg.get(tid, 0.0), w)
    if not agg:
        return [], []
    pairs = sorted(agg.items())
    idx, val = zip(*pairs)
    return list(idx), list(val)


def _encode(texts: list[str], max_length: int) -> list[dict[str, Any]]:
    input_ids, attention = _batch_inputs(texts, max_length)
    with _encode_lock:
        outputs = _session.run(None, {"input_ids": input_ids,
                                      "attention_mask": attention})
    dense = np.asarray(outputs[0], dtype=np.float32)
    sparse = np.asarray(outputs[1], dtype=np.float32)
    if dense.ndim == 1:
        dense = dense.reshape(1, -1)
    norm = np.linalg.norm(dense, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    dense = dense / norm
    items = []
    for i in range(dense.shape[0]):
        idx, val = _to_sparse(sparse[i], input_ids[i], attention[i])
        items.append({
            "object": "embedding",
            "index": i,
            "embedding": [float(x) for x in dense[i].tolist()],
            "sparse_embedding": {"indices": idx, "values": val},
        })
    return items


@app.post("/v1/embeddings")
@app.post("/embeddings")
def create_embeddings(req: EmbeddingRequest, authorization: str | None = Header(default=None)):
    _require(authorization)
    texts = [req.input] if isinstance(req.input, str) else list(req.input)
    texts = [t if isinstance(t, str) else str(t) for t in texts]
    if not texts:
        raise HTTPException(status_code=400, detail={"error": "input is empty"})
    if len(texts) > MAX_INPUTS:
        raise HTTPException(status_code=400,
                            detail={"error": f"input too large: {len(texts)} > {MAX_INPUTS}"})
    if req.encoding_format not in (None, "float"):
        raise HTTPException(status_code=400, detail={"error": "only encoding_format=float"})
    max_length = min(req.max_length or MAX_LENGTH, MAX_LENGTH)
    items = _encode(texts, max_length)
    n_tokens = int(sum(len(_tokenizer.encode(t).ids) for t in texts))
    return {
        "object": "list",
        "model": req.model or "BAAI/bge-m3",
        "data": items,
        "usage": {"prompt_tokens": n_tokens, "total_tokens": n_tokens},
    }


@app.get("/v1/models")
@app.get("/models")
def list_models(authorization: str | None = Header(default=None)):
    _require(authorization)
    return {"object": "list",
            "data": [{"id": "BAAI/bge-m3", "object": "model", "owned_by": "self-hosted-onnx"}]}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model": str(MODEL_PATH),
        "device": "cpu",
        "backend": "onnx-int8" if "int8" in MODEL_PATH.name else "onnx-fp32",
        "dim": 1024,
        "sparse": "always",
        "max_length": MAX_LENGTH,
        "threads": THREADS,
        "providers": _session.get_providers(),
        "uptime_s": round(time.time() - _started_at, 1),
    }
