#!/usr/bin/env bash
# 法穿 Android 手机 + 平板双真机并发联调 CLI
# 用法：./native/android/scripts/dev-device.sh <subcommand> [args...]
#
# 子命令：
#   list                              列出已连接设备，自动识别 phone / tablet 角色与 dp 尺寸
#   reverse [phone|tablet|all|<id>]   同时打通 adb reverse tcp:8002 与 tcp:5090
#   deploy  [phone|tablet|all|<id>]   单次 assembleDebug 并行安装 + 拉起 App（--no-build 跳过编译）
#   mirror                            启动双窗 scrcpy（手机左窗、平板右窗，保持亮屏）
#   wifi    [target] --enable-wireless [--lan] 显式确认后开启无线 ADB（tcpip 5555，默认拒绝执行，C-23）
#   cmd     <target> <cmd> [k=v ...]  向指定设备/双机同步发 Debug 广播指令并打印同步 JSON 回执
#                                      含空格的文本请加引号：cmd all share text='a b c'
#                                       set_env 用法：set_env preset=local | set_env preset=lan host=<ip> |
#                                       set_env api=<apiBaseUrl> web=<webBaseUrl>（api/web 必须成对；只传 127.0.0.1 的 api 会自动补本机 web）
#   tap     <target> <id-or-text>     进程内 Compose 语义树毫秒级点击（未命中时自动回退 uiautomator）
#   tree    [target]                  进程内毫秒级导出当前可见 Compose UiTestTags 树 JSON
#   cdp     [target] --allow-cdp      显式确认后转发双机 WebView DevTools 端口（phone:9222 / tablet:9223，C-23）
#   webprobe [target]                 同步获取双机 WebView 真实视口（不清空 logcat，无 sleep 盲等）
#   record  <target> [secs] [label]   真机录屏拉回 tmp/android-shots/（可选 --frames 抽帧）
#   jank    [target] [reset]          输出/重置实时状态分桶掉帧 + gfxinfo P50/P90/P95/P99
#   rotate  <target> port|land|auto   控制真机横竖屏切换（平板双栏回归神器）
#   shot    [target] [label]          双机同步截屏 + UI 树 dump 到 tmp/android-shots/
#   dump    [target]                  同步获取双机脱敏 STATE_DUMP JSON（不清空 logcat）
#   logcat  <target>                  按包名 + FachuanDebug 实时过滤日志
#   maestro [target] [flow.yaml]      运行 native/android/maestro/ 回归流

set -euo pipefail

PKG="${FACHUAN_PKG:-top.xlaw.fachuan.debug}"
MAIN_ACTIVITY="${PKG}/top.xlaw.fachuan.MainActivity"
DEBUG_ACTION="${PKG}.DEBUG"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${ANDROID_DIR}/../.." && pwd)"
APK_PATH="${ANDROID_DIR}/app/build/outputs/apk/debug/app-debug.apk"
SHOT_DIR="${REPO_ROOT}/tmp/android-shots"

ADB="${ADB:-$(command -v adb || echo "${ANDROID_HOME:-$HOME/Library/Android/sdk}/platform-tools/adb")}"
if [[ ! -x "${ADB}" ]]; then
    echo "错误：未找到 adb，请确认已配置 ANDROID_HOME 或将 platform-tools 加入 PATH" >&2
    exit 1
fi

# ── 设备发现与角色识别（smallestWidth >= 600dp → tablet，否则 phone） ──
list_serials() {
    "${ADB}" devices | awk 'NR>1 && $2=="device" {print $1}'
}

device_smallest_dp() {
    local serial="$1"
    local size density w h min_px
    size=$("${ADB}" -s "${serial}" shell wm size </dev/null 2>/dev/null | grep -oE '[0-9]+x[0-9]+' | tail -n 1 || true)
    density=$("${ADB}" -s "${serial}" shell wm density </dev/null 2>/dev/null | grep -oE '[0-9]+' | tail -n 1 || true)
    if [[ -z "${size}" || -z "${density}" || "${density}" -eq 0 ]]; then
        echo 0
        return
    fi
    w="${size%x*}"
    h="${size#*x}"
    min_px=$(( w < h ? w : h ))
    echo $(( min_px * 160 / density ))
}

