#!/usr/bin/env bash
# Ubuntu 宿主 PostgreSQL conf.d 候选片段；只打印，不读 .env、不连库、不安装。
# 连接盘点、pg_stat_statements 观测与回滚见 scripts/ops/systemd/README.md。
set -euo pipefail

RAM_MB=''
MAX_CONNECTIONS=''
WEB=''
BACKGROUND=''
RESERVE=''

die() { printf '[pg-tuning] 错误: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Ubuntu 宿主 PostgreSQL 调优预览（--print 与 --dry-run 等价，默认只打印）
  DB_NAME=test_fachuan_dev bash scripts/ops/pg_tuning_host.sh --print
  DB_NAME=test_fachuan_dev bash scripts/ops/pg_tuning_host.sh --dry-run --ram-mb 16384 --max-connections 100 \
    --web-connections 40 --background-connections 32 --reserve-connections 20

--ram-mb             可用总内存预算（MiB），默认 Linux /proc/meminfo 的 MemTotal
--max-connections    仅估算内存时默认按 300；核算连接预算时显式提供实值
下列三项与 --max-connections 一起提供，单位为连接数（不是进程数），合计须小于上限：
--web-connections    Web 各实例、各 worker 的峰值连接总和
--background-connections  默认队列、长任务池、MCP、Broker 等峰值总和
--reserve-connections     PG 保留槽、其它库、运维、发布重叠等预留

不读 .env、不连库、不写文件、不 reload/restart。参考 scripts/ops/systemd/README.md。
EOF
}

# 转为十进制后再参与算术；先限长，避免 Bash 按八进制解释或整数溢出。
number() {
  case "$2" in ''|*[!0-9]*|?????????*) die "$1 需要最多 8 位的十进制整数" ;; esac
  printf '%d' "$(( 10#$2 ))"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --print|--dry-run) shift; continue ;;
    -h|--help) usage; exit 0 ;;
    --*=*) option="${1%%=*}"; value="${1#*=}"; shift ;;
    --*)
      [ $# -ge 2 ] || die "$1 缺少数值（用法见 --help）"
      option="$1"; value="$2"; shift 2 ;;
    *) die '未知参数（用法见 --help）' ;;
  esac
  value="$(number "${option}" "${value}")"
  case "${option}" in
    --ram-mb) RAM_MB="${value}" ;;
    --max-connections) MAX_CONNECTIONS="${value}" ;;
    --web-connections) WEB="${value}" ;;
    --background-connections) BACKGROUND="${value}" ;;
    --reserve-connections) RESERVE="${value}" ;;
    *) die '未知参数（用法见 --help）' ;;
  esac
done

if [ -z "${RAM_MB}" ]; then
  [ -r /proc/meminfo ] || die '读不到 /proc/meminfo，请用 --ram-mb 指定内存预算'
  RAM_MB="$(awk '/^MemTotal:/ {printf "%d", $2 / 1024; exit}' /proc/meminfo)"
fi
# 默认 8kB 块，effective_cache_size 最多 2^31-1 块。
(( RAM_MB >= 1024 && RAM_MB <= 33554431 )) || die '--ram-mb 超出预览范围（1024..33554431）'
if [ -z "${MAX_CONNECTIONS}" ]; then
  [ -z "${WEB}${BACKGROUND}${RESERVE}" ] || die '核算连接预算时需显式指定 --max-connections'
  MAX_CONNECTIONS=300  # 仅沿用 Docker 片段作内存压力情景，不代表宿主实值
fi
(( MAX_CONNECTIONS >= 1 && MAX_CONNECTIONS <= 262143 )) || die '--max-connections 超出范围（1..262143）'

BUDGET='未核算；请按 Web + 后台 + 预留分项输入峰值（见 --help）'
if [ -n "${WEB}${BACKGROUND}${RESERVE}" ]; then
  [ -n "${WEB}" ] && [ -n "${BACKGROUND}" ] && [ -n "${RESERVE}" ] || die '连接预算需同时指定 Web、后台、预留三项'
  (( RESERVE > 0 )) || die '请为 PG 保留槽和运维留出连接'
  FREE=$(( MAX_CONNECTIONS - WEB - BACKGROUND - RESERVE ))
  (( FREE > 0 )) || die "Web ${WEB} + 后台 ${BACKGROUND} + 预留 ${RESERVE} 已达或超过 ${MAX_CONNECTIONS}，先降并发再复核"
  BUDGET="Web ${WEB} + 后台 ${BACKGROUND} + 预留 ${RESERVE}，剩余 ${FREE}"
fi

# 用 1/4 内存模拟每连接同时一个 hash 节点、hash_mem_multiplier=2；
# 若连 PG 的 64kB 下限都容不下，不输出误导性的半份配置。
WORK_KB=$(( RAM_MB * 1024 / (4 * MAX_CONNECTIONS * 2) ))
(( WORK_KB >= 64 )) || die '连接情景下 work_mem 不足 64kB，请降低并发或重新核算内存'
(( WORK_KB <= 16384 )) || WORK_KB=16384
MAINTENANCE_MB=$(( RAM_MB / 64 ))
(( MAINTENANCE_MB <= 512 )) || MAINTENANCE_MB=512
AUTOVACUUM_MB=$(( RAM_MB / 128 ))
(( AUTOVACUUM_MB <= 128 )) || AUTOVACUUM_MB=128

fmt_mem() {
  local mb="$1"
  if [ $(( mb % 1024 )) -eq 0 ]; then
    printf '%sGB' "$(( mb / 1024 ))"
  else
    printf '%sMB' "${mb}"
  fi
}

cat <<EOF
# scripts/ops/pg_tuning_host.sh 只读预览；不要覆盖主配置或直接 tee 到系统目录。
# RAM 预算 ${RAM_MB}MiB（有容器/服务限额时请显式给 --ram-mb）。
# max_connections = ${MAX_CONNECTIONS} 仅为估算情景，不自动修改；连接预算：${BUDGET}
# shared_buffers、wal_buffers、max_connections、shared_preload_libraries 改动需计划重启，reload 不生效。
# 观测 pg_stat_statements、核验 pending_restart 和回滚见 scripts/ops/systemd/README.md。

shared_buffers = $(fmt_mem "$(( RAM_MB / 8 ))")
# 仅规划器估计，不预分配
effective_cache_size = $(fmt_mem "$(( RAM_MB / 2 ))")
# 每节点；按每连接一个 hash 节点 × 2 估算，多节点/并行 worker 可超出预算
work_mem = ${WORK_KB}kB
# 每个并发维护操作 / 每个 autovacuum worker，分开限制
maintenance_work_mem = $(fmt_mem "${MAINTENANCE_MB}")
autovacuum_work_mem = $(fmt_mem "${AUTOVACUUM_MB}")
wal_buffers = -1
checkpoint_completion_target = 0.9
# 仅在目标 SSD 实测后考虑：
# random_page_cost = 1.1
# effective_io_concurrency = 200
EOF
