# AI 交接文档

> **给接手的 AI 助手 / 未来会话**：项目现在什么状态、还差什么、怎么验证。
> 分工：规则与红线在 `AGENTS.md`；命令与排障在 `docs/部署手册.md`；图解走读在 `docs/04`；设计细节在 `docs/01-03`。
> 本文只放**易变的状态**：现状快照、未完成清单、环境速览、检查清单。**更新历史不在这里**——过程记录看 [开发日志](./开发日志.md)（本文只保留当前值）。本次同步：2026-11-27（A16 数据看板 / A17 图谱关系 / PRD 维护后台三缺 / 安全三件 / D8 条款合规审查；测试 789；前端六页面）。

## 1. 一分钟上手（下一任先做这四件事）

1. 读 `AGENTS.md`（硬约束 10 条 + 预算红线）→ `docs/04` §6（一次提问的代码级走读，路径已对齐 v2.0 结构）
2. 结构速览：`docs/01` §1 分层树——**api=HTTP 适配壳、application=业务用例、工厂在各包 factory.py、组合根只有 container.build_agent_stack**；分层边界由 `tests/test_layering.py` AST 钉死（违规即红）
3. 拉起服务：`bash deploy/start.sh` → **立刻** `curl 127.0.0.1:8000/api/health` 六组件全 `ok`
4. 跑验证三连：`cd backend && uv run pytest -q`（789 例）/ `cd frontend && npm run build` / `bash deploy/e2e-chat.sh`（真实调用主模型，先看 §3 成本口径）

## 2. 质量现状（快照，接手时按 §6 复核）

| 项 | 当前值 | 复核命令 |
|---|---|---|
| 标签 | `v2.7`（自建 bge-m3 + 学习型 sparse） | `git tag -l \| tail -3` |
| 后端测试 | **797 passed**（含 Neo4j/PG 集成，服务需在线；离线时集成例 skip 属预期） | `cd backend && uv run pytest -q` |
| 分层守卫 | `tests/test_layering.py` R1-R11 全空集 + 每条规则「能红」自检 | `pytest tests/test_layering.py -q` → 3 passed |
| 类型检查 | pyrefly **49 条存量冻结基线，0 new** | `uv run --with pyrefly pyrefly check src --python-interpreter-path .venv/Scripts/python.exe` |
| 前端 | Vite + React 19 + Tailwind 4，**六页面**（问答/登录/控制台/评测/看板/图谱）+ 404；`build` 绿 | `cd frontend && npm run build` |
| 可观测 | OTel span：`chat.turn → agent.round → llm.chat_stream / tool.<name>`，旁挂 `rag.retrieve`/`persist`；**未配 `OTEL_EXPORTER_OTLP_ENDPOINT` = no-op**；可接 Langfuse OTLP / Jaeger | 见部署手册 §7 |
| 检索指标 | 三金集 × 两通道，基线 cursor = `ec766a3` / `bidqa_knowledge_v3`：**hybrid** rag_v0 8 题全 1.0、rag_law_v1 12 题全 1.0、rag_faq_v2 23 题 recall 1.0 / nDCG 0.978 / MRR 0.971；**bm25 灾备** rag_v0 与 faq 全 1.0、law nDCG 0.9218。空 relevant 记 None（没测出≠0） | `uv run bidqa eval --golden ../eval/golden/rag_v0.jsonl --mode retrieval`（付费，先报价） |
| e2e | SSE 三走向 + `--mutation-check` 变异自检 PASS；真跑调主模型属付费 | `bash deploy/e2e-chat.sh --mutation-check` |
| Agent 评测 | **42 例全过：42/42 = 1.0**，hit_cap 0 / clarify 1.0 / p95 **22.3s**（快照 `agent_20261128_agent_v0_7579232`，flags 全关基线；plan_rate/reflected 为 0 属开关关闭的预期值） | `uv run bidqa eval --golden ../eval/golden/agent_v0.jsonl --mode agent`（付费） |
| 图谱归一 | v2.1：curated 映射 9 项合并（Purchaser 3504→3495），实体项目数守恒 PASS | `python ../data/run/kg_acceptance.py` |
| 产品定位 | **练习版**（老师评估 + 甲方验收双门槛），PRD 逐项对照 = docs/03 附录B | —— |
| 旧仓 | `D:/…/bidding-qa-system` 冻结存档（原地冻结 + README 退役声明） | —— |