device_role() {
    local serial="$1"
    local sw
    sw=$(device_smallest_dp "${serial}")
    if [[ "${sw}" -ge 600 ]]; then
        echo "tablet"
    else
        echo "phone"
    fi
}

device_model() {
    local serial="$1"
    "${ADB}" -s "${serial}" shell getprop ro.product.model </dev/null 2>/dev/null | tr -d '\r'
}

resolve_targets() {
    local target="${1:-all}"
    local serials
    serials=$(list_serials)
    if [[ -z "${serials}" ]]; then
        echo "错误：未检测到已连接的 Android 真机/模拟器（adb devices 为空）" >&2
        exit 1
    fi
    case "${target}" in
        all)
            echo "${serials}"
            ;;
        phone|tablet)
            local matched="" s
            for s in ${serials}; do
                if [[ "$(device_role "${s}")" == "${target}" ]]; then
                    matched+="${s}"$'\n'
                fi
            done
            matched="$(echo -n "${matched}" | sed '/^$/d')"
            if [[ -z "${matched}" ]]; then
                echo "错误：未找到角色为 '${target}' 的设备，请先运行 list 查看" >&2
                exit 1
            fi
            echo "${matched}"
            ;;
        *)
            if echo "${serials}" | grep -qx "${target}"; then
                echo "${target}"
            else
                echo "错误：设备 '${target}' 未连接" >&2
                exit 1
            fi
            ;;
    esac
}

# 读取应用私有目录中的调试指令授权 token（绝不打印到 stdout）
# 安全审计 C-02：除只读白名单外，所有 Debug 广播与 fachuan-debug:// 深链指令均需携带该 token。
fetch_debug_token() {
    local serial="$1"
    "${ADB}" -s "${serial}" shell run-as "${PKG}" cat files/fachuan_debug_token </dev/null 2>/dev/null | tr -d '\r\n' || true
}

# 将单个参数转义为设备端 shell 可安全解析的 POSIX 单引号字面量（内部单引号写成 '\''）。
shell_quote() {
    local sq="'"
    local quoted="'"
    local rest="$1"
    while [[ "${rest}" == *"${sq}"* ]]; do
        quoted+="${rest%%"${sq}"*}${sq}\\${sq}${sq}"
        rest="${rest#*"${sq}"}"
    done
    quoted+="${rest}'"
    printf '%s' "${quoted}"
}

