# 未归档变更记录碎片（`changelog/unreleased/`）

所有并行开发分支与 PR 在这里新增变更记录，**不再直接在 PR 里分配 `vX.Y.Z` 顺延号**。

## 为什么这样做

- **零冲突**：每次执行 `make changelog-new` 生成带 UTC 时间戳与随机后缀的唯一文件名（`YYYYMMDD-HHMMSS-<line>-<rand6>.md`），任意数量的并行 worktree、多台开发机、多个 PR 并发合入均不会撞路径。
- **零跳号**：PR 不抢占顺延号，合入顺序与废弃分支再也不会在 `main` 上留下补丁空洞或跳过的次版本。
- **单点按序编号**：需要归档编号时，在独立分支运行 `make changelog-pack`（可先 `DRY_RUN=1` 预览），脚本基于 `origin/main` 当前最大号把本目录内全部碎片按时间顺序连续迁入 `changelog/v{主}/v{主}.{次}/v{主}.{次}.{补丁}.md`，满 `.10` 自动进位到下一 minor 的 `.0`。

## 常用命令

```bash
# 1. 在功能分支写一条变更碎片（与代码同一次提交）
make changelog-new LINE=workbench TITLE='一句话说清这版做了什么'

# 2. 需要批量编号归档时（单独提归档 PR）
make changelog-pack DRY_RUN=1   # 预览映射
make changelog-pack             # 执行迁移并回写标题版本号
```
