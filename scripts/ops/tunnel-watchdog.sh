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
set -u

PATH=/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin
UID_="$(id -u)"
LOG="${HOME}/Library/Logs/fachuan-tunnel-watchdog.log"
STATE="${HOME}/Library/Application Support/fachuan-tunnel-watchdog.fails"
READY_URL="${FACHUAN_TUNNEL_READY_URL:-http://127.0.0.1:20241/ready}"
LABEL="${FACHUAN_TUNNEL_LABEL:-com.user.cloudflared-fachuan}"
THRESHOLD="${FACHUAN_TUNNEL_FAIL_THRESHOLD:-2}"

# 平台守卫：本脚本全程 macOS 硬编码（PATH 里的 /opt/homebrew、~/Library/Logs 日志与
# 状态目录、/bin/launchctl kickstart）。在 Ubuntu 上照跑会静默失败（日志/状态写到不存在
# 的 ~/Library 路径、launchctl 不存在），所以先在这里明确报错退出 2，不做任何写操作。
# Ubuntu 侧请用 systemd timer + cloudflared service，不要复用本脚本。
[ "$(uname -s)" = "Darwin" ] || { echo "tunnel-watchdog 仅支持 macOS（launchd）；Ubuntu 请使用 systemd timer + cloudflared service" >&2; exit 2; }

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

# 走到这里说明隧道确实 0 连接：重启 cloudflared（launchd 立刻拉起，并重新解析边缘地址）
if /bin/launchctl kickstart -k "gui/${UID_}/${LABEL}" 2>>"${LOG}"; then
    log "已 kickstart ${LABEL}（连续失败 ${fails} 次）"
    echo 0 >"${STATE}"
else
    log "kickstart ${LABEL} 失败 —— 服务可能没装载，先跑 bash deploy/install.sh"
fi
