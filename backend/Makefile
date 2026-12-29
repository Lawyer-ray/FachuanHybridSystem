# 法律事务管理系统 - Backend Makefile
# ============================================================

check: lint typecheck ## 运行所有检查

# ============================================================
# GitHub CI 镜像检查（与 .github/workflows/backend-ci.yml 同步）
# ============================================================

# Mypy 门禁文件列表：唯一来源 devtools/mypy_curated_gate.txt
# （CI curated gate / Makefile / scripts/ci-local.sh 三处都读同一份，
# 结构测试 tests/ci/structure/test_static_scope_mcp_server.py 防漂移）
MYPY_CURATED_GATE = $(shell grep -Ev '^[[:space:]]*(\#|$$)' $(dir $(lastword $(MAKEFILE_LIST)))devtools/mypy_curated_gate.txt)

MYPY_STRICT_GATE = \
	$(MYPY_CURATED_GATE) \
	apps/organization/services/access/organization_access_policy.py

MYPY_EXTRA_GATE = \
	apps/core/security/auth.py \
	apps/core/infrastructure/throttling.py \
	apps/core/infrastructure/cache.py \
	apps/core/middleware/request_id.py \
	apps/core/middleware/security.py \
	apps/organization/services/auth/auth_service.py \
	plugins/court_automation/token/cache_manager.py