# 向单台设备同步发送 Ordered Broadcast 并解包 resultData（纯 JSON）
# 自动从设备私有目录读取 token 并作为 --es token 附带，保持 `cmd` / `tap` / `dump` 等全部子命令兼容。
broadcast_sync() {
    local serial="$1"
    local subcmd="$2"
    shift 2
    local extras=(--es cmd "${subcmd}")
    local tok
    tok=$(fetch_debug_token "${serial}")
    if [[ -n "${tok}" ]]; then
        extras+=(--es token "${tok}")
    fi
    if [[ $# -gt 0 ]]; then
        extras+=("$@")
    fi
    # N-R8-03：adb shell 会把所有参数用空格拼成一条设备端命令行再由设备 shell 解析，
    # 未转义的空格/引号/& 会被拆词或展开（如 text="a b c" 只留首词）。逐项用 POSIX 单引号转义，
    # 整条命令作为单个字符串交给 adb shell。
    local quoted="am broadcast -a $(shell_quote "${DEBUG_ACTION}") -p $(shell_quote "${PKG}")"
    local e
    for e in "${extras[@]}"; do
        quoted+=" $(shell_quote "${e}")"
    done
    local raw
    raw=$("${ADB}" -s "${serial}" shell "${quoted}" </dev/null 2>&1 || true)
    python3 - "${raw}" <<'PY'
import re, sys
raw = sys.argv[1]
m = re.search(r'data="(.*)"\s*$', raw, re.DOTALL)
if m:
    print(m.group(1))
    sys.exit(0)
sys.exit(1)
PY
}

cmd_list() {
    local serials
    serials=$(list_serials)
    if [[ -z "${serials}" ]]; then
        echo "（当前无已连接 Android 设备）"
        return 0
    fi
    printf "%-18s %-8s %-16s %-10s %-10s %s\n" "SERIAL" "ROLE" "MODEL" "SW_DP" "API" "WEBVIEW"
    local s
    for s in ${serials}; do
        local role model sw api wv
        role=$(device_role "${s}")
        model=$(device_model "${s}")
        sw=$(device_smallest_dp "${s}")
        api=$("${ADB}" -s "${s}" shell getprop ro.build.version.sdk </dev/null 2>/dev/null | tr -d '\r')
        wv=$("${ADB}" -s "${s}" shell dumpsys webviewupdate </dev/null 2>/dev/null | grep -m1 'Current WebView package' | sed -E 's/.*\(([^)]+)\).*/\1/' | tr -d '\r' || true)
        printf "%-18s %-8s %-16s %-10s %-10s %s\n" "${s}" "${role}" "${model}" "${sw}dp" "${api}" "${wv:-unknown}"
    done
}

cmd_reverse() {
    local target="${1:-all}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        "${ADB}" -s "${s}" reverse tcp:8002 tcp:8002 </dev/null >/dev/null
        "${ADB}" -s "${s}" reverse tcp:5090 tcp:5090 </dev/null >/dev/null
        echo "[${s} ($(device_role "${s}"))] adb reverse 8002 & 5090 已就绪"
    done
}

cmd_deploy() {
    local target="all"
    local do_build=1
    for arg in "$@"; do
        case "${arg}" in
            --no-build) do_build=0 ;;
            *) target="${arg}" ;;
        esac
    done

    local serials
    serials=$(resolve_targets "${target}")

    if [[ "${do_build}" -eq 1 ]]; then
        echo "==> 编译 Debug APK (:app:assembleDebug)..."
        if [[ "$(uname)" == "Darwin" ]] && /usr/libexec/java_home -v 17 >/dev/null 2>&1; then
            export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
        fi
        (cd "${ANDROID_DIR}" && ./gradlew :app:assembleDebug)
    fi

    if [[ ! -f "${APK_PATH}" ]]; then
        echo "错误：APK 不存在：${APK_PATH}" >&2
        exit 1
    fi

    local pids=() s
    for s in ${serials}; do
        (
            role=$(device_role "${s}")
            "${ADB}" -s "${s}" reverse tcp:8002 tcp:8002 </dev/null >/dev/null 2>&1 || true
            "${ADB}" -s "${s}" reverse tcp:5090 tcp:5090 </dev/null >/dev/null 2>&1 || true
            echo "==> [${s} (${role})] 安装并启动 (${PKG})..."
            "${ADB}" -s "${s}" install -r -d "${APK_PATH}" </dev/null >/dev/null
            "${ADB}" -s "${s}" shell am start -n "${MAIN_ACTIVITY}" </dev/null >/dev/null
            echo "[OK] [${s} (${role})] 已启动 ${PKG}"
        ) &
        pids+=($!)
    done

    local failed=0
    for pid in "${pids[@]}"; do
        wait "${pid}" || failed=1
    done
    return "${failed}"
}

cmd_mirror() {
    if ! command -v scrcpy >/dev/null 2>&1; then
        echo "未安装 scrcpy。macOS 可运行：brew install scrcpy" >&2
        exit 1
    fi
    local serials x_offset=40 s
    serials=$(resolve_targets "all")
    for s in ${serials}; do
        local role model max_size
        role=$(device_role "${s}")
        model=$(device_model "${s}")
        max_size=$([[ "${role}" == "tablet" ]] && echo 1280 || echo 960)
        echo "启动 scrcpy: [${role}] ${model} (${s}) @ x=${x_offset}"
        scrcpy -s "${s}" \
            --window-title "法穿 [${role}] ${model}" \
            --window-x "${x_offset}" --window-y 60 \
            --max-size "${max_size}" \
            --stay-awake \
            --turn-screen-off=false \
            >/dev/null 2>&1 &
        x_offset=$(( x_offset + 520 ))
    done
    echo "双窗投屏已在后台启动（关闭窗口即可退出）。"
}

host_lan_ip() {
    if [[ "$(uname)" == "Darwin" ]]; then
        ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true
    else
        hostname -I 2>/dev/null | awk '{print $1}' || true
    fi
}

