#!/usr/bin/env bash
# native/apple/scripts/perf-baseline.sh —— macOS 性能基线采集手工 runner（W36-08 骨架，只写不执行）
#
# 红线：
#   - 默认 --dry-run：只打印将要执行的命令，不落盘、不调用 xcodebuild/xctrace/footprint。
#   - 必须显式 --run 才真正采集；脚本不构建、不 xcodegen、不删除任何文件、不 git add/commit/push。
#   - 原始 .trace/.xcresult/footprint.json 只写 --evid 指定的本地目录（docs/* 已 gitignore，禁止 git add -f）。
#   - 录制只用虚构账号（如 demo@example.test）与合成/虚构数据；trace 视为敏感数据，不进聊天。
#   - 禁止并发跑 xcodebuild/pytest；main 会话串行执行，且只跑 PerformanceBaselineTests（绝不跑全量）。
#
# 用法：
#   bash native/apple/scripts/perf-baseline.sh --dry-run --mode all --evid "$EVID"
#   bash native/apple/scripts/perf-baseline.sh --run --mode xctest --evid "$EVID" --runs 5
#   bash native/apple/scripts/perf-baseline.sh --run --mode xctest --evid "$EVID" \
#        --baseline native/apple/performance-baseline.json --strict
#   bash native/apple/scripts/perf-baseline.sh --run --mode launch --evid "$EVID" --app "/path/法穿SI Copilot.app"
#   bash native/apple/scripts/perf-baseline.sh --run --mode signpost --evid "$EVID" --pid 12345
#   bash native/apple/scripts/perf-baseline.sh --run --mode hitches --evid "$EVID" --pid 12345
#   bash native/apple/scripts/perf-baseline.sh --run --mode footprint --evid "$EVID" --pid 12345
#
# 退出码：0 正常；2 用法错误（或透传 perf-report.py --strict 的 2 = 回归超阈值）；
#         3 前置条件/工具缺失（含 xctest 模式缺 PR-10 文件、磁盘不足）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
APPLE_DIR="$ROOT/native/apple"
PERF_TESTS="$APPLE_DIR/FachuanKit/Tests/FachuanKitTests/PerformanceBaselineTests.swift"
PERF_REPORT="$APPLE_DIR/scripts/perf-report.py"
PERF_PKG="$APPLE_DIR/FachuanKit"

MODE="all"; DRY_RUN=1; EVID=""; APP=""; PID=""; RUNS=1
ITER="${FACHUAN_PERF_ITERATIONS:-5}"
BASELINE=""; STRICT=0
MIN_FREE_KB="${FACHUAN_PERF_MIN_FREE_KB:-10485760}"   # 10 GiB

usage() { sed -n '2,24p' "$0"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --run) DRY_RUN=0; shift ;;
    --mode) MODE="${2:-}"; shift 2 ;;
    --evid) EVID="${2:-}"; shift 2 ;;
    --app) APP="${2:-}"; shift 2 ;;
    --pid) PID="${2:-}"; shift 2 ;;
    --runs) RUNS="${2:-}"; shift 2 ;;
    --iterations) ITER="${2:-}"; shift 2 ;;
    --baseline) BASELINE="${2:-}"; shift 2 ;;
    --strict) STRICT=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

case "$MODE" in
  xctest|launch|hitches|signpost|footprint|all) ;;
  *) echo "unknown --mode: $MODE" >&2; exit 2 ;;
esac
case "$RUNS" in ''|*[!0-9]*) echo "--runs 必须是正整数" >&2; exit 2 ;; esac
case "$ITER" in ''|*[!0-9]*) echo "--iterations 必须是正整数" >&2; exit 2 ;; esac
[[ "$RUNS" -ge 1 ]] || { echo "--runs 必须 >= 1" >&2; exit 2; }
[[ "$ITER" -ge 1 && "$ITER" -le 20 ]] || { echo "--iterations 需在 1..20（PerformanceBaselineTests 上限）" >&2; exit 2; }
[[ -n "$EVID" ]] || { echo "必须显式传 --evid <本地证据目录>" >&2; exit 2; }