ci-check: ## 完整镜像 GitHub CI backend job（推送前必跑，覆盖远端全部检查）
	@echo "$(GREEN)=== GitHub CI 完整镜像预检 ===$(NC)"
	@echo ""
	@echo "🔒 [1/13] 敏感信息扫描 (security guard)..."
	@CI_BASE=$$(git rev-parse --abbrev-ref @{u} 2>/dev/null | sed 's|origin/||' || true); \
	if [ -z "$$CI_BASE" ] || ! git rev-parse "$$CI_BASE" &>/dev/null; then CI_BASE="main"; fi; \
	CI_MERGE_BASE=$$(git merge-base HEAD "$$CI_BASE" 2>/dev/null || true); \
	if [ -n "$$CI_MERGE_BASE" ]; then \
		$(PYTHON) devtools/security_guard.py --check sensitive --mode range --base "$$CI_MERGE_BASE" --head HEAD; \
	else \
		echo "  ⚠️  无基准 commit，跳过"; \
	fi
	@echo "🧹 [2/13] 仓库卫生检查 (repository hygiene)..."
	@banned=$$(git ls-files | grep -E '(^|/)(\.DS_Store|__pycache__/|[^/]+\.pyc)$$' || true); \
	if [ -n "$$banned" ]; then echo "  ❌ 发现禁止追踪的文件:"; echo "$$banned"; exit 1; fi
	@env_tracked=$$(git ls-files | grep -E '(^|/)\.env(\.[^/]+)?$$' | grep -v -E '(^|/)\.env\.example$$' || true); \
	if [ -n "$$env_tracked" ]; then echo "  ❌ 发现已追踪的 .env 文件:"; echo "$$env_tracked"; exit 1; fi
	@media_tracked=$$(git ls-files backend/media backend/apiSystem/media 2>/dev/null | grep -v '\.gitkeep$$' || true); \
	if [ -n "$$media_tracked" ]; then echo "  ❌ 发现已追踪的 media 文件:"; echo "$$media_tracked"; exit 1; fi
	@venv_tracked=$$(git ls-files | grep -E '^(backend/)?(\.venv|venv(311|312)?)/' || true); \
	if [ -n "$$venv_tracked" ]; then echo "  ❌ 发现已追踪的虚拟环境文件:"; echo "$$venv_tracked"; exit 1; fi
	@forbidden_binary=$$(git ls-files | grep -Ei '^(backend/(apps|apiSystem|scripts)/|scripts/).*\.(onnx|mp4|zip)$$' || true); \
	if [ -n "$$forbidden_binary" ]; then echo "  ❌ 发现禁止追踪的二进制文件:"; echo "$$forbidden_binary"; exit 1; fi
	@echo "  ✅ 通过"
	@echo "🔧 [3/13] Python 编译检查 (compileall)..."
	@$(PYTHON) -m compileall -q apps apiSystem mcp_server
	@echo "🔍 [4/13] Ruff (changed files)..."
	@CHANGED=$$(bash devtools/changed_files.sh); \
	if [ -z "$$CHANGED" ]; then \
		echo "  无变更 Python 文件，跳过"; \
	else \
		$(PYTHON) -m ruff check $$CHANGED --config ruff.toml; \
	fi
	@echo "🔍 [5/13] Ruff (core + apiSystem + mcp_server)..."
	@$(PYTHON) -m ruff check apps/core apiSystem mcp_server --config ruff.toml
	@echo "🔍 [6/13] Mypy (changed files)..."
	@CHANGED=$$(bash devtools/changed_files.sh); \
	if [ -z "$$CHANGED" ]; then \
		echo "  无变更 Python 文件，跳过"; \
	else \
		PYTHONPATH=apiSystem:. $(PYTHON) -m mypy --config-file=mypy.ini --follow-imports=silent $$CHANGED; \
	fi
	@echo "🔍 [7/13] Mypy (curated gate)..."
	@PYTHONPATH=apiSystem:. $(PYTHON) -m mypy --config-file=mypy.ini --follow-imports=silent $(MYPY_CURATED_GATE)
	@echo "🔍 [7b/13] Mypy (apps + mcp_server 全量门，基线 0 错)..."
	@PYTHONPATH=apiSystem:. $(PYTHON) -m mypy --config-file=mypy.ini apps mcp_server
	@echo "🧪 [8/13] 结构测试 (structure smoke)..."
	$(TEST_ENV) $(PYTEST) tests/ci/structure/ -q --no-header --no-cov $(ARGS)
	@echo "🧪 [9/13] 单元测试 (unit)..."
	$(TEST_ENV) $(PYTEST) tests/ci/unit/ -q --no-cov $(ARGS)
	@echo "🏥 [10/13] Smoke check (minimal)..."
	@$(TEST_ENV) $(MANAGE) smoke_check --skip-admin --skip-websocket --skip-q
	@echo "🔐 [11/13] 依赖安全审计 (pip-audit)..."
	@$(PYTHON) -m pip_audit --ignore-vuln CVE-2026-3219 --ignore-vuln CVE-2026-6357 --ignore-vuln CVE-2026-42304
	@echo "🛡️ [12/13] 静态安全扫描 (bandit)..."
	@$(PYTHON) -m bandit -r apps mcp_server -q -ll -x "*/migrations/*,*/static/*,*/staticfiles/*,*/media/*,*/venv*/*,*/htmlcov/*"
	@echo "📎 [13/13] Pre-commit hooks (changed files)..."
	@CI_BASE=$$(git rev-parse --abbrev-ref @{u} 2>/dev/null | sed 's|origin/||' || true); \
	if [ -z "$$CI_BASE" ] || ! git rev-parse "$$CI_BASE" &>/dev/null; then CI_BASE="main"; fi; \
	CI_MERGE_BASE=$$(git merge-base HEAD "$$CI_BASE" 2>/dev/null || true); \
	if [ -n "$$CI_MERGE_BASE" ]; then \
		PRE_FILES=$$(git diff --name-only --diff-filter=ACMRT --ignore-submodules=all "$$CI_MERGE_BASE" HEAD | grep -E '^backend/' || true); \
		if [ -z "$$PRE_FILES" ]; then \
			echo "  无变更文件，跳过"; \
		else \
			( ROOT=$$(git rev-parse --show-toplevel) && cd "$$ROOT" && \
			  for f in $$PRE_FILES; do [ -f "$$f" ] || { echo "  pre-commit 入参不存在: $$f"; exit 1; }; done && \
			  FACHUAN_PRE_COMMIT_RANGE_BASE="$$CI_MERGE_BASE" FACHUAN_PRE_COMMIT_RANGE_HEAD=HEAD \
			  $(abspath $(PYTHON)) -m pre_commit run --config .pre-commit-config.yaml --files $$PRE_FILES ); \
		fi; \
	else \
		echo "  ⚠️  无基准 commit，跳过"; \
	fi
	@echo ""
	@echo "$(GREEN)✅ GitHub CI 镜像预检全部通过! 可以放心推送了$(NC)"

