#!/usr/bin/env bash
# post-install-check.sh — 信创装后只读自检（健康检查必须校验 body：kytensor 对任意路径回 200 空 body 会假阳性）
set -uo pipefail
PORT=8003; JSON=0; CHECK_BROWSER=0; WEB_UNIT=fachuan-web
while [[ $# -gt 0 ]]; do case "$1" in
  --port) PORT="$2"; shift 2 ;; --json) JSON=1; shift ;; --check-browser) CHECK_BROWSER=1; shift ;;
  --unit) WEB_UNIT="$2"; shift 2 ;; -h|--help) echo "用法: $0 [--port 8003] [--json] [--unit fachuan-web] [--check-browser]"; exit 0 ;;
  *) echo "未知参数: $1" >&2; exit 2 ;; esac; done

REPO_ROOT=$(cd "$(dirname "$0")/../../.." && pwd)

NAMES=(); STATUSES=(); DETAILS=(); HAS_FAIL=0
record() {
  local name="$1" status="$2" detail="$3"
  detail=$(printf '%s' "$detail" | tr '\t\n' '  ')
  NAMES+=("$name"); STATUSES+=("$status"); DETAILS+=("$detail")
  [[ "$status" == "fail" ]] && HAS_FAIL=1
  return 0
}

# ---------- 1. 健康接口（必须校验 body，避免 kytensor 空 200 假阳性） ----------
health_body=$(curl -fsS -m 5 "http://127.0.0.1:${PORT}/api/v1/health/live" 2>/dev/null || true)
if printf '%s' "${health_body}" | grep -q '"status":"ok"'; then
  record "health_live" pass "http://127.0.0.1:${PORT}/api/v1/health/live 返回 status:ok"
else
  record "health_live" fail "health/live 未返回 status:ok（仅 200 空 body 不算通过，kytensor 会假阳性）"
fi