cmd_wifi() {
    local target="all"
    local apply_lan=0
    local opt_in=0
    local disable_wireless=0
    for arg in "$@"; do
        case "${arg}" in
            --lan) apply_lan=1 ;;
            --enable-wireless) opt_in=1 ;;
            --disable-wireless) disable_wireless=1 ;;
            *) target="${arg}" ;;
        esac
    done
    # 安全审计 C-23：tcpip 5555 会让整个设备的 adb 口暴露在 Wi-Fi 网络上（同一局域网任意主机可连），
    # 不再「一键默认执行」；必须显式传 --enable-wireless 确认（关闭无线 ADB 的 --disable-wireless 无需确认）。
    if [[ "${opt_in}" -ne 1 && "${disable_wireless}" -ne 1 ]]; then
        echo "[拒绝] wifi 会让设备 adb 端口对局域网开放（tcpip 5555），存在被同网主机接管的风险。" >&2
        echo "       确认你需要无线调试后，显式执行：$0 wifi ${target} --enable-wireless" >&2
        exit 1
    fi
    if [[ "${disable_wireless}" -eq 1 ]]; then
        local serials s
        serials=$(resolve_targets "${target}")
        for s in ${serials}; do
            "${ADB}" -s "${s}" usb </dev/null >/dev/null || true
            echo "[OK] [${s} ($(device_role "${s}"))] 已关闭无线 ADB（usb 模式）"
        done
        return 0
    fi
    echo "[告警] 即将开启无线 ADB (tcpip 5555)：同一 Wi-Fi 下任何主机都可能连接本设备；" >&2
    echo "       调试结束后请运行 '$0 wifi ${target} --disable-wireless' 或直接关机/切换网络收紧。" >&2
    local serials s host_ip
    serials=$(resolve_targets "${target}")
    host_ip=$(host_lan_ip)
    for s in ${serials}; do
        local role dev_ip
        role=$(device_role "${s}")
        dev_ip=$("${ADB}" -s "${s}" shell ip -f inet addr show wlan0 </dev/null 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1 | head -n 1 || true)
        if [[ -z "${dev_ip}" ]]; then
            echo "[WARN] [${s} (${role})] 未检测到 wlan0 IPv4 地址，请确认设备已连 Wi-Fi" >&2
            continue
        fi
        "${ADB}" -s "${s}" tcpip 5555 </dev/null >/dev/null
        sleep 1
        "${ADB}" connect "${dev_ip}:5555" </dev/null >/dev/null || true
        echo "[OK] [${s} (${role})] 已开启无线 ADB: ${dev_ip}:5555"
        if [[ "${apply_lan}" -eq 1 && -n "${host_ip}" ]]; then
            local reply
            reply=$(broadcast_sync "${dev_ip}:5555" set_env --es preset lan --es host "${host_ip}" || true)
            echo "     已切 LAN 环境 (${host_ip}): ${reply:-sent}"
        elif [[ -n "${host_ip}" ]]; then
            echo "     拔线前如需切局域网后端，可运行: $0 cmd ${dev_ip}:5555 set_env preset=lan host=${host_ip}"
        fi
    done
}

