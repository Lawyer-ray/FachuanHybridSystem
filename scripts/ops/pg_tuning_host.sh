#!/usr/bin/env bash
#
# Ubuntu 宿主 PostgreSQL 调优片段生成器 —— **只读**：不写文件、不 sudo、不 reload。
#
# 为什么要有这个脚本：backend/config/postgres/custom.conf 在 Docker compose 里是整份
# postgresql.conf，而宿主装的 PG **不能**整份替换（会把 listen_addresses / data_directory
# 一起顶掉），只能把想要的行抄进 /etc/postgresql/<ver>/main/conf.d/fachuan.conf。
# 手抄的风险是把 custom.conf 注释里那套 60GB 宿主的推荐值搬到 16GB 开发机上
# （shared_buffers=8GB 直接把内存吃光）。本脚本按 /proc/meminfo 推算并只打印片段。
#
# 用法：
#   bash scripts/ops/pg_tuning_host.sh --print                    # 按本机内存推算
#   bash scripts/ops/pg_tuning_host.sh --print | sudo tee /etc/postgresql/18/main/conf.d/fachuan.conf
#   sudo systemctl reload postgresql                              # tee 之后自己 reload
#   bash scripts/ops/pg_tuning_host.sh --print --ram-mb 16384     # 按指定内存预演（换机器前）
#
# 输出是完整可用的 conf.d 片段（含注释），不要整份替换 postgresql.conf。
# 退出码：0 成功；1 参数错误或读不到内存信息。

set -euo pipefail

RAM_MB=""

die() { printf '[pg-tuning] 错误: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Ubuntu 宿主 PostgreSQL 调优片段生成器（只读：不写文件、不 sudo）

用法：
  bash scripts/ops/pg_tuning_host.sh --print                  # 按本机 /proc/meminfo 推算并打印片段
  bash scripts/ops/pg_tuning_host.sh --print --ram-mb 16384   # 覆盖内存（MB），换机器前预演
  bash scripts/ops/pg_tuning_host.sh --help

输出：
  可直接 tee 到 /etc/postgresql/<ver>/main/conf.d/fachuan.conf 的配置片段
  （shared_buffers≈RAM/8、effective_cache_size≈RAM/2、work_mem=16MB、
    maintenance_work_mem=1GB、max_connections=300、wal_buffers=16MB、
    checkpoint_completion_target=0.9、random_page_cost=1.1、effective_io_concurrency=200）

它不会做的事：不创建目录、不改 postgresql.conf、不调 sudo、不 reload/restart PostgreSQL。
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --print)
      # 唯一模式就是「打印」；显式 --print 只是让命令行自解释，不改变行为
      shift
      ;;
    --ram-mb)
      [ $# -ge 2 ] || die "--ram-mb 需要一个大整数（单位 MB）"
      RAM_MB="$2"
      shift 2
      ;;
    --ram-mb=*)
      RAM_MB="${1#--ram-mb=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "未知参数 '$1'（用法见 --help）"
      ;;
  esac
done

# ── 内存总量（MB）────────────────────────────────────────────
detect_ram_mb() {
  [ -r /proc/meminfo ] || die "读不到 /proc/meminfo；本脚本面向 Linux 宿主，请用 --ram-mb 显式指定"
  awk '/^MemTotal:/ {printf "%d", $2 / 1024}' /proc/meminfo
}

if [ -z "${RAM_MB}" ]; then
  RAM_MB="$(detect_ram_mb)"
fi

case "${RAM_MB}" in
  ''|*[!0-9]*) die "--ram-mb 必须是正整数（单位 MB），收到 '${RAM_MB}'" ;;
esac
[ "${RAM_MB}" -ge 1024 ] || die "内存 ${RAM_MB}MB 太小（至少 1024MB）；PG 调优片段对开发机没意义时请手工调"

# ── 推算 ─────────────────────────────────────────────────────
# 通用经验值：shared_buffers ≈ 内存的 1/8（PG 官方建议区间 1/4 以内，1/8 留够给 OS page cache），
# effective_cache_size ≈ 内存的 1/2（只是给规划器的估计值，不真占内存）。
SHARED_BUFFERS_MB=$(( RAM_MB / 8 ))
[ "${SHARED_BUFFERS_MB}" -ge 128 ] || SHARED_BUFFERS_MB=128
EFFECTIVE_CACHE_MB=$(( RAM_MB / 2 ))
[ "${EFFECTIVE_CACHE_MB}" -ge 512 ] || EFFECTIVE_CACHE_MB=512

# PG 接受 128MB / 8GB 这类整数单位写法；能被 1024 整除时用 GB 更可读
fmt_mem() {
  local mb="$1"
  if [ $(( mb % 1024 )) -eq 0 ]; then
    printf '%sGB' "$(( mb / 1024 ))"
  else
    printf '%sMB' "${mb}"
  fi
}

SHARED_BUFFERS="$(fmt_mem "${SHARED_BUFFERS_MB}")"
EFFECTIVE_CACHE_SIZE="$(fmt_mem "${EFFECTIVE_CACHE_MB}")"
CORES="$(nproc 2>/dev/null || echo '?')"
OVERCOMMIT="$(cat /proc/sys/vm/overcommit_memory 2>/dev/null || echo '?')"

printf '%s\n' \
  "# 由 scripts/ops/pg_tuning_host.sh --print 生成（只打印，未自动安装）" \
  "# 宿主：RAM ${RAM_MB}MB / ${CORES} 核；overcommit_memory=${OVERCOMMIT}" \
  "# 安装：bash scripts/ops/pg_tuning_host.sh --print | \\" \
  "#         sudo tee /etc/postgresql/18/main/conf.d/fachuan.conf && sudo systemctl reload postgresql" \
  "# 注意这是 conf.d 片段，不要整份替换 /etc/postgresql/<ver>/main/postgresql.conf" \
  "# （宿主主配置已有 listen_addresses / data_directory 等，整份顶掉服务起不来）" \
  "" \
  "# 连接数上限：按「(web workers + qcluster workers) x 每 worker 线程/连接上限」核算，" \
  "# 三处（本文件 / WEB_CONCURRENCY / DJANGO_Q_WORKERS）调大任何一个都要回来对账。" \
  "# 默认 300 是给「uvicorn 4 + qcluster 4」这类中小规模留的余量。" \
  "max_connections = 300" \
  "" \
  "# 共享缓冲：内存的 1/8；再大也不会更快（超出会被 OS page cache 抵掉且挤压其它进程）" \
  "shared_buffers = ${SHARED_BUFFERS}" \
  "# 给查询规划器的估计值（不真占内存）：内存的 1/2" \
  "effective_cache_size = ${EFFECTIVE_CACHE_SIZE}" \
  "# 每个排序/哈希节点可用内存上限；并发节点多时实际用量要乘节点数与连接数，别盲目调大" \
  "work_mem = 16MB" \
  "# VACUUM / CREATE INDEX 用，一次一个进程" \
  "maintenance_work_mem = 1GB" \
  "# 写缓冲：shared_buffers 的 3% 量级" \
  "wal_buffers = 16MB" \
  "# 把检查点摊开写，避免集中刷盘的周期性卡顿（0.9 = PG 默认上限）" \
  "checkpoint_completion_target = 0.9" \
  "# SSD 随机读接近顺序读（默认 4.0 是给机械盘留的），1.1 让规划器敢走索引" \
  "random_page_cost = 1.1" \
  "# SSD 并发 IO 能力（默认 1 等于假设磁盘是机械盘）；NVMe 可到 200" \
  "effective_io_concurrency = 200"