# ---------- 2. PostgreSQL pg_trgm ----------
env_file="${REPO_ROOT}/backend/.env"
DB_NAME=""; DB_USER=""; DB_PASSWORD=""; DB_HOST=""; DB_PORT=""
if [[ -f "${env_file}" ]]; then
  get_env() { grep -E "^[[:space:]]*$1=" "${env_file}" 2>/dev/null | tail -n1 | cut -d= -f2- | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"; }
  DB_NAME=$(get_env DB_NAME || true)
  DB_USER=$(get_env DB_USER || true)
  DB_PASSWORD=$(get_env DB_PASSWORD || true)
  DB_HOST=$(get_env DB_HOST || true)
  DB_PORT=$(get_env DB_PORT || true)
fi
if ! command -v psql >/dev/null 2>&1; then
  record "pg_trgm" fail "psql 不存在（未安装 postgresql 客户端，或不在 PATH）"
else
  pg_err=$(mktemp 2>/dev/null || echo /tmp/post-install-check-pg.err)
  extver=$(PGPASSWORD="${DB_PASSWORD}" psql -h "${DB_HOST:-127.0.0.1}" -p "${DB_PORT:-5432}" \
    -U "${DB_USER:-postgres}" -d "${DB_NAME:-fachuan}" \
    -tAc "select extversion from pg_extension where extname='pg_trgm'" 2>"${pg_err}" | tr -d '[:space:]')
  if [[ -n "${extver}" ]]; then
    record "pg_trgm" pass "pg_trgm=${extver}"
  else
    err=$(head -c 200 "${pg_err}" 2>/dev/null || true)
    record "pg_trgm" fail "psql 查询 pg_trgm 失败或未启用: ${err:-无输出}"
  fi
  rm -f "${pg_err}" 2>/dev/null || true
fi

# ---------- 3. systemd 关键服务 ----------
if ! command -v systemctl >/dev/null 2>&1; then
  record "systemd_web" skip "systemctl 不存在，跳过服务检查"
  record "systemd_postgresql" skip "systemctl 不存在，跳过服务检查"
  record "systemd_redis" skip "systemctl 不存在，跳过服务检查"
  record "systemd_nginx" skip "systemctl 不存在，跳过服务检查"
else
  if systemctl is-active --quiet "${WEB_UNIT}"; then
    record "systemd_web" pass "${WEB_UNIT} active"
  else
    record "systemd_web" fail "${WEB_UNIT} 未 active"
  fi
  pg_ok=0; pg_unit=""
  for u in postgresql postgresql-16; do
    if systemctl is-active --quiet "${u}"; then pg_ok=1; pg_unit="${u}"; break; fi
  done
  if [[ "${pg_ok}" == "1" ]]; then record "systemd_postgresql" pass "${pg_unit} active"; else record "systemd_postgresql" fail "postgresql / postgresql-16 均未 active"; fi
  redis_ok=0; redis_unit=""
  for u in redis-server redis; do
    if systemctl is-active --quiet "${u}"; then redis_ok=1; redis_unit="${u}"; break; fi
  done
  if [[ "${redis_ok}" == "1" ]]; then record "systemd_redis" pass "${redis_unit} active"; else record "systemd_redis" fail "redis-server / redis 均未 active"; fi
  if systemctl is-active --quiet nginx; then
    record "systemd_nginx" pass "nginx active"
  else
    record "systemd_nginx" fail "nginx 未 active"
  fi
fi

# ---------- 4. 浏览器（可选） ----------
if [[ "${CHECK_BROWSER}" == "1" ]]; then
  venv_py="${REPO_ROOT}/backend/.venv/bin/python"
  manage_py=""
  for cand in "${REPO_ROOT}/backend/apiSystem/manage.py" "${REPO_ROOT}/backend/manage.py"; do
    if [[ -f "${cand}" ]]; then manage_py="${cand}"; break; fi
  done
  if [[ -x "${venv_py}" && -n "${manage_py}" ]]; then
    if "${venv_py}" "${manage_py}" ensure_browser >/dev/null 2>&1; then
      record "browser" pass "ensure_browser 执行成功"
    else
      record "browser" fail "ensure_browser 执行失败"
    fi
  else
    record "browser" skip "缺少 ${venv_py} 或 manage.py，跳过"
  fi
else
  record "browser" skip "未指定 --check-browser，跳过"
fi

# ---------- 5. 输出 ----------
if [[ "${JSON}" == "1" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    for i in "${!NAMES[@]}"; do
      printf '%s\t%s\t%s\n' "${STATUSES[$i]}" "${NAMES[$i]}" "${DETAILS[$i]}"
    done | python3 -c 'import sys, json
checks = []
for line in sys.stdin:
    line = line.rstrip("\n")
    if not line:
        continue
    parts = line.split("\t")
    status = parts[0] if len(parts) > 0 else ""
    name = parts[1] if len(parts) > 1 else ""
    detail = "\t".join(parts[2:]) if len(parts) > 2 else ""
    checks.append({"name": name, "status": status, "detail": detail})
ok = all(c["status"] != "fail" for c in checks)
print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False))'
  else
    esc() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
    printf '{"ok": %s, "checks": [' "$([[ "${HAS_FAIL}" == "0" ]] && echo true || echo false)"
    first=1
    for i in "${!NAMES[@]}"; do
      [[ "${first}" == "1" ]] || printf ', '
      first=0
      printf '{"name": "%s", "status": "%s", "detail": "%s"}' "$(esc "${NAMES[$i]}")" "$(esc "${STATUSES[$i]}")" "$(esc "${DETAILS[$i]}")"
    done
    printf ']}\n'
  fi
else
  for i in "${!NAMES[@]}"; do
    case "${STATUSES[$i]}" in
      pass) echo "PASS: ${NAMES[$i]} — ${DETAILS[$i]}" ;;
      fail) echo "FAIL: ${NAMES[$i]} — ${DETAILS[$i]}" ;;
      skip) echo "SKIP: ${NAMES[$i]} — ${DETAILS[$i]}" ;;
      *)    echo "${STATUSES[$i]}: ${NAMES[$i]} — ${DETAILS[$i]}" ;;
    esac
  done
fi

if [[ "${HAS_FAIL}" != "0" ]]; then exit 1; fi
exit 0
