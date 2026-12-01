#!/usr/bin/env bash
# 一键启动（M0-4 基础版）：PostgreSQL → Qdrant → Neo4j → embedding(本地 ONNX) → backend(uvicorn workers=1)。
# 幂等：已在运行的服务自动跳过。首次运行自动从模板创建 backend/.env。
# 注意：workers=1 是硬性约定（docs/01 §6，进程内状态假定单进程）。
# NIGHT-032（2026-11-22）：backend 改以 CREATE_NEW_PROCESS_GROUP 派生（监听 pid =
# 进程组 id，stop.sh 定向投递 CTRL_BREAK 不再退化广播/拒发；见 backend 段注释）。
# venv 不存在或 pyvenv.cfg 无法解析时回退旧 uv 路径（旧 pid 语义不变）。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="$ROOT/data/run"
mkdir -p "$RUN"

# Windows 踩坑：管理员账户的令牌会被 initdb/postgres 自我降权（CreateRestrictedToken），
# 恰好剥掉 Global\ 共享内存所需的 SeCreateGlobalPrivilege（错误 1314）。
# 账户已授「创建全局对象」权利（deploy/grant-elevate.bat），PG_RESTRICT_EXEC 跳过自我降权。
export PG_RESTRICT_EXEC=1

port_up() { netstat -an | grep LISTENING | grep -qE "[:.]$1[[:space:]]"; }
wait_port() { # port 名称 超时秒
  local port="$1" name="$2" timeout="${3:-90}" waited=0
  while ! port_up "$port"; do
    waited=$((waited + 2))
    if [ "$waited" -ge "$timeout" ]; then
      echo "超时：$name 未在 ${timeout}s 内就绪（端口 $port），日志见 data/run/"
      return 1
    fi
    sleep 2
  done
  echo "  就绪: $name (:$port)"
}
winpid_of() { ps -W | awk -v p="$1" '$1==p{print $4; exit}'; }
kill_tree() {
  local wp; wp=$(winpid_of "$1")
  if [ -n "${wp:-}" ]; then taskkill //PID "$wp" //T //F >/dev/null 2>&1; else kill -9 "$1" 2>/dev/null; fi
}
# 端口属主（Windows pid，netstat -ano 最后一列）——pid 文件的唯一可信来源
port_owner() { netstat -ano | grep LISTENING | grep -E "[:.]$1[[:space:]]" | awk '{print $NF; exit}'; }

# 首次运行：占位 .env（核心槽位齐全可启动，聊天能力需填真实 key）
if [ ! -f "$ROOT/backend/.env" ]; then
  cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
  echo "已从模板创建 backend/.env（占位配置；聊天/嵌入等能力需填真实 API key）"
fi

echo "== 1/5 PostgreSQL =="
if port_up 5432; then
  echo "  已在运行 (:5432)"
elif [ ! -f "$ROOT/data/db/postgres/PG_VERSION" ]; then
  echo "  跳过：数据目录未初始化（先运行一次 deploy/grant-elevate.bat 并重新登录，再执行 deploy/install-services.sh）"
else
  "$ROOT/services/postgresql/bin/pg_ctl.exe" start -D "$ROOT/data/db/postgres" -l "$RUN/postgres.log" -o "-p 5432" >/dev/null
  wait_port 5432 PostgreSQL 60 || echo "  警告：PostgreSQL 未就绪，对应能力将降级（docs/01 §5）"
fi

echo "== 2/5 Qdrant =="
if port_up 6333; then
  echo "  已在运行 (:6333，属主 pid $(port_owner 6333))"
else
  mkdir -p "$ROOT/data/db/qdrant"
  # Qdrant 1.20+ 无 --storage-dir CLI 参数：用环境变量覆盖配置（QDRANT__<SECTION>__<KEY>）
  (cd "$ROOT/services/qdrant" && QDRANT__SERVICE__HOST=127.0.0.1 QDRANT__STORAGE__STORAGE_PATH="$(cygpath -w "$ROOT/data/db/qdrant")" ./qdrant.exe > "$RUN/qdrant.log" 2>&1 &)
  wait_port 6333 Qdrant 60 || exit 1
  port_owner 6333 > "$RUN/qdrant.pid"   # 记录真实监听者（winpid）；旧 $! 是包装进程，杀不准
