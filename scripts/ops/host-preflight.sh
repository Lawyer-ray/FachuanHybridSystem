#!/usr/bin/env bash
#
# Ubuntu 生产宿主「只读体检」：把几个会静默拖慢 PG / 长连接服务的宿主参数打出来，
# 与推荐值并排对比。**只读**：不改 sysctl、不调 sudo、不写任何文件。
#
# 为什么要有它：这四个值默认值都偏保守或偏激进（swappiness=60、somaxconn=4096、
# ulimit -n=1024、THP=always），出问题时症状是「偶发慢/偶发 502/large file 打不开」，
# 没有任何报错指向它们，排查时很容易往应用层找。
#
# 用法：
#   bash scripts/ops/host-preflight.sh
#
# 输出里的 [adjust] 表示当前值与建议不一致；脚本只打印对应的 sysctl.conf / limits.conf
# 建议行，要不要改、怎么改由你决定（改完记得按需 reload/重启）。
# 退出码恒为 0（这是体检报告，不是门禁）；读不到的项显示 [?] 不算失败。

set -euo pipefail

ADJUST_COUNT=0

# 读一个内核参数的当前值，读不到就 '?'
read_proc() {
  local path="$1"
  if [ -r "${path}" ]; then
    cat "${path}"
  else
    printf '?'
  fi
}

# THP 的 enabled 文件形如 "always [madvise] never"，中括号里是生效值
read_thp() {
  local raw
  raw="$(read_proc /sys/kernel/mm/transparent_hugepage/enabled)"
  if [ "${raw}" = "?" ]; then
    printf '?'
    return 0
  fi
  printf '%s' "${raw}" | sed -e 's/.*\[\([^]]*\)\].*/\1/'
}

# 单行报告：状态标记 + 名称 + 当前值 + 建议
report() {
  local status="$1" name="$2" current="$3" advice="$4"
  printf '%-8s %-24s = %-16s %s\n' "[${status}]" "${name}" "${current}" "${advice}"
}

is_uint() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) return 0 ;;
  esac
}

# ── swappiness ───────────────────────────────────────────────
# PG 用共享内存做缓冲池，swap 出去再换回来是磁盘级抖动；建议压到 1（OOM 时仍可兜底）
SWAPPINESS="$(read_proc /proc/sys/vm/swappiness)"
if is_uint "${SWAPPINESS}" && [ "${SWAPPINESS}" -le 10 ]; then
  report ok "vm.swappiness" "${SWAPPINESS}" "建议 1（当前已可接受）"
elif is_uint "${SWAPPINESS}"; then
  report adjust "vm.swappiness" "${SWAPPINESS}" "建议 1（>10 时 PG 共享缓冲可能被换到 swap）"
  ADJUST_COUNT=$(( ADJUST_COUNT + 1 ))
else
  report "?" "vm.swappiness" "${SWAPPINESS}" "读不到（非 Linux？）"
fi

# ── Transparent Huge Pages ───────────────────────────────────
# always 会在 PG 里造成不可控的延迟抖动；madvise 是官方推荐值
THP="$(read_thp)"
case "${THP}" in
  madvise|never)
    report ok "THP enabled" "${THP}" "建议 madvise（PG 官方口径）"
    ;;
  always)
    report adjust "THP enabled" "${THP}" "建议 madvise（always 会给 PG 带来延迟抖动）"
    ADJUST_COUNT=$(( ADJUST_COUNT + 1 ))
    ;;
  *)
    report "?" "THP enabled" "${THP}" "读不到（非 Linux？）"
    ;;
esac

# ── listen backlog ───────────────────────────────────────────
# nginx / uvicorn 的 listen backlog 上限；默认 4096 对常驻 API 服务够用，低于 1024 就该抬
SOMAXCONN="$(read_proc /proc/sys/net/core/somaxconn)"
if is_uint "${SOMAXCONN}" && [ "${SOMAXCONN}" -ge 1024 ]; then
  report ok "net.core.somaxconn" "${SOMAXCONN}" "建议 ≥ 1024"
elif is_uint "${SOMAXCONN}"; then
  report adjust "net.core.somaxconn" "${SOMAXCONN}" "建议 ≥ 1024（nginx/uvicorn 的 listen backlog 上限）"
  ADJUST_COUNT=$(( ADJUST_COUNT + 1 ))
else
  report "?" "net.core.somaxconn" "${SOMAXCONN}" "读不到"
fi

# ── 文件描述符上限 ───────────────────────────────────────────
# 长连接（SSE/WebSocket）+ 每个 agent 一个子进程都要 fd；unit 已设 LimitNOFILE=65536，
# 手工前台跑（make fachuan）时吃的是 shell 的 ulimit，默认 1024 不够
NOFILE_SOFT="$(ulimit -Sn 2>/dev/null || echo '?')"
NOFILE_HARD="$(ulimit -Hn 2>/dev/null || echo '?')"
if is_uint "${NOFILE_SOFT}" && [ "${NOFILE_SOFT}" -ge 65536 ]; then
  report ok "ulimit -n" "${NOFILE_SOFT}(soft)/${NOFILE_HARD}(hard)" "建议 soft ≥ 65536"
elif is_uint "${NOFILE_SOFT}"; then
  report adjust "ulimit -n" "${NOFILE_SOFT}(soft)/${NOFILE_HARD}(hard)" \
    "建议 soft ≥ 65536（systemd 已设 LimitNOFILE=65536；前台手工跑需 ulimit -n 65536）"
  ADJUST_COUNT=$(( ADJUST_COUNT + 1 ))
else
  report "?" "ulimit -n" "${NOFILE_SOFT}/${NOFILE_HARD}" "读不到"
fi

# ── CPU 与内存（只报告，没有对错）──────────────────────────
# worker 数不是纯按核数定：uvicorn workers + qcluster workers 直接乘进 PG 连接预算，
# 定之前先看 INSTALL.md §3.7 的连接预算公式
NCORES="$(nproc 2>/dev/null || echo '?')"
report info "nproc" "${NCORES}" "worker 数按核数 + PG 连接预算一起定（INSTALL.md §3.7）"

if command -v free >/dev/null 2>&1; then
  # 按行号取（第 2 行内存、第 3 行 swap），不匹配标签文字 —— 标签会随 LANG 变中文
  FREE_LINE="$(free -m | awk 'NR==2 {printf "total %sMB available %sMB ", $2, $7} NR==3 {printf "swap %sMB", $2}' || true)"
  report info "free -m" "${FREE_LINE}" "PG 调优片段按总内存推算：bash scripts/ops/pg_tuning_host.sh --print"
else
  report "?" "free -m" "?" "未找到 free 命令"
fi

# ── 汇总 ─────────────────────────────────────────────────────
printf '\n'
if [ "${ADJUST_COUNT}" -eq 0 ]; then
  printf '体检通过：没有需要调的高风险项。\n'
else
  printf '%s 项建议调整（本脚本只打印，不会替你改）。参考做法：\n' "${ADJUST_COUNT}"
  printf '  # /etc/sysctl.d/99-fachuan.conf 里追加，再 sudo sysctl --system\n'
  printf '  vm.swappiness = 1\n'
  printf '  net.core.somaxconn = 4096\n'
  printf '  # THP：按发行版写 grub（transparent_hugepage=madvise）或\n'
  printf '  #   echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/enabled\n'
  printf '  # ulimit -n：持久化写 /etc/security/limits.conf，或依赖 unit 的 LimitNOFILE=65536\n'
fi