if [[ "$DRY_RUN" == 0 ]]; then
  mkdir -p "$EVID"
  EVID="$(cd "$EVID" && pwd)"
  SHA="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo nogit)"
  OUT="$EVID/perf/$(date +%Y%m%d-%H%M%S)-$SHA"
  mkdir -p "$EVID/perf"
  mkdir "$OUT"   # 不用 -p：目录已存在（同秒重复执行）就直接失败，不覆盖旧证据
  exec > >(tee -a "$OUT/run.log") 2>&1

  # 前置检查（any run：工具 + 磁盘）
  for tool in xcrun xcodebuild python3; do
    command -v "$tool" >/dev/null 2>&1 || { echo "缺少工具: $tool" >&2; exit 3; }
  done
  xcrun --find xctrace >/dev/null 2>&1 || { echo "xcrun 找不到 xctrace（检查 xcode-select）" >&2; exit 3; }
  [[ -x /usr/bin/footprint ]] || { echo "缺少 /usr/bin/footprint" >&2; exit 3; }
  AVAIL_KB="$(df -Pk "$EVID" | awk 'NR==2 {print $4}')"
  [[ "${AVAIL_KB:-0}" -ge "$MIN_FREE_KB" ]] || {
    echo "证据卷可用空间不足: ${AVAIL_KB:-0} KB < $MIN_FREE_KB KB（可用 FACHUAN_PERF_MIN_FREE_KB 调整）" >&2; exit 3; }

  # 环境指纹：不含用户名/hostname/序列号
  {
    echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "commit=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo nogit)"
    echo "arch=$(uname -m)"
    echo "macos=$(sw_vers -productVersion) ($(sw_vers -buildVersion))"
    echo "xcode=$(xcodebuild -version | tr '\n' ' ')"
    echo "xctrace=$(xcrun xctrace version 2>&1 | head -1)"
    echo "swift=$(swift --version 2>&1 | head -1)"
    echo "mode=$MODE runs=$RUNS iterations=$ITER"
    echo "baseline=${BASELINE:-<none>} strict=$STRICT"
  } > "$OUT/00-meta.txt"
else
  OUT="$EVID/perf/<YYYYMMDD-HHMMSS>-<short-sha>"
fi

run() {
  if [[ "$DRY_RUN" == 1 ]]; then
    printf 'DRY-RUN:'; printf ' %q' "$@"; printf '\n'
  else
    printf '+'; printf ' %q' "$@"; printf '\n'
    "$@"
  fi
}

run_capture() {
  local out="$1"; shift
  if [[ "$DRY_RUN" == 1 ]]; then
    printf 'DRY-RUN (capture > %s):' "$out"; printf ' %q' "$@"; printf '\n'
  else
    printf '+ (capture > %s)' "$out"; printf ' %q' "$@"; printf '\n'
    "$@" > "$out"
  fi
}

need_app() {
  if [[ -n "$APP" ]]; then return 0; fi
  if [[ "$DRY_RUN" == 1 ]]; then APP="<APP>"; echo "DRY-RUN: --app 未提供，用占位符"; return 0; fi
  echo "mode $MODE 需要 --app <.app 绝对路径>" >&2; exit 2
}

need_pid() {
  if [[ -n "$PID" ]]; then return 0; fi
  if [[ "$DRY_RUN" == 1 ]]; then PID="<PID>"; echo "DRY-RUN: --pid 未提供，用占位符"; return 0; fi
  echo "mode $MODE 需要 --pid <已启动 App 的 PID>" >&2; exit 2
}

check_app() {
  [[ "$DRY_RUN" == 1 ]] && return 0
  [[ -d "$APP" ]] || { echo "--app 不是目录: $APP" >&2; exit 2; }
}

check_pid() {
  [[ "$DRY_RUN" == 1 ]] && return 0
  case "$PID" in ''|*[!0-9]*) echo "--pid 必须是数字: $PID" >&2; exit 2 ;; esac
  ps -p "$PID" >/dev/null 2>&1 || { echo "PID 不在运行: $PID" >&2; exit 2; }
}

mode_xctest() {
  if [[ "$DRY_RUN" == 0 ]]; then
    [[ -f "$PERF_TESTS" ]] || {
      echo "缺 ${PERF_TESTS}：先应用 PR-10 补丁（本脚本不自动 apply）" >&2; exit 3; }
    [[ -f "$PERF_REPORT" ]] || {
      echo "缺 ${PERF_REPORT}：先应用 PR-10 补丁（本脚本不自动 apply）" >&2; exit 3; }
    [[ -d "$PERF_PKG" ]] || {
      echo "缺 ${PERF_PKG}（SwiftPM 包目录）" >&2; exit 3; }
  fi
  local i bundle metrics runjson runmd
  for ((i=1; i<=RUNS; i++)); do
    bundle="$OUT/perf-run-$(printf '%02d' "$i").xcresult"
    metrics="$OUT/metrics-run-$(printf '%02d' "$i").json"
    runjson="$OUT/perf-run-$(printf '%02d' "$i").json"
    runmd="$OUT/perf-run-$(printf '%02d' "$i").md"
    if [[ "$DRY_RUN" == 0 && -e "$bundle" ]]; then
      echo "结果包已存在（xcodebuild 不会覆盖）: $bundle" >&2; exit 3
    fi
    # 只跑 PerformanceBaselineTests，串行；-derivedDataPath 落证据目录。
    # 必须进 SwiftPM 包目录用 Xcode 自动生成的 FachuanKit-Package 方案：
    # Fachuan.xcodeproj 里的 FachuanKit 只是依赖包的 build 方案，未配置 test action
    # （xcodebuild 会报 Scheme FachuanKit is not currently configured for the test action）。
    run env -C "$PERF_PKG" FACHUAN_PERF_ITERATIONS="$ITER" xcodebuild test \
      -scheme FachuanKit-Package \
      -destination 'platform=macOS' -parallel-testing-enabled NO \
      -derivedDataPath "$OUT/dd" -resultBundlePath "$bundle" \
      -only-testing:FachuanKitTests/PerformanceBaselineTests CODE_SIGNING_ALLOWED=NO
    run_capture "$metrics" xcrun xcresulttool get test-results metrics --path "$bundle" --compact
    local report_args=(
      --metrics-json "$metrics"
      --write-json "$runjson"
      --markdown "$runmd"
    )
    if [[ -n "$BASELINE" ]]; then report_args+=(--baseline "$BASELINE"); fi
    if [[ "$STRICT" == 1 ]]; then report_args+=(--strict); fi
    run python3 "$PERF_REPORT" "${report_args[@]}"
  done
  echo "提示：基线标定（连跑 N>=5 次聚合 median/p90/RSD/MAD）由主会话另跑；--update-baseline 需人工评审后提交。"
}

