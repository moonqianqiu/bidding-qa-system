# 自建 bge-m3 嵌入服务（deploy/emb）

> 目的：让 bge-m3 的**学习型稀疏**真正交付（第三方 `/embeddings` 端点普遍不返回 `sparse_embedding`），
> 使检索的三条向量通道（dense / sparse / sparse_bm25）全量可用。设计口径见 `docs/01` §4.1，
> 运维步骤见 `docs/06_部署与运维手册.md` §3.1。
>
> **2026-12-01 起当前部署 = 本机 Windows CPU + ONNX Runtime int8**（远端 SLali L20 到期下线）。
> 两种实现响应形状完全一致，客户端无需区分：
> `data[i] = {embedding[1024], sparse_embedding{indices,values}}`。

## 当前：本机 ONNX（Windows / CPU）

| 文件 | 作用 |
|---|---|
| `onnx_server.py` | FastAPI：ONNX Runtime 推理（dense + 学习型 sparse），OpenAI 兼容 `/v1/embeddings`、`/v1/models`、`/health` |
| `quantize_onnx.py` | 把 fp32 ONNX（`yuniko-software/bge-m3-onnx`，三输出）动态量化为 int8 |
| `onnx_ref_check.py` | 与远端参考向量对比：dense 余弦 / sparse 余弦 / top-10 重合 / 延迟 |
| `install-win.sh` | 建 Python 3.12 venv + 装 `onnxruntime/onnx/tokenizers/fastapi/uvicorn`（**不装 torch**） |
| `emb-start-win.sh` / `emb-stop-win.sh` | 用户级起停，pid 文件 `data/run/emb.pid`、日志 `data/run/emb.log` |

模型文件（已在 `.gitignore`）——**运行期只加载 3 个文件，合计 ~545MB**（`onnx_server.py:37-40`
只读这三条路径，其余整包留着也不参与推理）：

```
# 运行必需（删掉服务就起不来）
data/models/bge-m3-onnx/model_int8.onnx         # 量化后图（996KB）
data/models/bge-m3-onnx/model_int8.onnx.data    # 量化后权重 543MB
data/models/bge-m3/tokenizer.json               # HF tokenizers（17MB）

# 已裁剪（2026-12-01 释放 4.3GB）：只在「重新量化 / 重新导出 / 回远端」时需要
data/models/bge-m3/pytorch_model.bin            # ✂ HF 原始权重 2.27GB
data/models/bge-m3/colbert_linear.pt            # ✂ 未使用（ONNX 图已含 ColBERT 头）
data/models/bge-m3-onnx/bge_m3_model.onnx{,_data}  # ✂ fp32 图 + 权重 2.1GB
data/models/bge-m3-onnx/bge_m3_tokenizer.onnx   # ✂ 未使用（分词走 tokenizer.json）4.8MB
```

保留的小件：`config.json` / `modules.json` / `1_Pooling/` / `sentencepiece.bpe.model` /
`sparse_linear.pt`（合计 ~5MB，供口径追溯与慢分词器回退；运行期同样不加载）。

部署步骤（实测：Windows 10 + Ryzen 5 4500U 6C / 15.4GB）：

```bash
bash deploy/emb/install-win.sh
# 模型文件按下文「模型来源」准备；然后：
bash deploy/emb/emb-start-win.sh          # 默认 127.0.0.1:8003
curl -s http://127.0.0.1:8003/health      # device=cpu / backend=onnx-int8 / sparse=always
python deploy/emb/onnx_ref_check.py       # 与 deploy/emb/reference/emb_ref_remote.json 对比
```

客户端（`backend/.env`）：

```
EMBEDDING_BASE_URL=http://127.0.0.1:8003/v1
EMBEDDING_API_KEY=<data/run/emb-api-key.txt 内容>
EMBEDDING_MODEL=BAAI/bge-m3
```

### 模型来源（从已下线的远端抢救 / 重新获取）