ci-check-full: ## 完整 CI 镜像 + 远端独立 Job（coverage 门槛 + 全量 mypy 门禁）
	$(MAKE) ci-check
	@echo ""
	@echo "$(GREEN)=== 扩展检查（远端独立 Job 镜像） ===$(NC)"
	@echo "🔍 [E1] Mypy (strict gate)..."
	@PYTHONPATH=apiSystem:. $(PYTHON) -m mypy --config-file=mypy.ini --follow-imports=silent $(MYPY_STRICT_GATE)
	@echo "🔍 [E2] Mypy (extra gate)..."
	@PYTHONPATH=apiSystem:. $(PYTHON) -m mypy --config-file=mypy.ini --follow-imports=silent $(MYPY_EXTRA_GATE)
	@echo "🧪 [E3] 集成测试 (integration)..."
	$(TEST_ENV) $(PYTEST) tests/ci/integration/ -q --no-cov $(ARGS)
	@echo "🧪 [E4] Property-based 测试..."
	$(TEST_ENV) HYPOTHESIS_PROFILE=default $(PYTEST) tests/ci/property/ -q --no-cov $(ARGS)
	@echo "📊 [E5] 单元测试覆盖率门槛 (≥85%)..."
	$(TEST_ENV) $(PYTEST) -c pytest.ini \
		-o addopts="--import-mode=importlib -q --tb=short --strict-markers --timeout=60" \
		--reuse-db \
		--cov=apps.cases.services.case.case_admin_export_bridge \
		--cov=apps.cases.services.case.case_contract_export_bridge \
		--cov=apps.contracts.services.contract.admin_workflows.clone_workflow \
		--cov=apps.client.services.text_parser \
		--cov=apps.enterprise_data.services.clients.api_key_pool \
		--cov-report=term-missing --cov-fail-under=85 \
		tests/ci/unit/
	@echo "📊 [E6] 全局覆盖率基线 (≥78%)..."
	$(TEST_ENV) $(PYTEST) -c pytest.ini \
		-o addopts="--import-mode=importlib -q --tb=short --strict-markers --timeout=60" \
		--reuse-db \
		--cov=apps \
		--cov-report=term-missing --cov-fail-under=78 \
		tests/ci/unit/
	@echo ""
	@echo "$(GREEN)✅ 完整 CI 镜像 + 扩展检查全部通过!$(NC)"

.PHONY: help install run test migrate pg-ready shell lint clean ci-check ci-check-full qcluster-dev pdf-split-sweep redis-cli redis-status redis-reset

# 默认 Python 和虚拟环境
VENV_DIR ?= .venv
UV := uv
PYTHON := $(VENV_DIR)/bin/python
PYTEST := $(VENV_DIR)/bin/pytest
MANAGE := $(PYTHON) apiSystem/manage.py
UVICORN := $(VENV_DIR)/bin/uvicorn
WATCHFILES := $(VENV_DIR)/bin/watchfiles
PORT ?= 8002
# 安全审计 C-21：开发服务器默认只绑回环；需要局域网直连时显式 `make run-dev DEV_HOST=0.0.0.0`
# （开发栈无认证，仅限可信网络；Android 真机联调优先 adb reverse，无需 LAN）。
DEV_HOST ?= 127.0.0.1
# macOS watchfiles 默认走 FSEvents（不再强制轮询）；需要回退轮询：RUN_DEV_FORCE_POLLING=true make run-dev
RUN_DEV_FORCE_POLLING ?= false
RUN_DEV_POLL_DELAY_MS ?= 300
QCLUSTER_DEV_FORCE_POLLING ?= false
QCLUSTER_DEV_POLL_DELAY_MS ?= 300
QCLUSTER_WATCH_PATHS ?= apps apiSystem plugins

# 数据库配置（默认 PostgreSQL，可通过 DB_ENGINE=sqlite 切换）
DB_ENGINE ?= postgresql
DATABASE_PATH ?=
DB_NAME ?= fachuan_dev
DB_USER ?= postgres
DB_PASSWORD ?= postgres
DB_HOST ?= 127.0.0.1
DB_PORT ?= 5432