cmd_broadcast() {
    if [[ $# -lt 2 ]]; then
        echo "用法：$0 cmd <phone|tablet|all|serial> <cmd_name> [key=value ...]" >&2
        echo "示例：$0 cmd all hud visible=true" >&2
        echo "      $0 cmd tablet mock kind=approval" >&2
        echo "      $0 cmd all theme mode=dark" >&2
        echo "      $0 cmd all set_env preset=local" >&2
        echo "      $0 cmd all set_env preset=lan host=192.168.1.10" >&2
        echo "      $0 cmd all set_env api=http://127.0.0.1:8002/api/v1 web=http://127.0.0.1:5090（api/web 必须成对）" >&2
        echo "      $0 cmd all share text='a b c'   # 含空格文本请加引号" >&2
        exit 1
    fi
    local target="$1"
    local subcmd="$2"
    shift 2
    local extras=()
    for kv in "$@"; do
        if [[ "${kv}" == *=* ]]; then
            local k="${kv%%=*}"
            local v="${kv#*=}"
            extras+=(--es "${k}" "${v}")
        else
            case "${subcmd}" in
                hud) extras+=(--es visible "${kv}") ;;
                mock) extras+=(--es kind "${kv}") ;;
                theme) extras+=(--es mode "${kv}") ;;
                nav|open|clear_cache) extras+=(--es target "${kv}") ;;
                tap_tag|tap) extras+=(--es query "${kv}") ;;
                jank) extras+=(--es reset "${kv}") ;;
                deeplink) extras+=(--es uri "${kv}") ;;
                share) extras+=(--es text "${kv}") ;;
                set_env|env) extras+=(--es preset "${kv}") ;;
                *) extras+=(--es arg "${kv}") ;;
            esac
        fi
    done

    # N-R7-04：DebugBridgeImpl.SetEnv 要求 api+web 同时非空（或 preset 可解析），只传 api= 会返回 invalid_env。
    # 当子命令是 set_env/env 且只给了 api=（回环地址）时自动补默认本机 Web，其余情况给出明确用法提示而非静默失败。
    if [[ $# -gt 0 && ( "${subcmd}" == "set_env" || "${subcmd}" == "env" ) ]]; then
        local has_api=0 has_web=0 api_value="" i=0
        while [[ "${i}" -lt "${#extras[@]}" ]]; do
            if [[ "${extras[$i]}" == "--es" ]]; then
                case "${extras[$((i + 1))]:-}" in
                    api) has_api=1; api_value="${extras[$((i + 2))]:-}" ;;
                    web) has_web=1 ;;
                    preset) has_api=1; has_web=1 ;;
                esac
            fi
            i=$(( i + 3 ))
        done
        if [[ "${has_api}" -eq 1 && "${has_web}" -eq 0 ]]; then
            if [[ "${api_value}" =~ ^https?://(127\.0\.0\.1|localhost)([:/]|$) ]]; then
                extras+=(--es web "http://127.0.0.1:5090")
            else
                echo "[告警] set_env 只传 api= 时必须同时传 web=（仅 127.0.0.1/localhost 会自动补默认 Web）" >&2
                echo "        $0 cmd ${target} set_env api=<API_BASE_URL> web=<WEB_BASE_URL>  或  $0 cmd ${target} set_env preset=local|emulator|lan host=<ip>" >&2
                exit 1
            fi
        fi
    fi

    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local reply
        # macOS bash 3.2 + set -u：空数组 "${extras[@]}" 会报 unbound variable，用 ${extras[@]+"${extras[@]}"} 安全展开
        if reply=$(broadcast_sync "${s}" "${subcmd}" ${extras[@]+"${extras[@]}"}); then
            echo "[${s} ($(device_role "${s}"))] ${reply}"
        else
            echo "[${s} ($(device_role "${s}"))] 已发送 ${subcmd}（无同步回执，请确认 App 已启动）"
        fi
    done
}

cmd_rotate() {
    local target="${1:-tablet}"
    local mode="${2:-land}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        case "${mode}" in
            port|portrait)
                "${ADB}" -s "${s}" shell settings put system accelerometer_rotation 0 </dev/null
                "${ADB}" -s "${s}" shell settings put system user_rotation 0 </dev/null
                ;;
            land|landscape)
                "${ADB}" -s "${s}" shell settings put system accelerometer_rotation 0 </dev/null
                "${ADB}" -s "${s}" shell settings put system user_rotation 1 </dev/null
                ;;
            auto)
                "${ADB}" -s "${s}" shell settings put system accelerometer_rotation 1 </dev/null
                ;;
            *)
                echo "不支持的旋转模式：${mode}（可选 port | land | auto）" >&2
                exit 1
                ;;
        esac
        echo "[${s} ($(device_role "${s}"))] 旋转已设为 ${mode}"
    done
}

cmd_dump() {
    local target="${1:-all}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role reply
        role=$(device_role "${s}")
        echo "=== [${s} (${role})] STATE_DUMP ==="
        if reply=$(broadcast_sync "${s}" dump_state); then
            echo "${reply}"
        else
            echo "（未获取到 STATE_DUMP 回执，请确认 ${PKG} 正在运行）" >&2
        fi
    done
}

cmd_tree() {
    local target="${1:-all}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role reply
        role=$(device_role "${s}")
        echo "=== [${s} (${role})] UI_TREE ==="
        if reply=$(broadcast_sync "${s}" ui_tree); then
            echo "${reply}"
        else
            echo "（未获取到 UI_TREE 回执，请确认 ${PKG} 在前台运行）" >&2
        fi
    done
}

