# 法穿SI Copilot - 根目录 Makefile
# ============================================================
# 本地 CI 入口，调用 scripts/ci-local.sh
# ============================================================

GREEN := \033[0;32m
YELLOW := \033[0;33m
NC := \033[0m

UNAME_S := $(shell uname -s)
# macOS 专属目标（launchctl / ~/Library/Logs）在 Linux 上明确报错，避免「假成功」误导
MACOS_GUARD = [ "$(UNAME_S)" = "Darwin" ] || { echo "$(YELLOW)✗ 该目标仅支持 macOS（依赖 launchctl）；Ubuntu 请用 systemd 或直接运行对应脚本$(NC)"; exit 1; }

guardrails: ## 护栏通电自检：检查脚本是否都挂进了必经链（见 docs/harness/pitfalls.md PIT-005）
	@node scripts/check-guardrails-wired.mjs --list
	@echo "── worktree 生命周期（未收尾的 worktree = 合并债）──"
	@node scripts/check_worktrees.mjs

worktrees: ## 只看 worktree 生命周期（详细表格 + 回收命令）
	@node scripts/check_worktrees.mjs

openapi-check: ## 校验 backend/openapi.json 与代码是否一致（漂移则非零退出）
	@bash scripts/check-openapi-fresh.sh

openapi-refresh: ## 刷新 openapi 产物（backend/openapi.json + frontend TS 类型）
	@bash scripts/check-openapi-fresh.sh --write

changelog-new: ## 在 changelog/unreleased/ 创建零冲突变更碎片（LINE=... TITLE=...，可选 SLUG=...）
	@bash scripts/changelog-new.sh $(if $(LINE),--line '$(LINE)') $(if $(TITLE),--title '$(TITLE)') $(if $(SLUG),--slug '$(SLUG)') $(if $(NEW_LINE),--new-line)

changelog-pack: ## 将 changelog/unreleased/ 碎片按序归档为连续 vX.Y.Z（DRY_RUN=1 预览，NEW_MINOR=1 翻次版本）
	@bash scripts/changelog-pack.sh $(if $(DRY_RUN),--dry-run) $(if $(NO_SYNC),--no-sync) $(if $(NEW_MINOR),--new-minor)

changelog-renumber: ## 把本分支新增 changelog 重排为 origin/main 当前最大号之后的连续号（DRY_RUN=1 只预览）
	@bash scripts/changelog-renumber.sh $(if $(DRY_RUN),--dry-run) $(if $(NO_SYNC),--no-sync)

approval-parity: ## 审批分级跨语言一致性：Node 真执行 approval-rules.ts，对同一份向量比 Python 期望值
	@node scripts/check-approval-parity.mjs

ci: ## 快速本地 CI（不需要数据库：ruff + mypy + tsc + eslint + build + bandit + pip-audit）
	@bash scripts/ci-local.sh --quick

ci-full: ## 完整本地 CI（需要 PostgreSQL；日常全量验证走 GitHub draft PR CI，仅本地复现时用）
	@bash scripts/ci-local.sh --full

ci-backend: ## 仅后端 CI（快速模式）
	@bash scripts/ci-local.sh --quick --backend

ci-frontend: ## 仅前端 CI（tsc + eslint + build）
	@bash scripts/ci-local.sh --quick --frontend

migrate-check: ## 迁移三道闸门（生成 / 已应用 / 分支冲突）——开 PR 前必须全绿
	@bash scripts/check_migrations.sh

apple-check: ## Apple 原生门禁：本地化 + 契约对账 + 行数棘轮 + 脚本单测（秒级，无需 Xcode）
	@python3 native/apple/scripts/check-localization-gate.py native/apple/Apps/Shared/Localizable.xcstrings
	@python3 native/apple/scripts/check-apple-api-contract.py
	@python3 native/apple/scripts/check-swift-ratchets.py
	@python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py'

pr-ready: ## 开 PR 前的一键自检（已知红项到期 + 迁移三道闸门 + worktree 收尾 + 护栏通电 + 分级一致性 + 快速 CI）
	@if [ -f docs/harness/tools/check-known-reds.py ]; then \
		echo "── 已知红项到期检查 ──"; \
		python3 docs/harness/tools/check-known-reds.py; \
	fi
	@echo "── 迁移三道闸门 ──"
	@bash scripts/check_migrations.sh
	@echo "── worktree 生命周期（未收尾的 worktree = 合并债）──"
	@node scripts/check_worktrees.mjs
	@echo "── 护栏通电 ──"
	@node scripts/check-guardrails-wired.mjs
	@echo "── 审批分级跨语言一致性 ──"
	@node scripts/check-approval-parity.mjs
	@echo "── Apple 原生门禁（本地化 / 契约 / 规模棘轮 / 脚本单测）──"
	@$(MAKE) apple-check
	@echo "── 快速 CI（ruff / mypy / tsc / eslint / build）──"
	@FACHUAN_CHANGELOG_STRICT=1 bash scripts/ci-local.sh --quick
	@echo "\n✅ pr-ready 全绿：可以开 PR 了（迁移已在本地库应用）"

ci-backend-full: ## 仅后端 CI（完整模式，需要 PostgreSQL）
	@bash scripts/ci-local.sh --full --backend

# ============================================================
# 开发服务器（前台运行，可直接 Ctrl+C 退出）
# ============================================================

frontend: ## 启动前端开发服务器（Vite，热重载，端口 5090）
	cd frontend && pnpm dev

# ── 本地面板后端（可选依赖；不装也能跑，只是拿不到坐标）──
# macOS 装 docling + ocrmac（Apple Vision OCR）；Linux/Ubuntu 只装 docling，OCR 后端按运行期探测选。
layout-deps: ## 安装本地面板后端依赖（docling，约 2GB，装进 backend/.venv；macOS 另装 ocrmac）
	@if uname | grep -q Darwin; then \
		cd backend && uv pip install --python .venv/bin/python docling ocrmac; \
	else \
		echo "$(YELLOW)⚠ Linux/Ubuntu：只装 docling（约 2GB）$(NC)；OCR 后端需自备，如 pip install rapidocr-onnxruntime 或系统装 tesseract"; \
		cd backend && uv pip install --python .venv/bin/python docling; \
	fi
	@echo "$(GREEN)✓ 已装好$(NC)。提醒：uv sync 会把这几个包当外部依赖剪掉，重装环境后需再跑一次本 target。"
	@echo "  冒烟：make layout-smoke FILE=<某份 PDF 路径>"

layout-smoke: ## 用本地面板后端解析一份 PDF，逐页看块/标题/页内切点（FILE=... [PAGES=N]）
	@test -n "$(FILE)" || { echo "$(YELLOW)✗ 用法$(NC)：make layout-smoke FILE=<pdf 路径> [PAGES=3]"; exit 1; }
	@cd backend/apiSystem && ../.venv/bin/python manage.py layout_smoke "$(abspath $(FILE))" --pages $(or $(PAGES),0)

# ── 一条命令拉起开发栈（后端 + 前端 + qcluster，可选 MCP/Broker）──
fachuan: ## 一条命令拉起开发栈：后端+前端+qcluster+MCP+Broker（前台，Ctrl+C 全停；MCP=0/BROKER=0 可关）
	@bash scripts/dev-stack.sh up

fachuan-bg: ## 同上但转后台（停止用 make fachuan-stop）
	@bash scripts/dev-stack.sh bg

fachuan-stop: ## 停止开发栈（含 pidfile 丢失的残留）
	@bash scripts/dev-stack.sh down

fachuan-status: ## 开发栈各服务端口/健康/pid
	@bash scripts/dev-stack.sh status

fachuan-logs: ## 跟随开发栈日志（可 SERVICE=backend 只看一个）
	@bash scripts/dev-stack.sh logs $(or $(SERVICE),)

backend: ## 启动后端开发服务器（Uvicorn，热重载，默认端口 8002，可用 PORT=8003 覆盖）
	cd backend && $(MAKE) run-dev

# ── 共享 MCP 运维（agent 的工具面，:8011；改了 mcp_server 工具后必跑 mcp）──
mcp: ## 重启共享 MCP：杀旧拉新 + 工具面核对（改 mcp_server 代码后必跑，否则模型拿到旧工具面且无报错）
	@bash scripts/shared_mcp.sh restart

mcp-status: ## 查看共享 MCP 进程/端口/运行时长/日志路径
	@bash scripts/shared_mcp.sh status

mcp-logs: ## 跟随共享 MCP 日志（tail -f）
	@bash scripts/shared_mcp.sh logs

mcp-verify: ## 核对运行中的共享 MCP 工具面与代码注册表一致（MCP 真握手 + 指纹）
	@bash scripts/shared_mcp.sh verify

mcp-bluegreen: ## 零停机切换共享 MCP（新实例先就位、旧实例后退休；默认强制切，--if-stale 才按指纹跳过）
	@bash scripts/shared_mcp.sh bluegreen

mcp-fingerprint: ## 打印代码侧（离线）工具面指纹（与 make mcp-verify 的线上指纹比对）
	@bash scripts/shared_mcp.sh fingerprint

mcp-if-stale: ## 只在工具面指纹变了才重启共享 MCP（指纹只看注册元数据，看不见「只改实现」）
	@bash scripts/shared_mcp.sh restart --if-stale

mcp-sources-sync: ## 刷新外部 MCP 源的工具快照（外部数据源）；刷新后必须 make mcp 才生效
	@cd backend && uv run python apiSystem/manage.py sync_mcp_sources

# ── 中央 LLM Key Broker 运维（:8012，Redis 原子租约 + 429 自动换 Key）──
broker: ## 启动/重启中央 Key Broker（127.0.0.1:8012）
	@bash scripts/key_broker.sh restart

broker-stop: ## 停止中央 Key Broker
	@bash scripts/key_broker.sh stop

broker-status: ## 查看中央 Key Broker 状态与健康检查
	@bash scripts/key_broker.sh status

broker-logs: ## 跟随中央 Key Broker 日志（tail -f）
	@bash scripts/key_broker.sh logs

broker-health: ## 探活中央 Key Broker (/healthz)
	@bash scripts/key_broker.sh health

# ── 微信（本机）投递 helper 运维（:8014，launchd com.user.fachuan-wechat-helper；安装: bash deploy/install.sh）──
# 注：deploy/ 不在本仓库（macOS 专用）；Ubuntu 生产部署走 scripts/ops/install_systemd.sh。
# 它不属于上面那个公网栈：make stop / make start 不管它，停起用下面的独立目标。
wechat-helper-build: ## 编译微信投递二进制到 scripts/wechat/bin/（产物不入库，装服务前先跑）
	@$(MACOS_GUARD)
	@bash scripts/wechat/build.sh

wechat-helper-start: ## 启动微信投递 helper（plist 未安装时先跑 bash deploy/install.sh）
	@$(MACOS_GUARD)
	@launchctl bootstrap gui/$(shell id -u) $(HOME)/Library/LaunchAgents/com.user.fachuan-wechat-helper.plist 2>/dev/null && echo "✓ wechat-helper 已启动" || echo "- 启动失败或已在运行，检查: launchctl list | grep wechat-helper"

wechat-helper-stop: ## 停止微信投递 helper（bootout 注销；直接 kill 会被 KeepAlive 拉活）
	@$(MACOS_GUARD)
	@launchctl bootout gui/$(shell id -u)/com.user.fachuan-wechat-helper 2>/dev/null && echo "✓ 已停止 wechat-helper" || echo "- wechat-helper 本就不在运行"

wechat-helper-restart: ## 重启微信投递 helper（换了二进制或脚本后必跑）
	@$(MACOS_GUARD)
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-wechat-helper

wechat-helper-status: ## 看微信投递 helper 是否装载 + 探活
	@$(MACOS_GUARD)
	@launchctl list | grep -F com.user.fachuan-wechat-helper || echo "- com.user.fachuan-wechat-helper 未加载（首次: bash deploy/install.sh）"
	@curl -sf --noproxy '*' --max-time 3 http://127.0.0.1:8014/healthz && echo "" || echo "- 探活失败（日志: $(HOME)/Library/Logs/fachuan-wechat-helper.log）"

wechat-helper-health: ## 探活微信投递 helper（GET /healthz）
	@curl -sf --noproxy '*' --max-time 3 http://127.0.0.1:8014/healthz; echo ""

wechat-helper-logs: ## 跟随微信投递 helper 日志（tail -f）
	@$(MACOS_GUARD)
	@tail -f $(HOME)/Library/Logs/fachuan-wechat-helper.log

e2e-ui-action: ## 真机自证：无头浏览器 + MCP 真调，跑一遍 confirm/guarded 四条链路（需 5090/8002/8011 在跑）
	cd backend && env -u PYTHONHOME -u PYTHONPATH DB_NAME=fachuan_dev PLAYWRIGHT_BROWSERS_PATH=$$PWD/.playwright-browsers .venv/bin/python ../scripts/e2e/ui_action_smoke.py --require

browsers: ## 安装 Playwright Chromium 到仓库固定目录 backend/.playwright-browsers（升级/清缓存后重跑一次即可）
	cd backend && PLAYWRIGHT_BROWSERS_PATH=$$PWD/.playwright-browsers .venv/bin/python -m playwright install chromium

q: ## 启动 Django-Q 任务队列（文件变化自动重启）
	cd backend && $(MAKE) qcluster-dev

# install-hooks 用：git 公共目录下的 hooks 路径。
# linked worktree 的 .git 是**文件**（指向主仓 worktrees/<name>），写 .git/hooks/pre-push 必失败；
# --git-path hooks 由 git 自己解析到公共目录（主仓 .git/hooks），--path-format=absolute
# 再把相对路径转成绝对（需要 git ≥ 2.31，旧版本回退到相对路径 + cd 到 $(CURDIR) 解析）。
GIT_HOOKS_DIR := $(shell cd "$(CURDIR)" && { git rev-parse --path-format=absolute --git-path hooks 2>/dev/null || git rev-parse --git-path hooks 2>/dev/null; })

install-hooks: ## 安装 git pre-push hook（推送前自动运行本地 CI）
	@test -n "$(GIT_HOOKS_DIR)" || { echo "$(YELLOW)✗ 解析不到 git hooks 目录（当前目录不是 git 仓库？）$(NC)"; exit 1; }
	@mkdir -p "$(GIT_HOOKS_DIR)"
	@ln -sf "$(CURDIR)/scripts/pre-push" "$(GIT_HOOKS_DIR)/pre-push"
	@chmod +x scripts/pre-push
	@echo "$(GREEN)✓ pre-push hook 已安装$(NC)：$(GIT_HOOKS_DIR)/pre-push → $(CURDIR)/scripts/pre-push"
	@echo "  推送时将自动运行 'make ci'，失败则阻止推送。"
	@echo "  跳过: git push --no-verify"

# ============================================================
# 公网栈（nginx + gunicorn，app.xlaw.top；详见 deploy/README.md）
#
# ⚠️ macOS 公网栈专用：deploy/ 下的脚本（install.sh / publish.sh / launchd plist）不在本仓库，
#    下面这些目标（publish / start / stop / prod-restart / prod-logs）只在本机 macOS 有意义。
#    Ubuntu 生产栈用 scripts/ops/install_systemd.sh 装 systemd unit + nginx 示例反代，
#    完整步骤见 INSTALL.md §3.7（同一节也讲了 PG 调优与 .env 的反代配置）。
# ============================================================

publish: ## 发布公网栈（前端构建 + collectstatic，构建即生效；macOS 专用，Ubuntu 见 INSTALL.md §3.7）
	@bash deploy/publish.sh

prod-restart: ## 重启公网后端 key-broker + gunicorn + qcluster（发布后端代码后执行）
	@$(MACOS_GUARD)
	@bash scripts/ensure_postgres.sh
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-key-broker 2>/dev/null || true
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-gunicorn
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-qcluster
	@echo "$(GREEN)✓ key-broker + gunicorn + qcluster 已重启$(NC)"

stop: ## 停止公网栈服务（停后 app.xlaw.top 返回 502；重启 Mac 会自启）
	@$(MACOS_GUARD)
	@for svc in nginx gunicorn qcluster key-broker; do \
		launchctl bootout gui/$(shell id -u)/com.user.fachuan-$$svc 2>/dev/null && echo "✓ 已停止 $$svc" || echo "- $$svc 本就不在运行"; \
	done
	@echo "$(YELLOW)公网栈已停止。注意：直接 kill 进程会被 KeepAlive 立即拉活，停止必须用本命令（bootout 注销）$(NC)"

start: ## 启动公网栈服务（macOS 专用；plist 未安装时先跑 bash deploy/install.sh）
	@$(MACOS_GUARD)
	@bash scripts/ensure_postgres.sh
	@for svc in key-broker nginx gunicorn qcluster; do \
		launchctl bootstrap gui/$(shell id -u) $(HOME)/Library/LaunchAgents/com.user.fachuan-$$svc.plist 2>/dev/null && echo "✓ 已启动 $$svc" || echo "- $$svc 启动失败或已在运行，检查: launchctl list | grep fachuan"; \
	done
	@echo "$(GREEN)公网栈已启动$(NC)"

prod-logs: ## 跟随公网栈日志（key-broker + gunicorn + nginx + qcluster）
	@$(MACOS_GUARD)
	@tail -f $(HOME)/Library/Logs/fachuan-key-broker.log $(HOME)/Library/Logs/fachuan-gunicorn.log $(HOME)/Library/Logs/fachuan-nginx-error.log $(HOME)/Library/Logs/fachuan-qcluster.log

# ── Cloudflare Tunnel（app/mac/orca.xlaw.top + 法院短信转发入口；掉线时全站 Error 1033）──
tunnel-check: ## 一条命令自检隧道：/ready + 活跃连接 + 边缘域名解析是否被 fake-ip 污染
	@$(MACOS_GUARD)
	@printf 'ready(20241): '; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:20241/ready && echo "$(GREEN)OK$(NC)" || echo "$(YELLOW)DOWN → make tunnel-restart$(NC)"
	@printf 'ingress:      '; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:5091/ && echo "$(GREEN)nginx 5091 OK$(NC)" || echo "$(YELLOW)nginx 未响应$(NC)"
	@printf 'edge dns:     '; ip=$$(dig +short region1.v2.argotunnel.com | head -n1); case "$$ip" in 198.18.*) echo "$(YELLOW)$$ip 是 CorpLink fake-ip（见 docs/10-运维 11.10）$(NC)";; "") echo "$(YELLOW)解析失败$(NC)";; *) echo "$(GREEN)$$ip$(NC)";; esac
	@printf 'watchdog:     '; launchctl list | grep -q com.user.fachuan-tunnel-watchdog && echo "$(GREEN)已装载$(NC)" || echo "$(YELLOW)未装载 → bash deploy/install.sh$(NC)"