mode_launch() {
  need_app
  check_app
  run xcrun xctrace record --template 'App Launch' --time-limit 15s --no-prompt \
    --output "$OUT/launch.trace" --launch -- "$APP"
  run xcrun xctrace export --input "$OUT/launch.trace" --toc --output "$OUT/launch-toc.xml"
}

mode_hitches() {
  need_pid
  check_pid
  run xcrun xctrace record --template 'Animation Hitches' --time-limit 30s --no-prompt \
    --attach "$PID" --output "$OUT/hitches.trace"
  run xcrun xctrace export --input "$OUT/hitches.trace" --toc --output "$OUT/hitches-toc.xml"
  run xcrun xctrace record --template 'Time Profiler' --instrument 'Hangs' \
    --time-limit 20s --no-prompt --attach "$PID" --output "$OUT/hangs.trace"
  run_capture "$OUT/hangs.md" xcrun xctrace triage --input "$OUT/hangs.trace" --style hangs --format markdown
}

mode_signpost() {
  need_pid
  check_pid
  run xcrun xctrace record --template 'Time Profiler' --instrument 'Points of Interest' \
    --time-limit 20s --no-prompt --attach "$PID" --output "$OUT/poi.trace"
  run xcrun xctrace export --input "$OUT/poi.trace" --toc --output "$OUT/poi-toc.xml"
  echo "下一步：在 $OUT/poi-toc.xml 查 signpost 表的 schema 名，再用 xcrun xctrace export --xpath '<...>' 窄导出（表名未验证）。"
}

mode_footprint() {
  need_pid
  check_pid
  run_capture "$OUT/footprint-process.txt" ps -p "$PID" -o pid=,comm=
  run_capture "$OUT/footprint.txt" /usr/bin/footprint -f bytes \
    -j "$OUT/footprint.json" --sample 1 --sample-duration 30 "$PID"
}

mode_all() {
  mode_xctest
  if [[ -n "$APP" || "$DRY_RUN" == 1 ]]; then mode_launch; else echo "SKIP launch：未提供 --app"; fi
  if [[ -n "$PID" || "$DRY_RUN" == 1 ]]; then
    mode_signpost; mode_hitches; mode_footprint
  else
    echo "SKIP signpost/hitches/footprint：未提供 --pid"
  fi
}

case "$MODE" in
  xctest) mode_xctest ;;
  launch) mode_launch ;;
  hitches) mode_hitches ;;
  signpost) mode_signpost ;;
  footprint) mode_footprint ;;
  all) mode_all ;;
esac

if [[ "$DRY_RUN" == 0 ]]; then
  {
    echo "# perf 采集摘要"
    echo
    echo "- 时间(UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "- commit: $(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo nogit)"
    echo "- mode: ${MODE}；runs: ${RUNS}；iterations: ${ITER}"
    echo "- 原始产物只在本目录（docs/* 已 gitignore；禁止 git add -f / 贴聊天）"
    echo
    echo "| 文件 | 状态 |"
    echo "|---|---|"
    for f in 00-meta.txt run.log perf-run-01.xcresult perf-run-01.json perf-run-01.md \
             launch.trace launch-toc.xml hitches.trace hitches-toc.xml hangs.trace hangs.md \
             poi.trace poi-toc.xml footprint.json footprint.txt footprint-process.txt; do
      if [[ -e "$OUT/$f" ]]; then echo "| \`$f\` | 已生成 |"; fi
    done
  } > "$OUT/summary.md"
  echo "完成：$OUT/summary.md"
fi
