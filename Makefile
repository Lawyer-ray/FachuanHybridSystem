# 法穿SI Copilot - 根目录 Makefile
# ============================================================
# 本地 CI 入口，调用 scripts/ci-local.sh
# ============================================================

GREEN := \033[0;32m
YELLOW := \033[0;33m
NC := \033[0m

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

changelog-new: ## 原子分配一个 changelog 版本号并落地骨架（LINE=... TITLE=...，换线再加 NEW_LINE=1）
	@bash scripts/changelog-new.sh $(if $(LINE),--line '$(LINE)') $(if $(TITLE),--title '$(TITLE)') $(if $(NEW_LINE),--new-line)

approval-parity: ## 审批分级跨语言一致性：Node 真执行 approval-rules.ts，对同一份向量比 Python 期望值
	@node scripts/check-approval-parity.mjs

ci: ## 快速本地 CI（不需要数据库：ruff + mypy + tsc + eslint + build + bandit + pip-audit）
	@bash scripts/ci-local.sh --quick

ci-full: ## 完整本地 CI（需要 PostgreSQL：ci + 测试 + 覆盖率 + smoke check）
	@bash scripts/ci-local.sh --full

ci-backend: ## 仅后端 CI（快速模式）
	@bash scripts/ci-local.sh --quick --backend

ci-frontend: ## 仅前端 CI（tsc + eslint + build）
	@bash scripts/ci-local.sh --quick --frontend

migrate-check: ## 迁移三道闸门（生成 / 已应用 / 分支冲突）——开 PR 前必须全绿
	@bash scripts/check_migrations.sh

pr-ready: ## 开 PR 前的一键自检（迁移三道闸门 + worktree 收尾 + 护栏通电 + 分级一致性 + 快速 CI）
	@echo "── 迁移三道闸门 ──"
	@bash scripts/check_migrations.sh
	@echo "── worktree 生命周期（未收尾的 worktree = 合并债）──"
	@node scripts/check_worktrees.mjs
	@echo "── 护栏通电 ──"
	@node scripts/check-guardrails-wired.mjs
	@echo "── 审批分级跨语言一致性 ──"
	@node scripts/check-approval-parity.mjs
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

backend: ## 启动后端开发服务器（Uvicorn，热重载，默认端口 8002，可用 PORT=8003 覆盖）
	cd backend && $(MAKE) run-dev

# ── 诉讼线演示栈（独立库 + 独立端口：前端 5092 → 后端 8004）──────────────
# 为什么要单独一套：演示要跟日常开发栈并行跑（dev 栈仍占 5090/8002），
# 且演示数据在独立库 fachuan_demo 里，演完一条命令重建，不碰工作库。
# 三个变量都可用环境覆盖，例如 `make demo-backend DEMO_PORT=8013`。
DEMO_DB ?= fachuan_demo
DEMO_PORT ?= 8004
DEMO_WEB_PORT ?= 5092
DEMO_MEDIA_ROOT ?= $(CURDIR)/backend/apiSystem/media_demo
DEMO_FINAL ?= 1
# 演示栈必须与 dev / 公网栈**完全隔离**，否则会互相抢活：
#   · Q_CLUSTER.name 由 SECRET_KEY 派生 —— 共用 Redis db0 时两个 worker 会抢同一批任务，
#     prod worker 可能拿走 demo 的任务、跑在 prod 库上（反之亦然）；
#   · SystemConfig 有缓存 —— 共用 cache 时 demo 改配置会立刻影响 prod；
#   · MEDIA_ROOT 独立到 media_demo —— 避免演示生成的卷宗/附件污染开发库 media/。
# 所以演示栈整体切到 Redis db15，显式给队列改名，并挂载独立 MEDIA_ROOT。
DEMO_ENV = DB_NAME=$(DEMO_DB) MEDIA_ROOT=$(DEMO_MEDIA_ROOT) REDIS_URL=redis://127.0.0.1:6379/15 DJANGO_Q_CLUSTER_NAME=fachuan_demo

demo: ## 打印演示栈的启动顺序（三个前台进程，各开一个终端）
	@echo "$(GREEN)诉讼线演示栈$(NC)：前端 $(DEMO_WEB_PORT) → 后端 $(DEMO_PORT) → 库 $(DEMO_DB)"
	@echo "  终端 1：make demo-seed       # 预置演示数据（默认终态+真卷宗；RESET=1 清库重建）"
	@echo "  终端 2：make demo-backend    # 后端 runserver $(DEMO_PORT)，连 $(DEMO_DB)"
	@echo "  终端 3：make demo-worker     # django-q worker（⑥ 送达必须：同步/桥接/微信投递都是异步任务）"
	@echo "  终端 4：make demo-frontend   # Vite $(DEMO_WEB_PORT)，/api 代理到 $(DEMO_PORT)"
	@echo "  开场页：http://localhost:$(DEMO_WEB_PORT)/demo-litigation/intro.html"
	@echo "  控制台：http://localhost:$(DEMO_WEB_PORT)/demo/litigation"
	@echo "  自由看：http://localhost:$(DEMO_WEB_PORT)/demo/live"
	@echo "  账号：黄崧 / 1234qwer（登录框填用户名）"  # privacy-allow

demo-seed: ## 预置/重建诉讼线演示数据（RESET=1 先清库再建；DEMO_FINAL=0 仅跑基础集；仅库名以 _demo 结尾允许）
	cd backend/apiSystem && $(DEMO_ENV) ../.venv/bin/python manage.py seed_demo_litigation $(if $(RESET),--reset,) $(if $(filter 1 true yes,$(DEMO_FINAL)),--final,)

# 演示当天手动跑一轮。**auto_due_date 写一次后就不再处理同一条记录**（扫描靠
# `next_due_date` 落窗口 + `auto_due_date is null` 判「还没处理过」），所以这里可以放心
# 连点：第二遍会全部计为 skipped，不会重复出稿。库/端口与 demo-seed 同一套 DEMO_ENV。
demo-renewal-scan: ## 手动跑一轮续封申请书扫描（演示当天跑一次；auto_due_date 写一次后不再处理）
	cd backend/apiSystem && $(DEMO_ENV) ../.venv/bin/python manage.py scan_preservation_renewals --limit 20

demo-backend: ## 启动演示后端（Uvicorn 无热重载稳态模式，端口 8004，库 fachuan_demo）
	cd backend && $(DEMO_ENV) PORT=$(DEMO_PORT) $(MAKE) run-port

# 为什么不用 qcluster-dev：它挂 watchfiles，**改任何 .py 都会强制重启 worker**，
# 正在跑的任务被打断。演示栈恰恰是在「一边改代码一边演」的场景里用，实测踩过：
# 编辑一个文件 → worker 重启 → 刚入队的回填/送达任务被中断 → 弹窗里那条进度条
# 永远停在「已入队，等待执行」。与 demo-backend 用 run-port 而不用 --reload 同一个理由。
# 为什么不用 `make qcluster`：它开头会 `pkill -9 -f 'manage.py qcluster'`——
# 那是「开发机只该有一个 worker」的假设，而演示栈要求它与 dev/公网 worker **并行**：
# 在这台机器上跑一次 demo-worker 会把别人的 worker 一起杀掉。所以这里直接起进程，
# 不 pkill、不 watchfiles（理由见上）。
demo-worker: ## 启动演示 worker（django-q 稳态，不监视文件变化；⑥ 送达的同步/桥接/微信投递全靠它）
	cd backend && $(DEMO_ENV) OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES .venv/bin/python apiSystem/manage.py qcluster

demo-frontend: ## 启动演示前端（Vite 5092，/api 代理到 8004，不自动弹浏览器避免早于后端就绪）
	cd frontend && VITE_PORT=$(DEMO_WEB_PORT) VITE_API_TARGET=http://127.0.0.1:$(DEMO_PORT) pnpm dev -- --no-open

# ── 比赛专用数据集（第二套 mock：与上面那套**并存**，互不覆盖）────────────
# 「并存」的含义：老库 fachuan_demo / media_demo / 5092+8004 原样保留，
# 这套新数据落在 fachuan_match_demo / media_match_demo / 5095+8005 / Redis db14，
# 两套可以同时起，靠端口区分；`make match-demo` 打印入口。
# 为什么库名是 fachuan_match_demo 而不是 fachuan_demo_match：演示接口的唯一闸门是
# `db_name.endswith("_demo")`（demo_litigation_service.ensure_demo_db），后缀必须留在最后。
MATCH_DB ?= fachuan_match_demo
MATCH_PORT ?= 8005
MATCH_WEB_PORT ?= 5095
MATCH_MEDIA_ROOT ?= $(CURDIR)/backend/apiSystem/media_match_demo
MATCH_ENV = DB_NAME=$(MATCH_DB) MEDIA_ROOT=$(MATCH_MEDIA_ROOT) REDIS_URL=redis://127.0.0.1:6379/14 DJANGO_Q_CLUSTER_NAME=fachuan_match

match-demo: ## 打印「比赛专用」数据集的启动顺序
	@echo "$(GREEN)比赛专用演示栈$(NC)：前端 $(MATCH_WEB_PORT) → 后端 $(MATCH_PORT) → 库 $(MATCH_DB)"
	@echo "  终端 1：make match-demo-seed    # 预置比赛点单数据（RESET=1 清库重建）"
	@echo "  终端 2：make match-demo-backend # 后端 $(MATCH_PORT)"
	@echo "  终端 3：make match-demo-worker  # worker（db14 / 队列 fachuan_match）"
	@echo "  终端 4：make match-demo-frontend# 前端 $(MATCH_WEB_PORT)"
	@echo "  开演前：make match-demo-check   # 只读体检：种子包未切分 / 复用任务在 / 归档 PDF 在"
	@echo "  预生成：make match-demo-archive # 提前生成归档文件夹 + 5-Final 完整卷宗（演示时不用现场点「生成」）"

match-demo-archive: ## 预生成比赛演示的归档产物（1~5 号 docx/pdf + 5-Final 完整卷宗；慢，需 LibreOffice）
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_archive --generate

match-demo-check: ## 开演前 10 秒只读体检（起跑线是否干净：种子包未切分 / 无残留上传 / 复用任务在 / 归档 PDF 在）
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py check_demo_match_show

match-demo-seed: ## 预置「比赛专用」数据（RESET=1 清库重建；FINAL=1 连终态集一起铺——彻底复原必须带它）
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match $(if $(RESET),--reset,) $(if $(filter 1 true yes,$(FINAL)),--final,)

# 基线 seed 刻意不铺"终态集"（避免 6 个补充项目等干扰），但 17 步剧本仍要演终态。
# 这 8 条命令专补那部分缺失，全部幂等、只写 *_demo 库，所以**比赛前随便重跑几次都安全**。
match-demo-seed-extra: ## 补比赛演示的终态细节（一张网凭证/归档产物/回传核对/财务/邮箱/证据文件/案件材料/保全询价/注入靶材料包）
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_ai
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_ops
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_archive
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_verify
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_finance
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_inbox
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_casefiles
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_evidence_files
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_guarantee
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_courtdocs
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py seed_demo_match_injection

match-demo-up: ## 缺什么起什么（后端/比赛 worker/前端，幂等；开演前先跑这一条）
	@bash scripts/match_demo_up.sh

match-demo-guard: ## 守护后端/worker（死了 10 秒内补起来；前台跑，Ctrl-C 停）
	@bash scripts/match_demo_guard.sh

match-demo-rebuild: ## 彻底重建演示库（清库 + 终态集 + 复位第 1 幕；≈90 秒；控制台也有同名按钮）
	cd backend/apiSystem && $(MATCH_ENV) ../.venv/bin/python manage.py rebuild_demo_match
	$(MAKE) match-demo-check

match-demo-backend: ## 启动比赛专用后端（$(MATCH_PORT)）
	cd backend && $(MATCH_ENV) PORT=$(MATCH_PORT) $(MAKE) run-port

match-demo-worker: ## 启动比赛专用 worker（db14 稳态，不 pkill、不 watchfiles）
	cd backend && $(MATCH_ENV) OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES .venv/bin/python apiSystem/manage.py qcluster

match-demo-frontend: ## 启动比赛专用前端（Vite $(MATCH_WEB_PORT) → $(MATCH_PORT)）
	cd frontend && VITE_PORT=$(MATCH_WEB_PORT) VITE_API_TARGET=http://127.0.0.1:$(MATCH_PORT) pnpm dev -- --no-open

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
# 它不属于上面那个公网栈：make stop / make start 不管它，停起用下面的独立目标。
wechat-helper-build: ## 编译微信投递二进制到 scripts/wechat/bin/（产物不入库，装服务前先跑）
	@bash scripts/wechat/build.sh

wechat-helper-start: ## 启动微信投递 helper（plist 未安装时先跑 bash deploy/install.sh）
	@launchctl bootstrap gui/$(shell id -u) $(HOME)/Library/LaunchAgents/com.user.fachuan-wechat-helper.plist 2>/dev/null && echo "✓ wechat-helper 已启动" || echo "- 启动失败或已在运行，检查: launchctl list | grep wechat-helper"

wechat-helper-stop: ## 停止微信投递 helper（bootout 注销；直接 kill 会被 KeepAlive 拉活）
	@launchctl bootout gui/$(shell id -u)/com.user.fachuan-wechat-helper 2>/dev/null && echo "✓ 已停止 wechat-helper" || echo "- wechat-helper 本就不在运行"

wechat-helper-restart: ## 重启微信投递 helper（换了二进制或脚本后必跑）
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-wechat-helper

wechat-helper-status: ## 看微信投递 helper 是否装载 + 探活
	@launchctl list | grep -F com.user.fachuan-wechat-helper || echo "- com.user.fachuan-wechat-helper 未加载（首次: bash deploy/install.sh）"
	@curl -sf --noproxy '*' --max-time 3 http://127.0.0.1:8014/healthz && echo "" || echo "- 探活失败（日志: $(HOME)/Library/Logs/fachuan-wechat-helper.log）"

wechat-helper-health: ## 探活微信投递 helper（GET /healthz）
	@curl -sf --noproxy '*' --max-time 3 http://127.0.0.1:8014/healthz; echo ""

wechat-helper-logs: ## 跟随微信投递 helper 日志（tail -f）
	@tail -f $(HOME)/Library/Logs/fachuan-wechat-helper.log

e2e-ui-action: ## 真机自证：无头浏览器 + MCP 真调，跑一遍 confirm/guarded 四条链路（需 5090/8002/8011 在跑）
	cd backend && env -u PYTHONHOME -u PYTHONPATH DB_NAME=fachuan_dev .venv/bin/python ../scripts/e2e/ui_action_smoke.py --require

q: ## 启动 Django-Q 任务队列（文件变化自动重启）
	cd backend && $(MAKE) qcluster-dev

install-hooks: ## 安装 git pre-push hook（推送前自动运行本地 CI）
	@ln -sf ../../scripts/pre-push .git/hooks/pre-push
	@chmod +x scripts/pre-push
	@echo "$(GREEN)✓ pre-push hook 已安装$(NC)"
	@echo "  推送时将自动运行 'make ci'，失败则阻止推送。"
	@echo "  跳过: git push --no-verify"

# ============================================================
# 公网栈（nginx + gunicorn，app.xlaw.top；详见 deploy/README.md）
# ============================================================

publish: ## 发布公网栈（前端构建 + collectstatic，构建即生效）
	@bash deploy/publish.sh

prod-restart: ## 重启公网后端 key-broker + gunicorn + qcluster（发布后端代码后执行）
	@bash scripts/ensure_postgres.sh
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-key-broker 2>/dev/null || true
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-gunicorn
	@launchctl kickstart -k gui/$(shell id -u)/com.user.fachuan-qcluster
	@echo "$(GREEN)✓ key-broker + gunicorn + qcluster 已重启$(NC)"

stop: ## 停止公网栈服务（停后 app.xlaw.top 返回 502；重启 Mac 会自启）
	@for svc in nginx gunicorn qcluster key-broker; do \
		launchctl bootout gui/$(shell id -u)/com.user.fachuan-$$svc 2>/dev/null && echo "✓ 已停止 $$svc" || echo "- $$svc 本就不在运行"; \
	done
	@echo "$(YELLOW)公网栈已停止。注意：直接 kill 进程会被 KeepAlive 立即拉活，停止必须用本命令（bootout 注销）$(NC)"

start: ## 启动公网栈服务（plist 未安装时先跑 bash deploy/install.sh）
	@bash scripts/ensure_postgres.sh
	@for svc in key-broker nginx gunicorn qcluster; do \
		launchctl bootstrap gui/$(shell id -u) $(HOME)/Library/LaunchAgents/com.user.fachuan-$$svc.plist 2>/dev/null && echo "✓ 已启动 $$svc" || echo "- $$svc 启动失败或已在运行，检查: launchctl list | grep fachuan"; \
	done
	@echo "$(GREEN)公网栈已启动$(NC)"

prod-logs: ## 跟随公网栈日志（key-broker + gunicorn + nginx + qcluster）
	@tail -f $(HOME)/Library/Logs/fachuan-key-broker.log $(HOME)/Library/Logs/fachuan-gunicorn.log $(HOME)/Library/Logs/fachuan-nginx-error.log $(HOME)/Library/Logs/fachuan-qcluster.log

# ── Cloudflare Tunnel（app/mac/orca.xlaw.top + 法院短信转发入口；掉线时全站 Error 1033）──
tunnel-check: ## 一条命令自检隧道：/ready + 活跃连接 + 边缘域名解析是否被 fake-ip 污染
	@printf 'ready(20241): '; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:20241/ready && echo "$(GREEN)OK$(NC)" || echo "$(YELLOW)DOWN → make tunnel-restart$(NC)"
	@printf 'ingress:      '; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:5091/ && echo "$(GREEN)nginx 5091 OK$(NC)" || echo "$(YELLOW)nginx 未响应$(NC)"
	@printf 'edge dns:     '; ip=$$(dig +short region1.v2.argotunnel.com | head -n1); case "$$ip" in 198.18.*) echo "$(YELLOW)$$ip 是 CorpLink fake-ip（见 docs/10-运维 11.10）$(NC)";; "") echo "$(YELLOW)解析失败$(NC)";; *) echo "$(GREEN)$$ip$(NC)";; esac
	@printf 'watchdog:     '; launchctl list | grep -q com.user.fachuan-tunnel-watchdog && echo "$(GREEN)已装载$(NC)" || echo "$(YELLOW)未装载 → bash deploy/install.sh$(NC)"