# 测试数据库配置
TEST_DB_ENGINE ?= postgresql
TEST_DB_PATH ?= /tmp/fachuan_pytest.sqlite3
TEST_DB_NAME ?= fachuan_test
TEST_DB_USER ?= postgres
TEST_DB_PASSWORD ?= postgres
TEST_DB_HOST ?= 127.0.0.1
TEST_DB_PORT ?= 5432

export DB_ENGINE DATABASE_PATH DB_NAME DB_USER DB_PASSWORD DB_HOST DB_PORT

# 颜色定义
GREEN := \033[0;32m
YELLOW := \033[0;33m
NC := \033[0m # No Color

TEST_ENV = DJANGO_DEBUG=1 DB_ENGINE=$(TEST_DB_ENGINE) DATABASE_PATH=$(TEST_DB_PATH) DB_NAME=$(TEST_DB_NAME) DB_USER=$(TEST_DB_USER) DB_PASSWORD=$(TEST_DB_PASSWORD) DB_HOST=$(TEST_DB_HOST) DB_PORT=$(TEST_DB_PORT) PYTHONPATH=apiSystem:.

help: ## 显示帮助信息
	@echo "$(GREEN)法律事务管理系统 - Backend$(NC)"
	@echo ""
	@echo "可用命令:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  $(YELLOW)%-15s$(NC) %s\n", $$1, $$2}'

# ============================================================
# 安装和配置
# ============================================================

install: ## 安装生产依赖
	$(UV) sync --no-dev

install-dev: ## 安装全部依赖（含 dev + test）
	$(UV) sync

venv: ## 创建虚拟环境
	$(UV) venv $(VENV_DIR) --python 3.12
	@echo "$(GREEN)虚拟环境已创建，请运行: source $(VENV_DIR)/bin/activate$(NC)"

# ============================================================
# 开发服务器
# ============================================================

run: migrate ## 启动开发服务器 (默认端口 8002, 使用 uvicorn, 可通过 PORT=8003 修改)
	cd apiSystem && ../$(UVICORN) apiSystem.asgi:application --host $(DEV_HOST) --port $(PORT) --no-access-log

run-dev: migrate ## 启动开发服务器 (热重载：macOS 默认走 FSEvents；回退轮询用 RUN_DEV_FORCE_POLLING=true；默认只绑 127.0.0.1，局域网需 DEV_HOST=0.0.0.0)
	cd apiSystem && WATCHFILES_FORCE_POLLING=$(RUN_DEV_FORCE_POLLING) WATCHFILES_POLL_DELAY_MS=$(RUN_DEV_POLL_DELAY_MS) ../$(UVICORN) apiSystem.asgi:application --host $(DEV_HOST) --port $(PORT) --reload --reload-delay 0.5 --reload-dir ../apps --reload-dir ../plugins --reload-dir . --reload-include '*.html' --no-access-log

run-port: migrate ## 启动开发服务器 (自定义端口, 使用 PORT=8001)
	cd apiSystem && ../$(UVICORN) apiSystem.asgi:application --host $(DEV_HOST) --port $(PORT) --no-access-log

# ============================================================
# 数据库
# ============================================================

migrate: pg-ready ## 运行数据库迁移
	$(MANAGE) migrate

pg-ready: ## 确保 PostgreSQL 可连接（自愈中断关机残留的 postmaster.pid，见 scripts/ensure_postgres.sh）
	@bash ../scripts/ensure_postgres.sh

makemigrations: ## 创建迁移文件
	$(MANAGE) makemigrations

migrations: makemigrations migrate ## 创建并运行迁移

showmigrations: ## 显示迁移状态
	$(MANAGE) showmigrations

resetdb: ## 重置数据库 (危险!)
	@echo "$(YELLOW)警告: 这将删除所有数据!$(NC)"
	@read -p "确认继续? [y/N] " confirm && [ "$$confirm" = "y" ]
	@if [ "$(DB_ENGINE)" = "sqlite" ]; then \
		rm -f apiSystem/db.sqlite3; \
		$(MANAGE) migrate; \
	elif [ "$(DB_ENGINE)" = "postgresql" ]; then \
		$(MANAGE) flush --noinput; \
		$(MANAGE) migrate; \
	else \
		echo "$(YELLOW)未知 DB_ENGINE=$(DB_ENGINE)，使用 flush + migrate 兜底$(NC)"; \
		$(MANAGE) flush --noinput; \
		$(MANAGE) migrate; \
	fi
	@echo "$(GREEN)数据库已重置 (DB_ENGINE=$(DB_ENGINE))$(NC)"

# ============================================================
# 用户管理
# ============================================================

superuser: ## 创建超级用户
	$(MANAGE) createsuperuser

# ============================================================
# 测试
# ============================================================

test: ## 运行测试
	$(TEST_ENV) $(PYTEST) tests/ci -v --tb=short $(ARGS)

test-cov: ## 运行测试 (带覆盖率)
	$(TEST_ENV) $(PYTEST) tests/ci -v --tb=short --cov=apps --cov-report=html --cov-report=term

test-fast: ## 快速测试 (不显示详情)
	$(TEST_ENV) $(PYTEST) tests/ci -q

test-unit: ## 运行单元测试
	$(TEST_ENV) $(PYTEST) tests/ci/unit -v --tb=short $(ARGS)

test-integration: ## 运行集成测试
	$(TEST_ENV) $(PYTEST) tests/ci/integration -v --tb=short $(ARGS)

test-property: ## 运行 Property-Based Tests
	$(TEST_ENV) $(PYTEST) tests/ci/property -v --tb=short $(ARGS)

test-structure: ## 运行结构验证测试
	$(TEST_ENV) $(PYTEST) tests/ci/structure -v --tb=short --no-cov $(ARGS)

test-admin: ## 运行 Admin 测试
	$(TEST_ENV) $(PYTEST) tests/ci/unit -v --tb=short -k "admin" $(ARGS)

# ============================================================
# 代码质量
# ============================================================

RUFF_RATCHET_PATHS = \
	apps/core/security/scrub.py \
	apps/core/infrastructure/cache.py \
	apps/automation/models/token.py \
	apps/automation/services/automation_service_adapter.py \
	apps/automation/services/scraper/core/token_service.py \
	plugins/court_automation/token/cache_manager.py \
	apps/automation/services/token/history_recorder.py \
	apps/automation/services/token/token_acquisition_orchestrator.py \
	apps/automation/services/token/trigger_reasons.py \
	apps/client/services/wiring.py \
	apps/chat_records/services/wiring.py \
	apps/core/services/wiring.py \
	apps/core/services/conversation_service.py \
	apps/core/services/cause_court_initialization_service.py \
	apps/core/services/court_tokens/baoquan_token_service.py \
	apps/litigation_ai/services/wiring.py \
	apps/litigation_ai/agent/factory.py \
	apps/litigation_ai/agent/llm_provider.py \
	apps/litigation_ai/agent/middleware.py \
	apps/litigation_ai/chains/document_type_parse_chain.py \
	apps/litigation_ai/chains/litigation_draft_chain.py \
	apps/litigation_ai/chains/litigation_goal_intake_chain.py \
	apps/litigation_ai/chains/user_choice_parse_chain.py

lint-ratchet: ## 代码检查（仅棘轮路径）
	$(PYTHON) -m ruff check $(RUFF_RATCHET_PATHS) --config ruff.toml

lint: ## 全量代码检查 apps/ + mcp_server/
	$(PYTHON) -m ruff check apps mcp_server --config ruff.toml

lint-full: lint ## 全量代码检查（lint 别名）

format: ## 格式化代码（black 已退役，统一 ruff format；line-length=120 沿用 ruff.toml）
	# *.md 在 ruff.toml 的 extend-exclude 里排除了：ruff format 会把 README 里的 ```python
	# 代码块当源码重排（把对齐示例压成单空格），而 CI / pre-commit 的 ruff-format
	# 钩子只作用于 \.py$。若不排除，make format 会持续把文档改坏而 CI 却看不见。
	$(PYTHON) -m ruff format apps mcp_server --config ruff.toml
	# isort 参数必须与 .pre-commit-config.yaml 的 isort 钩子完全一致（--profile=black --line-length=120），
	# 否则两条链路对同一个 import 块的排序结论不同，会遇到「本地 format 完 pre-commit 又改回去」。
	$(PYTHON) -m isort apps mcp_server --profile=black --line-length=120

typecheck-ratchet: ## 类型检查（仅棘轮路径）
	PYTHONPATH=apiSystem:. $(PYTHON) -m mypy \
		apps/core/infrastructure/throttling.py \
		apps/core/middleware_request_id.py \
		apps/core/exceptions_handlers.py \
		apps/core/httpx_clients.py \
		apps/core/config/django_runtime.py \
		apps/core/protocols/common/__init__.py \
		apps/core/dto/auth.py \
		apps/core/llm/config.py \
		apps/core/llm/service.py \
		apps/core/llm/router.py \
		apps/core/llm/backends/base.py \
		apps/core/services/wiring.py \
		apps/core/services/system_config_service.py \
		apps/core/security/secret_codec.py \
		apps/core/dependencies/automation_sms.py \
		apps/core/security/scrub.py \
		apps/automation/services/document/document_processing_service_adapter.py \
		apps/automation/services/token/trigger_reasons.py \
		apps/automation/services/scraper/core/token_service.py \
		apps/cases/services/case/case_service.py \
		apps/contracts/services/contract/contract_service_adapter.py \
		apps/organization/services/org_access_computation_service.py \
		apps/organization/services/wiring.py \
		--follow-imports=silent \
		--config-file mypy.ini

typecheck: ## 全量类型检查 apps/ + mcp_server/
	PYTHONPATH=apiSystem:. $(PYTHON) -m mypy apps mcp_server --config-file mypy.ini

typecheck-full: typecheck ## 全量类型检查（typecheck 别名）

check: lint typecheck ## 运行所有检查

# ============================================================
# Django 工具
# ============================================================

shell: ## Django Shell
	$(MANAGE) shell

dbshell: ## 数据库 Shell
	$(MANAGE) dbshell

collectstatic: ## 收集静态文件
	$(MANAGE) collectstatic --noinput

# ============================================================
# 后台任务
# ============================================================

# OBJC_DISABLE_INITIALIZE_FORK_SAFETY 必须在解释器启动前设置（libobjc 在 main 前读取），
# 运行时设置无效；作为 apps/core/apps.py spawn patch 的兜底
qcluster: migrate ## 启动 Django-Q 任务队列（与 Django Web 启动顺序不限）
	@pkill -9 -f 'python.*manage.py qcluster' 2>/dev/null || true
	@sleep 1
	OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES $(MANAGE) qcluster

qcluster-start: migrate ## 启动 Django-Q 并处理待处理任务（与 Django Web 启动顺序不限）
	@pkill -9 -f 'python.*manage.py qcluster' 2>/dev/null || true
	@sleep 1
	$(MANAGE) process_pending_tasks --reset
	OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES $(MANAGE) qcluster

qcluster-dev: migrate ## 启动 Django-Q（文件变化自动重启）
	@echo "$(GREEN)启动 qcluster-dev: 检测 Python 文件变化后自动重启 qcluster$(NC)"
	@echo "$(YELLOW)监听目录: $(QCLUSTER_WATCH_PATHS)$(NC)"
	@echo "$(YELLOW)⚠️  注意：改任何 .py 都会强制重启 worker（正在跑的任务会被中断）。$(NC)"
	@echo "$(YELLOW)    跑长任务（如大 PDF 拆分）时请改用 'make qcluster'——它不监视文件变化。$(NC)"
	@echo "$(YELLOW)    被中断的任务会卡在 processing，可用 'make pdf-split-sweep' 自查/拯救。$(NC)"
	@WATCHFILES_FORCE_POLLING=$(QCLUSTER_DEV_FORCE_POLLING) WATCHFILES_POLL_DELAY_MS=$(QCLUSTER_DEV_POLL_DELAY_MS) OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES $(WATCHFILES) --target-type command --filter python --ignore-paths ".venv,node_modules,.git,__pycache__,media,staticfiles,logs,htmlcov,.pytest_cache" "$(MANAGE) qcluster" $(QCLUSTER_WATCH_PATHS)

pdf-split-sweep: ## 自查并拯救卡死的 PDF 拆分任务（--dry-run 只看不救）
	$(MANAGE) sweep_stale_pdf_splits $(if $(DRY),--dry-run,)

process-tasks: ## 处理待处理的爬虫任务
	$(MANAGE) process_pending_tasks

process-tasks-reset: ## 重置卡住任务并处理待处理任务
	$(MANAGE) process_pending_tasks --reset

process-tasks-dry: ## 显示待处理任务（不执行）
	$(MANAGE) process_pending_tasks --dry-run

# ============================================================
# 爬虫测试
# ============================================================

test-court-login: ## 测试法院"一张网"登录
	$(PYTHON) apps/automation/tests/test_court_zxfw_login.py

check-admin: ## 检查 Admin 配置是否正确
	$(PYTHON) scripts/check_admin_config.py

# ============================================================
# Token 管理
# ============================================================

token-example: ## 运行 Token 使用示例
	$(PYTHON) scripts/example_use_token.py

test-token: ## 测试 Token 服务
	PYTHONPATH=apiSystem:. $(PYTEST) apps/automation/tests/test_token_service.py -v

migrate-token: ## 执行 Token 相关的数据库迁移
	$(MANAGE) migrate automation
	@echo "$(GREEN)Token 数据库迁移完成$(NC)"

debug-token: ## 调试 Token 捕获问题
	$(PYTHON) scripts/debug_token_capture.py

# ============================================================
# 清理
# ============================================================

clean: ## 清理临时文件
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -delete
	find . -type d -name ".pytest_cache" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name ".DS_Store" -delete
	rm -rf htmlcov/
	rm -rf .coverage
	@echo "$(GREEN)清理完成$(NC)"

clean-logs: ## 清理日志文件
	rm -f logs/*.log
	@echo "$(GREEN)日志已清理$(NC)"

# ============================================================
# Docker (可选)
# ============================================================

docker-build: ## 构建 Docker 镜像
	docker build -t lawfirm-backend .

docker-run: ## 运行 Docker 容器
	docker run -p 8000:8000 lawfirm-backend

# ============================================================
# Redis（本地开发需要 Redis 时使用）
# ============================================================

REDIS_HOST ?= 127.0.0.1
REDIS_PORT ?= 6379

redis-cli: ## 连接 Redis CLI
	redis-cli -h $(REDIS_HOST) -p $(REDIS_PORT)

redis-status: ## 检查 Redis 连通性和信息
	@redis-cli -h $(REDIS_HOST) -p $(REDIS_PORT) ping 2>/dev/null && echo "Redis OK" || echo "Redis 不可达"
	@redis-cli -h $(REDIS_HOST) -p $(REDIS_PORT) info memory 2>/dev/null | grep used_memory_human || true

redis-reset: ## 清除 Redis 中本项目的缓存键（仅开发用！）
	@echo "$(YELLOW)警告: 这将清除 lawfirm:* 前缀的所有缓存键$(NC)"
	@read -p "确认继续? [y/N] " confirm && [ "$$confirm" = "y" ]
	redis-cli -h $(REDIS_HOST) -p $(REDIS_PORT) --scan --pattern "lawfirm:*" | xargs -r redis-cli -h $(REDIS_HOST) -p $(REDIS_PORT) del
	@echo "$(GREEN)lawfirm:* 缓存键已清除$(NC)"

# ============================================================
# 健康检查
# ============================================================

health: ## 检查服务健康状态
	@curl -sf http://localhost:$(PORT)/health/ && echo " OK" || echo "服务未运行"

health-detail: ## 详细健康检查
	@curl -sf http://localhost:$(PORT)/health/ && echo " OK (db connected)" || echo "服务未运行或数据库不可用"

# ============================================================
# 国际化 (i18n)
# ============================================================

messages: ## 提取翻译字符串，生成 .po 文件
	cd apiSystem && ../$(PYTHON) manage.py makemessages -l en -l zh_Hans --ignore='.venv/*' --ignore='venv312/*'

compilemessages: ## 编译 .po 为 .mo 文件
	cd apiSystem && ../$(PYTHON) manage.py compilemessages
