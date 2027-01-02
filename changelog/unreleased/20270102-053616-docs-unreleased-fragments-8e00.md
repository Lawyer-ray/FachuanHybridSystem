# 修复 v27.150 跳号并改用 changelog/unreleased 碎片归档机制

> **线**：docs

## 一句话

将 `main` 上因 PR #1237 跳过的 `v27.151.0` 归位为 `v27.150.0`，并将 changelog 工作流改造为「PR 写 `changelog/unreleased/` 唯一碎片 + 单点 `make changelog-pack` 按序编号 + `backend-ci.yml` 强制覆盖 `changelog/**`」，从机制上同时消除跳号与并行冲突。

## 前端

- 无改动。

## 后端

- **修复当前跳号**：将原 `v27.151.0` 归位为 `changelog/v27/v27.150/v27.150.0.md` 并同步标题。
- **碎片生成器**：重写 `scripts/changelog-new.sh`，取消本地 `refs/changelog-alloc/*` 预占与跨线强制 `--new-line`，改为在 `changelog/unreleased/` 生成 `<YYYYMMDD-HHMMSS>-<line>[-<slug>]-<hex>.md` 唯一碎片。
- **单点归档编号器**：新增 `scripts/changelog-pack.sh` 与 `Makefile` 的 `make changelog-pack`（支持 `DRY_RUN=1` / `NEW_MINOR=1`），基于 `HEAD ∪ origin/main` 严格按时间序连续编号（逢 `.10` 自动进位到下一 minor `.0`）并回写标题与路径引用。
- **堵住 CI 漏检**：`.github/workflows/backend-ci.yml` 的 `pull_request.paths` 与 `push.paths` 纳入 `changelog/**` 与 `scripts/changelog-*.sh`（同步更新 `.github/scripts/merge_gate.py` 文档），不再允许仅改脚本/文档+changelog 的 PR 经 `merge-gate` 跳过 `test_changelog_layout.py`。
- **结构守卫升级**：`backend/tests/ci/structure/test_changelog_layout.py` 放行 `changelog/unreleased/` 并新增碎片格式守卫、`backend-ci.yml` 触发面守卫、跳次版本对账自证以及 `changelog-new` + `changelog-pack` 端到端回归测试。

## 已知限制

- 归档编号（`make changelog-pack`）需在独立 PR 中单点执行；历史未合入旧分支若仍直接添加了 `v27.X.Y.md`，可继续用 `make changelog-renumber` 重排或改写为 `changelog/unreleased/` 碎片。

## 验收方式

```bash
cd backend
env -u PYTHONHOME -u PYTHONPATH DB_NAME=test_fachuan_dev .venv/bin/pytest tests/ci/structure/test_changelog_layout.py tests/ci/structure/test_merge_gate_workflow.py -v --no-cov
node ../scripts/check-guardrails-wired.mjs
```