tunnel-status: ## 看隧道活跃连接 + 看门狗最近动作
	@cloudflared tunnel info $$(awk '/^tunnel:/{print $$2}' $(HOME)/.cloudflared/config.yml) 2>&1 | tail -n 5
	@echo "--- 看门狗日志（尾 5 行）---"
	@tail -n 5 $(HOME)/Library/Logs/fachuan-tunnel-watchdog.log 2>/dev/null || echo "- 无日志（未装载或尚未触发）"

tunnel-restart: ## 重启 cloudflared 隧道（公网入口断约 10s；文档见 docs/10-运维 11.8）
	@launchctl kickstart -k gui/$(shell id -u)/com.user.cloudflared-fachuan 2>/dev/null && echo "$(GREEN)✓ cloudflared 已重启$(NC)" || echo "$(YELLOW)! plist 未装载？检查 launchctl list | grep cloudflared$(NC)"
	@sleep 8; curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:20241/ready && echo "$(GREEN)✓ 隧道已就绪$(NC)" || echo "$(YELLOW)! 8s 内未就绪，跑 make tunnel-status 看日志$(NC)"

tunnel-logs: ## 跟随 cloudflared + 看门狗日志
	@tail -f $(HOME)/.cloudflared/tunnel.log $(HOME)/Library/Logs/fachuan-tunnel-watchdog.log

# ── 每日备份（launchd com.user.fachuan-backup，每天 02:30；安装: bash deploy/install.sh）──
backup: ## 立刻跑一次备份（pg_dump + media 全量包 + 云端同步；云端失败即非 0 退出）
	@bash scripts/backup-db.sh --cloud

backup-status: ## 查看每日备份任务是否已装载 + 最近的备份文件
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
	@echo "推送前建议:  make ci-full"
	@echo "日常开发:    make ci"
	@echo "安装 hook:   make install-hooks"
	@echo "启动服务:    make frontend / make backend / make q"

.PHONY: help ci ci-full ci-backend ci-frontend ci-backend-full install-hooks frontend backend q publish prod-restart stop start prod-logs backup backup-status mcp mcp-status mcp-logs mcp-verify mcp-fingerprint mcp-bluegreen mcp-if-stale broker broker-stop broker-status broker-logs broker-health e2e-ui-action guardrails approval-parity changelog-new wechat-helper-build wechat-helper-start wechat-helper-stop wechat-helper-restart wechat-helper-status wechat-helper-health wechat-helper-logs
