#!/usr/bin/env bash
# 法穿 Android 手机 + 平板双真机并发联调 CLI
# 用法：./native/android/scripts/dev-device.sh <subcommand> [args...]
#
# 子命令：
#   list                              列出已连接设备，自动识别 phone / tablet 角色与 dp 尺寸
#   reverse [phone|tablet|all|<id>]   同时打通 adb reverse tcp:8002 与 tcp:5090
#   deploy  [phone|tablet|all|<id>]   单次 assembleDebug 并行安装 + 拉起 App（--no-build 跳过编译）
#   mirror                            启动双窗 scrcpy（手机左窗、平板右窗，保持亮屏）
#   cmd     <target> <cmd> [k=v ...]  向指定设备/双机同步发 Debug 广播指令
#   rotate  <target> port|land|auto   控制真机横竖屏切换（平板双栏回归神器）
#   shot    [target] [label]          双机同步截屏 + UI 树 dump + 脱敏状态快照到 tmp/android-shots/
#   dump    [target]                  仅触发 dump_state 并读取 FachuanDebug 状态 JSON
#   logcat  <target>                  按包名 + FachuanDebug 实时过滤日志
#   maestro [target] [flow.yaml]      运行 native/android/maestro/ 回归流

set -euo pipefail

PKG="top.xlaw.fachuan"
MAIN_ACTIVITY="${PKG}/.MainActivity"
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
            echo "==> [${s} (${role})] 安装并启动..."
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

cmd_broadcast() {
    if [[ $# -lt 2 ]]; then
        echo "用法：$0 cmd <phone|tablet|all|serial> <cmd_name> [key=value ...]" >&2
        echo "示例：$0 cmd all hud visible=true" >&2
        echo "      $0 cmd tablet mock kind=approval" >&2
        echo "      $0 cmd all theme mode=dark" >&2
        echo "      $0 cmd all set_env preset=lan host=192.168.1.10" >&2
        exit 1
    fi
    local target="$1"
    local subcmd="$2"
    shift 2
    local extras=(--es cmd "${subcmd}")
    for kv in "$@"; do
        if [[ "${kv}" == *=* ]]; then
            local k="${kv%%=*}"
            local v="${kv#*=}"
            extras+=(--es "${k}" "${v}")
        else
            # 简写语法兜底：cmd all hud true / cmd all mock approval / cmd all theme dark / cmd all nav web
            case "${subcmd}" in
                hud) extras+=(--es visible "${kv}") ;;
                mock) extras+=(--es kind "${kv}") ;;
                theme) extras+=(--es mode "${kv}") ;;
                nav|open|clear_cache) extras+=(--es target "${kv}") ;;
                deeplink) extras+=(--es uri "${kv}") ;;
                share) extras+=(--es text "${kv}") ;;
                set_env|env) extras+=(--es preset "${kv}") ;;
                *) extras+=(--es arg "${kv}") ;;
            esac
        fi
    done

    local serials s
    serials=$(resolve_targets "${target}")
    for s in ${serials}; do
        "${ADB}" -s "${s}" shell am broadcast -a "${DEBUG_ACTION}" -p "${PKG}" "${extras[@]}" </dev/null >/dev/null
        echo "[${s} ($(device_role "${s}"))] 已发送 ${subcmd}"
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
        local role
        role=$(device_role "${s}")
        "${ADB}" -s "${s}" logcat -c </dev/null
        "${ADB}" -s "${s}" shell am broadcast -a "${DEBUG_ACTION}" -p "${PKG}" --es cmd dump_state </dev/null >/dev/null
        sleep 0.4
        echo "=== [${s} (${role})] STATE_DUMP ==="
        "${ADB}" -s "${s}" logcat -d -s FachuanDebug:I </dev/null | grep 'STATE_DUMP' | tail -n 1 || echo "（未捕获到 STATE_DUMP，请确认 App 在运行）"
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
    echo "==> 跟踪 [${s} ($(device_role "${s}"))] 日志（pid=${pid:-未运行}，Ctrl-C 退出）"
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
        maestro --device "${s}" test "${flow}"
    done
}

case "${1:-help}" in
    list) shift; cmd_list "$@" ;;
    reverse) shift; cmd_reverse "$@" ;;
    deploy) shift; cmd_deploy "$@" ;;
    mirror) shift; cmd_mirror "$@" ;;
    cmd) shift; cmd_broadcast "$@" ;;
    rotate) shift; cmd_rotate "$@" ;;
    dump) shift; cmd_dump "$@" ;;
    shot) shift; cmd_shot "$@" ;;
    logcat) shift; cmd_logcat "$@" ;;
    maestro) shift; cmd_maestro "$@" ;;
    *)
        sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
        ;;
esac