- 权重/分词器：远端 `~/group_4/z/emb/models/bge-m3` 整目录 scp 到 `data/models/bge-m3`（含 `tokenizer.json`）
- ONNX 图：`https://hf-mirror.com/yuniko-software/bge-m3-onnx/resolve/main/{bge_m3_model.onnx,bge_m3_model.onnx_data}`
- int8：`python deploy/emb/quantize_onnx.py <fp32.onnx> data/models/bge-m3-onnx/model_int8.onnx`
  （动态量化，CPU 上约 20 分钟、峰值内存 ~4GB；**量化时不要同时跑 backend/PG/Neo4j 重负载**）

**只补回被裁剪的文件**（日常运行不需要，仅重新量化/重导出时）：

```bash
# fp32 ONNX（重新量化用，2.1GB ≈ 3MB/s 下约 12 分钟）
curl -L -o data/models/bge-m3-onnx/bge_m3_model.onnx \
  https://hf-mirror.com/yuniko-software/bge-m3-onnx/resolve/main/bge_m3_model.onnx
curl -L -o data/models/bge-m3-onnx/bge_m3_model.onnx_data \
  https://hf-mirror.com/yuniko-software/bge-m3-onnx/resolve/main/bge_m3_model.onnx_data
# HF 原始权重（2.27GB；fetch-weights.sh 会顺带拉 tokenizer 与线性头）
bash deploy/emb/fetch-weights.sh
```

量化产物校验：`python deploy/emb/onnx_ref_check.py` 应输出 `PARITY PASS`
（dense min ≥0.97 / sparse mean ≥0.99；2026-12-01 实测 dense 0.977584、sparse 0.990673）。

### 实测口径（2026-12-01）

- fp32 ONNX vs 远端 GPU：dense 余弦 min 0.999983、sparse 余弦 min 0.999938、top-10 重合 1.0
- int8 vs 远端 GPU：dense 余弦 min 0.977584 / mean 0.983803，sparse 余弦 min 0.990673，
  **三套检索金集指标与远端基线完全一致**（rag_v0 / rag_law_v1 全 1.0；rag_faq_v2 nDCG 0.9783 / MRR 0.971）
- 延迟（CPU int8，6 线程，单条）：p50 ~30-60ms、p95 ~120-180ms；冷启动首请求由启动预热吸收
- 内存：模型常驻 ~1GB（int8），远低于 fp32 的 ~2.5GB

## 历史：远端 GPU（SLali L20，2026-11-23 ~ 2026-12-01）

| 文件 | 作用 |
|---|---|
| `install.sh` | venv + torch + FlagEmbedding（版本成组钉死，见脚本注释） |
| `fetch-weights.sh` | 从 `hf-mirror.com` 拉 `BAAI/bge-m3`（`pytorch_model.bin` + `sparse_linear.pt`/`colbert_linear.pt` 线性头） |
| `server.py` | FastAPI + FlagEmbedding（dense + 学习型 sparse），与 ONNX 版响应形状一致 |
| `emb-start.sh` / `emb-stop.sh` | 用户级 nohup 起停（Ubuntu + L20 实测） |

部署（Ubuntu 24.04 + L20 48G）：

```bash
export EMB_BASE=$HOME/group_4/z/emb
mkdir -p "$EMB_BASE"/{models,logs,run,app}
cp server.py "$EMB_BASE/app/"
bash install.sh && bash fetch-weights.sh
python3 -c "import secrets;print(secrets.token_urlsafe(32))" > "$EMB_BASE/run/api-keys.txt"
bash emb-start.sh && curl -s http://127.0.0.1:8002/health
```

## 注意

- **密钥不入库**：`data/run/emb-api-key.txt`（或远端 `run/api-keys.txt`）被 `.gitignore` 排除。
- 进程内串行：一次处理一个 batch（CPU 线程不抢；GPU 版不抢显存）。
- 换回第三方端点无需改代码：客户端对缺 `sparse_embedding` 的响应按 None 降级并打一次 WARNING，
  `query_hybrid` 只走 dense 单路（BM25 仅在嵌入整体不可用时兜底）。
- 远端服务器到期后，`data/processed/emb_ref_remote.json` 是唯一可复现的向量级对比基准，勿删。