tunnel-status: ## 看隧道活跃连接 + 看门狗最近动作
	@$(MACOS_GUARD)
	@cloudflared tunnel info $$(awk '/^tunnel:/{print $$2}' $(HOME)/.cloudflared/config.yml) 2>&1 | tail -n 5
	@echo "--- 看门狗日志（尾 5 行）---"
	@tail -n 5 $(HOME)/Library/Logs/fachuan-tunnel-watchdog.log 2>/dev/null || echo "- 无日志（未装载或尚未触发）"

tunnel-restart: ## 重启 cloudflared 隧道（公网入口断约 10s；文档见 docs/10-运维 11.8）
	@$(MACOS_GUARD)
	@launchctl kickstart -k gui/$(shell id -u)/com.user.cloudflared-fachuan 2>/dev/null && echo "$(GREEN)✓ cloudflared 已重启$(NC)" || echo "$(YELLOW)! plist 未装载？检查 launchctl list | grep cloudflared$(NC)"
	@sleep 8; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:20241/ready && echo "$(GREEN)✓ 隧道已就绪$(NC)" || echo "$(YELLOW)! 8s 内未就绪，跑 make tunnel-status 看日志$(NC)"

tunnel-logs: ## 跟随 cloudflared + 看门狗日志
	@$(MACOS_GUARD)
	@tail -f $(HOME)/.cloudflared/tunnel.log $(HOME)/Library/Logs/fachuan-tunnel-watchdog.log

