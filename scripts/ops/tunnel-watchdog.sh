#!/bin/sh
# Cloudflare Tunnel（fachuan）看门狗 —— 公网入口（app/mac/orca.xlaw.top）与法院短信
# 转发链路都压在这条隧道上，它一旦掉线，Cloudflare 对**所有** hostname 一律返回
# Error 1033，手机端短信转发器只会看到"转发失败"，没有任何告警。
#
# 为什么需要它（2026-12-01 真实故障，详见 docs/10-运维/家庭网络-OpenWrt-iStoreOS.md 11.8）：
#   本机装着 CorpLink（飞连）企业零信任客户端：它占着默认路由（utun4）并用 fake-ip
#   段 198.18.0.0/15 回答**所有**域名的解析结果。cloudflared 启动时把
#   `region1/region2.v2.argotunnel.com` 解析成 198.18.x 并长期缓存；企业网关一旦重连
#   或刷新策略，fake-ip 映射表就变了，老进程手里的地址成为死地址，日志刷
#   `ERR TLS handshake with edge error: EOF` + `there are no free edge addresses left
#   to resolve to`，然后**永久**每 5 分钟空转重试（不会自己重新解析），隧道 0 连接
#   → 全站 Error 1033。实测同一份配置新起一个 cloudflared 进程 3 秒内就注册成功，
#   所以可靠的自愈手段就是"检测到 0 连接就 kickstart 进程"。
#
# 判据用本地 metrics `/ready`（cloudflared 自带，默认 localhost:20241）：
#   有 ≥1 条注册连接时 200，0 连接时 503/无响应。比 `tunnel info`（每次打
#   Cloudflare API、要凭据、还过代理）快且稳，也不需要出网。
#
# 连续失败阈值默认 2（≈2 分钟）再动手，避免正常抖动时反复踢进程。
#
# 平台支持：macOS（launchd kickstart）/ Linux（systemctl try-restart cloudflared，
# 由 scripts/ops/systemd/fachuan-tunnel-watchdog.timer 每 60 秒触发）。
set -u

PATH=/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin
UID_="$(id -u)"
READY_URL="${FACHUAN_TUNNEL_READY_URL:-http://127.0.0.1:20241/ready}"
LABEL="${FACHUAN_TUNNEL_LABEL:-com.user.cloudflared-fachuan}"
# Linux 侧被看管的 systemd 服务名（`systemctl try-restart cloudflared`）
TUNNEL_UNIT="cloudflared"
THRESHOLD="${FACHUAN_TUNNEL_FAIL_THRESHOLD:-2}"

# 平台分支：
#   macOS —— launchd 拉起（`launchctl kickstart -k gui/<uid>/<label>`），日志与失败计数放
#            ~/Library/Logs 与 ~/Library/Application Support（原行为，未改）；
#   Linux —— systemd 拉起（`systemctl try-restart cloudflared`），日志与失败计数放
#            ${XDG_STATE_HOME:-$HOME/.local/state}/fachuan（由 fachuan-tunnel-watchdog.timer 触发）。
# 判据、阈值、/ready 探测逻辑两侧完全一致，只有"怎么重启"和"状态写哪里"不同。
if [ "$(uname -s)" = "Darwin" ]; then
    PLATFORM="darwin"
    LOG="${HOME}/Library/Logs/fachuan-tunnel-watchdog.log"
    STATE="${HOME}/Library/Application Support/fachuan-tunnel-watchdog.fails"
else
    # 平台守卫：非 macOS 必须有 systemd（systemctl），否则本脚本无事可做——
    # 早退 2 且不做任何写操作，避免在非 systemd 环境里静默攒失败计数。
    command -v systemctl >/dev/null 2>&1 || {
        echo "tunnel-watchdog 需要 macOS（launchd）或带 systemd 的 Linux；未找到 systemctl" >&2
        exit 2
    }
    PLATFORM="systemd"
    STATE_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/fachuan"
    mkdir -p "${STATE_DIR}" || exit 2
    LOG="${STATE_DIR}/tunnel-watchdog.log"
    STATE="${STATE_DIR}/tunnel-watchdog.fails"
fi

log() { echo "$(/bin/date '+%F %T') $*" >>"${LOG}"; }

fails=0
if [ -r "${STATE}" ]; then
    fails="$(/bin/cat "${STATE}" 2>/dev/null || echo 0)"
fi
case "${fails}" in '' | *[!0-9]*) fails=0 ;; esac

if /usr/bin/curl -fsS --max-time 8 -o /dev/null "${READY_URL}"; then
    if [ "${fails}" -ne 0 ]; then
        log "隧道恢复（/ready 200），清零失败计数（原 ${fails}）"
    fi
    echo 0 >"${STATE}"
    exit 0
fi

fails=$((fails + 1))
echo "${fails}" >"${STATE}"
log "隧道 /ready 失败：连续 ${fails} 次（阈值 ${THRESHOLD}），url=${READY_URL}"

if [ "${fails}" -lt "${THRESHOLD}" ]; then
    exit 0
fi

# 走到这里说明隧道确实 0 连接：重启 cloudflared（立刻拉起，并重新解析边缘地址）
if [ "${PLATFORM}" = "darwin" ]; then
    if /bin/launchctl kickstart -k "gui/${UID_}/${LABEL}" 2>>"${LOG}"; then
        log "已 kickstart ${LABEL}（连续失败 ${fails} 次）"
        echo 0 >"${STATE}"
    else
        log "kickstart ${LABEL} 失败 —— 服务可能没装载，先跑 bash deploy/install.sh"
    fi
else
    # try-restart：只在 cloudflared 已处于 active 时重启，不会把被运维主动停掉的服务拉起来
    if systemctl try-restart "${TUNNEL_UNIT}" 2>>"${LOG}"; then
        log "已 systemctl try-restart ${TUNNEL_UNIT}（连续失败 ${fails} 次）"
        echo 0 >"${STATE}"
    else
        log "systemctl try-restart ${TUNNEL_UNIT} 失败 —— 服务可能不存在/未运行，检查 systemctl status ${TUNNEL_UNIT}"
    fi
fi