> 口径沿革（每份快照哪天为什么换基线）不在这里重复：见
> `docs/archive/开发日志_2026-11.md`（11-22 / 11-23 各轮）与 `backend/eval/results/` 快照文件名。

## 3. 未完成 / 可选清单（诚实版）

| 项 | 性质 | 说明 |
|---|---|---|
| **付费评测重跑（42 例）** | ✅ 2026-11-28 | 42/42 = 1.0，hit_cap 0，clarify 1.0，p95 22.3s；快照 `agent_20261128_agent_v0_7579232`（主模型实测 `sensenova-6.8-flash-lite`，flags 全关） |
| **默认管理员口令（审计 P1-5）** | ✅ 2026-11-27 全收口 | 2026-11-27 拍板「两个都做」：①**检查逻辑改种子指纹比对**——种子时把该哈希另存 `app_settings.admin_seed_hash`，之后 `UsersStore.is_seed_password()` 只做哈希对哈希（加盐哈希不能拿默认值的新哈希去比）；`doctor`/`factory` 里的默认口令明文已删，输出三态 True/False/**None（旧库无指纹=判不了，绝不冒充没问题）**；旧库在 `reset` 时自动补记指纹（**仅 admin 角色**——非 admin 改密曾把测试用户哈希写成指纹导致假阴性，已加守卫与回归测试）；②**本机口令已改**（2026-11-27 执行 reset，吊销该账号全部会话）：`bidqa doctor` 由「? 无法判定」转为**无告警**；指纹=改密前那串、当前哈希≠指纹 → `is_seed_password(admin)` = False；实测新口令可登录、旧默认口令被拒 |
| **离群值溯源** | 🟡 待甲方 | 8,489 行里 `BZGY2023CG141` 涡阳托养服务 66 亿（2,630× 均值，疑源表单位错）；`content`/`source_url` 全空、`data/raw/` 无源 xlsx，**无法自证原值**；按红线保留原值并在答案/看板如实展示 |
| **真实 PDF 语料导入** | 🟡 缺原件 | `bidqa ingest pdf` 链路已通（MinerU + pdfplumber 兜底，有契约测试）；缺 PDF 原件。命令：`uv run bidqa ingest pdf --input x.pdf --source-type 法规 --title "…" --dry-run` |
| **上传式招标文件解析** | ⏸ 以后做 | 目前只有 CLI 入库，没有「用户传一份招标文件 → 抽取项目名/预算/资质要求/评分标准」的产品功能；依赖结构化抽取，用户拍板推迟 |
| **A10 评测页详情图表** | 🟡 未建 | `/eval` 目前只有快照列表；`GET /api/eval/runs/{name}` 后端已有、前端从未调用 |
| **A7 重新生成** | 🟡 未实现 | 前端只有复制/反馈，无「按同一问题重跑」按钮（PRD 点名项） |
| **CI 实跑** | 🟡 待启 | `origin` 已配（GitHub），`ci.yml` 五 job 从未触发过；push 后点一次即可 |
| **真控制台停机演练** | 🟡 用户侧 | 进程内信号路径已演练 PASS（0.13s 收到 error 5031）；PTY 下广播式信号不可达，需真控制台复验 |
| **明确不做** | ❌ 已定 | 移动端适配 · 知识库定时增量更新（可能以后做手动工具）· 截止日期监控（数据无截止日期字段且 8,489 行全已中标）· 资格审查辅助（需付费企业库）· PDF/Word 报告导出（Markdown 够用）· 多 Agent 编排 |

## 4. 环境与数据速览

- **配置**：`backend/.env`（**用户自己管**，别代改；2026-11-14 从旧仓逐字节复制，但 11-15 起用户已自行改过判分模型名、`ONLINE_EVAL_*`、`SUBJECT_BATCH_BASE_URL`——md5 已不再与旧仓一致，以文件实读为准）。三槽位 `CHAT_/VISION_/JUDGE_*`；v2.3 增 `OCR_*`（能力型，未配置=图片自动路由退化为 Qwen 通用描述）；
  `SUBJECT_BATCH_*`=数据加工批量通道（subject-batch 与图谱归一默认通道）；
  `EMBEDDING_`=**自建 bge-m3**（SLali L20:8002，2026-11-23 起，`deploy/emb/`，恒返回 dense+学习型 sparse）、`RERANK_`=SiliconFlow；`WEB_SEARCH_PROVIDERS`=联网名册（留空=关）；`CHAT_PROFILES`=命名档；
  `CHAT_MAX_TOKENS`=8192（思考型上游先烧 reasoning，预算不足正文空）；`USERS_ENABLED`=true（admin/admin123 种子，**建议改密**）。
  配置语义以 `docs/01` §5 为准
- **服务**：8000 后端 / 3000 前端 dev / 5432 PG / 6333 Qdrant / 7474+7687 Neo4j（当前从**新仓**跑：C9 已切换）
- **数据规模**：PG 8,489 行样例中标数据（subject_matter 全量回填；agency 非空 844 行，其余 7,645 行为空——源数据如此，非建图缺陷）、Neo4j 六类 **18,519 节点**（Project 8489 / Supplier 4001 / Purchaser 3495 / SubjectMatter 2188 / Agency 306 / Location 40）与 **34,800 边**（FOR/PROCURED/WON/IN 各 8,489 + AGENTED 844；2026-11-21 只读对账与 PG 逐项相等，0 孤立/0 自环/0 重复边）、Qdrant **792 点**（法规 695 块 + FAQ 23 条 + 旧 FAQ 74 点；NIGHT-050 删除全角/半角问号重复 FAQ 点 81152374，793→792，v1 已于 2026-11-23 删除；HNSW 未建）
- **数据位置**：`data/db/`（库文件）· `data/run/`（日志/pid）· `backend/eval/results/`（快照+判分缓存，**gitignore**）· `deploy/diagnosis/`（机器级排障归档）
- **前端状态**：localStorage `bidqa.theme/lang/provider/token/user`；会话服务端主（conversations.user_id 归属）
- **结构地图**：`docs/01` §1 分层树 + `docs/04` §8 代码地图（v2.0 已对齐；旧路径 chat_stream.py/auth_core.py/service.py/postgres.py 均已不存在）

## 5. 下任的第一个建议动作

- **要收工程债**：按 §3 未 ✅ 行做（私有远端 push → 真实 PDF 语料导入 → 离群值溯源需甲方 → embed_store 口径重 ingest）
- **要补功能**：真实 PDF 语料导入（`bidqa ingest pdf --input x.pdf --source-type 法规 --title "..."`，先 dry-run）
- **要调质量**：先 `eval agent` 留基线快照（付费，跑前算成本），再改工具描述/上下文，对比前后快照
- **要改代码**：先跑 `pytest tests/test_layering.py` 理解边界——新增依赖若红，说明越层了，回 `docs/01` §3.1 对表

## 6. 交接检查清单（接手时逐项打勾）

- [ ] `git status` 干净；`git log --oneline -12` 覆盖审计修复 WP0-WP4 轮次（每轮独立 commit）
- [ ] `bash deploy/start.sh` 后 `/api/health` 六组件全 ok
- [ ] `cd backend && uv run pytest -q` → 797 passed（服务在线；离线时 Neo4j/PG 集成 skip 属预期并如实记录）
- [ ] `cd frontend && npm run build` 绿（六页面 SPA 构建）
- [ ] `bash deploy/e2e-chat.sh --mutation-check` PASS（免费）；真跑三走向属付费动作（跑前告知用户）
- [ ] `pytest tests/test_layering.py` 3 passed（分层守卫全绿；allowlist 应全空集）
- [ ] 读 `docs/04` §6（走读，路径 v2.0 口径）与 `docs/部署手册.md` §6（排障坑表，排障工具在 deploy/diagnosis/）
- [ ] 确认未动 `.env` 的 VISION / JUDGE 红线（AGENTS.md）；`ONLINE_EVAL_ENABLED` 与 §3 一致（当前 `true`、采样 0.03）
- [ ] 确认旧仓未被改动（`git -C ../bidding-qa-system status` 应干净且停在基线提交）