fi

echo "== 3/5 Neo4j =="
if port_up 7474; then
  echo "  已在运行 (:7474)"
elif [ ! -f "$ROOT/services/neo4j/bin/neo4j.bat" ]; then
  echo "  跳过：Neo4j 未安装（deploy/download-services.sh + install-services.sh）"
else
  # Neo4j 5.26 需要 Java 17/21：优先 jdk21（微软版），回退 jdk17full / jdk
  NEO4J_JRE=""
  for d in jdk21 jdk17full jdk; do
    [ -f "$ROOT/services/$d/bin/java.exe" ] && { NEO4J_JRE="$ROOT/services/$d"; break; }
  done
  [ -z "$NEO4J_JRE" ] && { echo "  错误：找不到 Java 17/21（services/jdk21 或 jdk17full）"; exit 1; }
  # 全局临时目录（多会话共用）里 JNA 释放 jnidispatch.dll 与 browser 静态资源解压
  # 会因残留/属主不匹配报「拒绝访问」→ 给 JVM 独立 tmpdir 绕开（2026-11-10 实证）。
  # cygpath -m 出正斜杠：-D 参数里的反斜杠会被 JVM 当转义。
  NEO_TMP_DIR="$ROOT/services/neo4j/run/neo-tmp"
  mkdir -p "$NEO_TMP_DIR"
  NEO_TMP="$(cygpath -m "$NEO_TMP_DIR")"
  # MSYS 路径不作参数自动转换：JAVA_HOME 必须显式转 Windows 风格
  (cd "$ROOT/services/neo4j" && \
     export JAVA_HOME="$(cygpath -w "$NEO4J_JRE")" && \
     export JAVA_TOOL_OPTIONS="-Djava.io.tmpdir=$NEO_TMP -Djna.tmpdir=$NEO_TMP" && \
     ./bin/neo4j.bat console > "$RUN/neo4j.log" 2>&1 &)
  if wait_port 7474 Neo4j 180; then
    port_owner 7474 > "$RUN/neo4j.pid"   # 真实监听者=java.exe（winpid）
  else
    echo "  警告：Neo4j 未就绪，图谱能力降级"
  fi
fi

echo "== 4/5 embedding（本地 bge-m3 ONNX int8）=="
EMB_MODEL="$ROOT/data/models/bge-m3-onnx/model_int8.onnx"
EMB_TOK="$ROOT/data/models/bge-m3/tokenizer.json"
if [ -f "$EMB_MODEL" ] && [ -f "$EMB_TOK" ]; then
  if curl -s --noproxy '*' --max-time 2 http://127.0.0.1:8003/health >/dev/null 2>&1; then
    echo "  已在运行 (:8003)"
  else
    bash "$ROOT/deploy/emb/emb-start-win.sh" || echo "  警告：嵌入服务启动失败，检索将降级（BM25 灾备）"
    ready=0
    for _ in $(seq 1 60); do
      if curl -s --noproxy '*' --max-time 2 http://127.0.0.1:8003/health >/dev/null 2>&1; then ready=1; break; fi
      sleep 2
    done
    if [ "$ready" -eq 1 ]; then
      echo "  嵌入服务就绪 (:8003)"
    else
      echo "  警告：嵌入服务 120s 未就绪（模型加载慢/端口占用），检索将降级"
    fi
  fi
else
  echo "  跳过：本地 ONNX 模型未安装（$EMB_MODEL）"
fi

echo "== 5/5 backend =="
if port_up 8000; then
  echo "  已在运行 (:8000，属主 pid $(port_owner 8000))——要跑新代码先 bash deploy/stop.sh"