# ── 每日备份（launchd com.user.fachuan-backup，每天 02:30；安装: bash deploy/install.sh）──
# 注：deploy/ 不在本仓库，安装脚本只在本机 macOS 上有；Ubuntu 用 fachuan-backup.timer
# （scripts/ops/install_systemd.sh 装，首次无云目标的 bootstrap 二选一见 INSTALL.md §3.7）
backup: ## 立刻跑一次备份（pg_dump + media 全量包 + 云端同步；云端失败即非 0 退出）
	@bash scripts/backup-db.sh --cloud

backup-status: ## 查看每日备份任务是否已装载 + 最近的备份文件
	@$(MACOS_GUARD)
	@launchctl list | grep -F com.user.fachuan-backup || echo "- com.user.fachuan-backup 未加载（首次: bash deploy/install.sh；日志: $(HOME)/Library/Logs/fachuan-backup.log）"
	@bash scripts/backup-db.sh --list | head -n 8

help: ## 显示帮助信息
	@echo "$(GREEN)法穿SI Copilot - 本地 CI$(NC)"
	@echo ""
	@echo "可用命令:"
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  $(YELLOW)%-20s$(NC) %s\n", $$1, $$2}'
	@echo ""
	@echo "远端 CI 对照表:"
	@echo "  ci          → backend-security-guard, backend-ruff-full, backend-mypy-curated, frontend"
	@echo "  ci-full     → 上述 + backend-unit, backend-integration, backend-property, coverage"
	@echo ""
	@echo "全量验证:    丢给 GitHub draft PR 的 CI（gh pr create --draft）；make ci-full 仅用于本地复现"
	@echo "日常开发:    make ci"
	@echo "安装 hook:   make install-hooks"
	@echo "启动服务:    make frontend / make backend / make q"

.PHONY: help fachuan fachuan-bg fachuan-stop fachuan-status fachuan-logs layout-deps layout-smoke ci ci-full ci-backend ci-frontend ci-backend-full install-hooks frontend backend q publish prod-restart stop start prod-logs backup backup-status mcp mcp-status mcp-logs mcp-verify mcp-fingerprint mcp-bluegreen mcp-if-stale mcp-sources-sync broker broker-stop broker-status broker-logs broker-health e2e-ui-action browsers guardrails approval-parity changelog-new changelog-pack changelog-renumber wechat-helper-build wechat-helper-start wechat-helper-stop wechat-helper-restart wechat-helper-status wechat-helper-health wechat-helper-logs

# ── 性能基准（Phase 0；macOS / Linux，见 scripts/perf/README.md）──
perf-smoke: ## 性能基准冒烟（秒级）
	@bash scripts/perf/perf_smoke.sh

perf-bench: ## 性能完整基准
	@backend/.venv/bin/python scripts/perf/bench_api.py --label $(or $(LABEL),baseline)

.PHONY: perf-smoke perf-bench
