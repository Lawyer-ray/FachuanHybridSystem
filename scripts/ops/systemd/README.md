# systemd 单元模板（Ubuntu 生产部署）

这里放的是**模板**，不是可直接安装的 unit：每个文件里有占位符，由
`scripts/ops/install_systemd.sh` 渲染成真实路径后再装进 `/etc/systemd/system`。

| 文件 | 作用 |
| --- | --- |
| `fachuan-web.service` | Django ASGI（uvicorn），绑 `127.0.0.1:8002`，对外由 nginx 反代 |
| `fachuan-qcluster.service` | Django-Q 集群（`manage.py qcluster`），异步任务/OCR |
| `fachuan-key-broker.service` | 中央 LLM Key Broker（`python -m apps.core.llm.broker`） |
| `fachuan-mcp.service` | 共享 MCP（`FACHUAN_MCP_TRANSPORT=streamable-http`） |
| `fachuan-backup.service` | 一次性备份（`scripts/backup-db.sh --cloud`） |
| `fachuan-backup.timer` | 每天 02:30 触发备份，`Persistent=true` |

占位符：`@REPO@`（仓库根绝对路径）、`@PYTHON@`（`$REPO/backend/.venv/bin/python`）、
`@USER@`（运行服务的系统用户）。渲染只替换非注释行，所以模板头部注释里的占位符说明在装好的
unit 里依然可读。

```bash
bash scripts/ops/install_systemd.sh --print        # 预览渲染结果（不安装）
bash scripts/ops/install_systemd.sh --dry-run      # 渲染到临时目录 + systemd-analyze verify
sudo bash scripts/ops/install_systemd.sh           # 安装到 /etc/systemd/system 并 enable --now
```

完整步骤（nginx 示例、`.env` 建议、PostgreSQL 宿主调优）见仓库根 `INSTALL.md` §3.7。