else
  # NIGHT-032：backend 以 CREATE_NEW_PROCESS_GROUP 派生——让「监听 pid = 进程组 id」。
  # 旧 uv 链（uv → .venv trampoline → 真实 python）不建进程组，stop.sh 定向投递
  # CTRL_BREAK 的目标（port_owner 记录的真实监听 pid）不是组 id：本机实证 rc=3 拒发
  # 转强停兜底；真控制台广播形态下还会整控制台波及 PG/Qdrant/Neo4j（NIGHT-028 根因）。
  # 新路径直接派生**基础解释器**（pyvenv.cfg home）+ __PYVENV_LAUNCHER__ 指向 venv
  # python（CPython 据此把 sys.executable/prefix 定位到 venv，与 trampoline 等效且
  # 无中间进程）→ Popen.pid == 真实监听 pid == 进程组 id，backend.pid 口径不变，
  # stop.sh 投递段无需改动即天然定向。代价：跳过 uv 的依赖同步——首次建环境或
  # uv.lock 变更后请先 `cd backend && uv sync`（venv 不存在时自动走下方旧路径）。
  VENV_PY="$ROOT/backend/.venv/Scripts/python.exe"
  [ -f "$VENV_PY" ] || VENV_PY="$ROOT/backend/.venv/bin/python"
  BASE_PY=""
  PYVENV_CFG="$ROOT/backend/.venv/pyvenv.cfg"
  if [ -f "$VENV_PY" ] && [ -f "$PYVENV_CFG" ]; then
    _home=$(sed -n 's/^home[[:space:]]*=[[:space:]]*//p' "$PYVENV_CFG" | tr -d '\r' | head -n 1)
    [ -n "$_home" ] && [ -f "$_home/python.exe" ] && BASE_PY="$_home/python.exe"
    [ -z "$BASE_PY" ] && [ -n "$_home" ] && [ -f "$_home/bin/python" ] && BASE_PY="$_home/bin/python"
  fi
  SPAWNED=0
  if [ -n "$BASE_PY" ]; then
    : > "$RUN/backend.log"
    # helper 侧全部是 Windows 进程语义（Popen/CreateProcess）：MSYS 路径必须先转 Windows 形式
    BASE_PYW=$(cygpath -w "$BASE_PY")
    VENV_PYW=$(cygpath -w "$VENV_PY")
    CWDW=$(cygpath -w "$ROOT/backend")
    LOGW=$(cygpath -w "$RUN/backend.log")
    if "$VENV_PY" -c 'import os, subprocess, sys
base, venv_py, cwd, log, port = sys.argv[1:6]
env = dict(os.environ)
env["__PYVENV_LAUNCHER__"] = venv_py   # 与 uv trampoline 等效：基础解释器直启 venv（无中间进程）
try:
    fh = open(log, "ab", buffering=0)
    subprocess.Popen(
        [base, "-c",
         "import sys; from bidqa.cli.main import main; sys.exit(main())",
         "serve", "--host", "127.0.0.1", "--port", port],
        cwd=cwd, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, env=env)
except OSError as exc:
    sys.stderr.write("spawn failed: %s\n" % exc)
    sys.exit(1)
' "$BASE_PYW" "$VENV_PYW" "$CWDW" "$LOGW" "8000"; then
      SPAWNED=1
    else
      echo "  警告：组派生失败，回退旧 uv 路径"
    fi
  fi
  if [ "$SPAWNED" -eq 0 ]; then
    (cd "$ROOT/backend" && uv run bidqa serve --host 127.0.0.1 --port 8000 > "$RUN/backend.log" 2>&1 &)
  fi
  if wait_port 8000 backend 60; then
    port_owner 8000 > "$RUN/backend.pid"   # 真实监听者=python 子进程（winpid）；NIGHT-032 后即进程组 id
    echo "  后端就绪，监听 pid $(cat "$RUN/backend.pid") 已记录（= 进程组 id，NIGHT-032）"
  else
    echo "  错误：backend 未就绪，日志见 data/run/backend.log"
    exit 1
  fi
fi

echo "── 启动完成（workers=1）──"
"$ROOT/deploy/status.sh"