cmd_shot() {
    local target="${1:-all}"
    local label="${2:-snap}"
    local ts
    ts=$(date +"%Y%m%d-%H%M%S")
    mkdir -p "${SHOT_DIR}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role prefix
        role=$(device_role "${s}")
        prefix="${SHOT_DIR}/${ts}_${role}_${s}_${label}"
        "${ADB}" -s "${s}" exec-out screencap -p </dev/null > "${prefix}.png"
        "${ADB}" -s "${s}" shell uiautomator dump /sdcard/window_dump.xml </dev/null >/dev/null 2>&1 || true
        "${ADB}" -s "${s}" pull /sdcard/window_dump.xml "${prefix}.xml" </dev/null >/dev/null 2>&1 || true
        echo "[${role}] 截屏与 UI 树已保存: ${prefix}.{png,xml}"
    done
}

cmd_logcat() {
    local target="${1:-phone}"
    local s
    s=$(resolve_targets "${target}" | head -n 1)
    local pid
    pid=$("${ADB}" -s "${s}" shell pidof "${PKG}" 2>/dev/null | tr -d '\r' || true)
    echo "==> 跟踪 [${s} ($(device_role "${s}"))] 日志（pkg=${PKG}, pid=${pid:-未运行}，Ctrl-C 退出）"
    if [[ -n "${pid}" ]]; then
        "${ADB}" -s "${s}" logcat --pid="${pid}" -v color
    else
        "${ADB}" -s "${s}" logcat -s FachuanDebug:V AndroidRuntime:E -v color
    fi
}

cmd_maestro() {
    if ! command -v maestro >/dev/null 2>&1; then
        echo "未安装 Maestro CLI。安装方式：curl -Ls \"https://get.maestro.mobile.dev\" | bash" >&2
        exit 1
    fi
    local target="${1:-all}"
    local flow="${2:-${ANDROID_DIR}/maestro}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        echo "==> [${s} ($(device_role "${s}"))] 执行 Maestro: ${flow}"
        # 安全审计 C-02：fachuan-debug:// 深链全部需要 token，回归流通过 ${MAESTRO_DEBUG_TOKEN} 注入
        local tok args
        tok=$(fetch_debug_token "${s}")
        args=(--device "${s}" test)
        if [[ -n "${tok}" ]]; then
            args+=(-e "MAESTRO_DEBUG_TOKEN=${tok}")
        fi
        maestro "${args[@]}" "${flow}"
    done
}

cmd_tap() {
    if [[ $# -lt 2 ]]; then
        echo "用法：$0 tap <phone|tablet|all|serial> <resource-id-or-text>" >&2
        exit 1
    fi
    local target="$1"
    local query="$2"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role coords reply
        role=$(device_role "${s}")

        # 优先走进程内 Compose 语义树（<20ms，不受流式吐字/加载动画导致 uiautomator 卡死影响）
        if reply=$(broadcast_sync "${s}" tap_tag --es query "${query}" --es click false); then
            coords=$(python3 - "${reply}" <<'PY'
import json, sys
try:
    obj = json.loads(sys.argv[1])
except Exception:
    sys.exit(1)
if obj.get("found"):
    print(f"{obj['cx']} {obj['cy']} {obj.get('tag', '')}")
    sys.exit(0)
sys.exit(1)
PY
            ) || coords=""
            if [[ -n "${coords}" ]]; then
                local cx cy label
                cx=$(echo "${coords}" | awk '{print $1}')
                cy=$(echo "${coords}" | awk '{print $2}')
                label=$(echo "${coords}" | cut -d' ' -f3-)
                "${ADB}" -s "${s}" shell input tap "${cx}" "${cy}" </dev/null
                echo "[OK] [${s} (${role})] fast-tap (${cx}, ${cy}) -> ${label}"
                continue
            fi
        fi

        # 回退 uiautomator（兼容系统权限弹窗 / WebView 原生 DOM / 非本应用界面）
        local tmp_xml
        tmp_xml="$(mktemp "${TMPDIR:-/tmp}/fachuan-ui.XXXXXX.xml")"
        "${ADB}" -s "${s}" shell uiautomator dump /sdcard/fachuan_tap_dump.xml </dev/null >/dev/null 2>&1 || true
        "${ADB}" -s "${s}" pull /sdcard/fachuan_tap_dump.xml "${tmp_xml}" </dev/null >/dev/null 2>&1 || true
        coords=$(python3 - "${tmp_xml}" "${query}" <<'PY'
import re, sys, xml.etree.ElementTree as ET

xml_path, query = sys.argv[1], sys.argv[2]
try:
    root = ET.parse(xml_path).getroot()
except Exception:
    sys.exit(2)

matches = []
for node in root.iter("node"):
    rid = node.attrib.get("resource-id", "")
    text = node.attrib.get("text", "")
    desc = node.attrib.get("content-desc", "")
    bounds = node.attrib.get("bounds", "")
    score = None
    if rid == query:
        score = 0
    elif rid.endswith(f"/{query}") or (query and query in rid):
        score = 1
    elif desc == query or text == query:
        score = 2
    elif query and (query in desc or query in text):
        score = 3
    if score is not None:
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            matches.append((score, (x1 + x2) // 2, (y1 + y2) // 2, rid or text or desc))

if not matches:
    sys.exit(1)
matches.sort(key=lambda item: item[0])
_, cx, cy, label = matches[0]
print(f"{cx} {cy} {label}")
PY
        ) || coords=""
        rm -f "${tmp_xml}"
        if [[ -z "${coords}" ]]; then
            echo "[ERR] [${s} (${role})] 未在当前界面找到节点: ${query}" >&2
            return 1
        fi
        local cx cy label
        cx=$(echo "${coords}" | awk '{print $1}')
        cy=$(echo "${coords}" | awk '{print $2}')
        label=$(echo "${coords}" | cut -d' ' -f3-)
        "${ADB}" -s "${s}" shell input tap "${cx}" "${cy}" </dev/null
        echo "[OK] [${s} (${role})] uiautomator-tap (${cx}, ${cy}) -> ${label}"
    done
}

cmd_cdp() {
    local target="all"
    local opt_in=0
    for arg in "$@"; do
        case "${arg}" in
            --allow-cdp) opt_in=1 ;;
            *) target="${arg}" ;;
        esac
    done
    # 安全审计 C-23：WebView CDP 能读取页面全部 token/cookie/存储，且 App 内只有显式开启
    # 调试台「WebView 远程调试」才会开 devtools_remote；必须显式确认后才转发。
    if [[ "${opt_in}" -ne 1 ]]; then
        echo "[拒绝] WebView CDP 可读取页面 token/cookie，存在凭证暴露风险。" >&2
        echo "       先在调试台诊断页开启「WebView 远程调试（CDP）」并重启 App，再显式执行：$0 cdp ${target} --allow-cdp" >&2
        exit 1
    fi
    echo "[告警] 即将转发 WebView DevTools 端口：任何能访问本机 9222/9223 的进程都能读取页面 token/cookie。" >&2
    echo "       调试结束后请执行 adb forward --remove-all 并关闭调试台开关、重启 App。" >&2
    local serials s
    serials=$(resolve_targets "${target}")
    local next_extra_port=9224
    for s in ${serials}; do
        local role pid socket port
        role=$(device_role "${s}")
        pid=$("${ADB}" -s "${s}" shell pidof "${PKG}" </dev/null 2>/dev/null | tr -d '\r' | awk '{print $1}' || true)
        if [[ -z "${pid}" ]]; then
            echo "[WARN] [${s} (${role})] 应用 (${PKG}) 未运行，无法转发 WebView DevTools" >&2
            continue
        fi
        socket="webview_devtools_remote_${pid}"
        if ! "${ADB}" -s "${s}" shell "cat /proc/net/unix" </dev/null 2>/dev/null | grep -q "${socket}"; then
            echo "[WARN] [${s} (${role})] 未发现 @${socket}：WebView 远程调试未开启（需在调试台显式打开并重启 App）" >&2
            continue
        fi
        case "${role}" in
            phone) port=9222 ;;
            tablet) port=9223 ;;
            *) port="${next_extra_port}"; next_extra_port=$((next_extra_port + 1)) ;;
        esac
        "${ADB}" -s "${s}" forward "tcp:${port}" "localabstract:${socket}" </dev/null >/dev/null
        echo "[${s} (${role})] WebView CDP 已转发: http://127.0.0.1:${port}/json (socket=@${socket})"
    done
    echo "提示：Chrome 地址栏打开 chrome://inspect/#devices 或直接访问上述 /json 检查目标页。"
}

cmd_webprobe() {
    local target="${1:-all}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role reply
        role=$(device_role "${s}")
        echo "=== [${s} (${role})] WEB_PROBE ==="
        if reply=$(broadcast_sync "${s}" web_probe); then
            echo "${reply}"
        else
            echo "（未获取到 WEB_PROBE 回执，请确认 ${PKG} 正在运行）" >&2
        fi
    done
}

cmd_record() {
    local target="${1:-phone}"
    local secs="${2:-8}"
    local label="${3:-rec}"
    local extract_frames=0
    for arg in "$@"; do
        [[ "${arg}" == "--frames" ]] && extract_frames=1
    done
    local s role ts out_mp4
    s=$(resolve_targets "${target}" | head -n 1)
    role=$(device_role "${s}")
    ts=$(date +"%Y%m%d-%H%M%S")
    mkdir -p "${SHOT_DIR}"
    out_mp4="${SHOT_DIR}/${ts}_${role}_${s}_${label}.mp4"
    echo "==> [${s} (${role})] 开始录屏 ${secs}s..."
    "${ADB}" -s "${s}" shell screenrecord --time-limit "${secs}" /sdcard/fachuan_rec.mp4 </dev/null
    "${ADB}" -s "${s}" pull /sdcard/fachuan_rec.mp4 "${out_mp4}" </dev/null >/dev/null
    "${ADB}" -s "${s}" shell rm -f /sdcard/fachuan_rec.mp4 </dev/null >/dev/null 2>&1 || true
    echo "[OK] [${role}] 录屏已保存: ${out_mp4}"
    if [[ "${extract_frames}" -eq 1 ]]; then
        if command -v ffmpeg >/dev/null 2>&1; then
            local frame_dir="${out_mp4%.mp4}_frames"
            mkdir -p "${frame_dir}"
            ffmpeg -y -i "${out_mp4}" -vf "fps=15" "${frame_dir}/f_%04d.png" >/dev/null 2>&1
            echo "[OK] [${role}] 已按 15fps 抽帧至: ${frame_dir}/"
        else
            echo "[WARN] 未安装 ffmpeg，跳过自动抽帧（brew install ffmpeg）" >&2
        fi
    fi
}

cmd_jank() {
    local target="${1:-all}"
    local mode="${2:-show}"
    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        local role reply
        role=$(device_role "${s}")
        if [[ "${mode}" == "reset" ]]; then
            broadcast_sync "${s}" jank --es reset true >/dev/null || true
            "${ADB}" -s "${s}" shell dumpsys gfxinfo "${PKG}" reset </dev/null >/dev/null
            echo "[${s} (${role})] 实时帧分桶与 gfxinfo 统计已重置"
        else
            echo "=== [${s} (${role})] JANK (FrameMetrics + GFXINFO) ==="
            if reply=$(broadcast_sync "${s}" jank); then
                echo "FrameMetrics: ${reply}"
            fi
            "${ADB}" -s "${s}" shell dumpsys gfxinfo "${PKG}" </dev/null | grep -E "Total frames rendered|Janky frames|50th percentile|90th percentile|95th percentile|99th percentile|Number Missed Vsync|Number Slow" || true
        fi
    done
}

case "${1:-help}" in
    list) shift; cmd_list "$@" ;;
    reverse) shift; cmd_reverse "$@" ;;
    deploy) shift; cmd_deploy "$@" ;;
    mirror) shift; cmd_mirror "$@" ;;
    wifi) shift; cmd_wifi "$@" ;;
    cmd) shift; cmd_broadcast "$@" ;;
    tap) shift; cmd_tap "$@" ;;
    tree) shift; cmd_tree "$@" ;;
    cdp) shift; cmd_cdp "$@" ;;
    webprobe) shift; cmd_webprobe "$@" ;;
    record) shift; cmd_record "$@" ;;
    jank) shift; cmd_jank "$@" ;;
    rotate) shift; cmd_rotate "$@" ;;
    dump) shift; cmd_dump "$@" ;;
    shot) shift; cmd_shot "$@" ;;
    logcat) shift; cmd_logcat "$@" ;;
    maestro) shift; cmd_maestro "$@" ;;
    *)
        sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'
        ;;
esac
