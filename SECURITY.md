# 安全政策（Security Policy）

> 适用仓库：[Lawyer-ray/FachuanHybridSystem](https://github.com/Lawyer-ray/FachuanHybridSystem)（法穿SI Copilot）
> 最后更新：2026-12-27

法穿SI 是**私有化部署、数据自持**的办案系统：代码公开，数据留在部署方自己的机器与数据库里。我们欢迎安全研究者以善意方式帮助发现问题，并会在下面约定的范围内响应与修复。

## 支持的版本

| 版本 | 是否接收漏洞报告并修复 |
|:--|:--|
| `main` 分支最新提交 | ✅ |
| 最新 changelog 版本（以 `changelog/` 目录下最新条目为准；截稿时为 `v27.64.0`） | ✅ |
| 更早的历史版本 / 分叉版本 | ❌ 请先升级到最新 `main` 复测；旧版本问题只在最新代码仍存在时处理 |

本项目按 `changelog/` 快速迭代，不维护长期支持（LTS）分支；不对外提供预编译的正式安装包，私有化部署请自行从最新 `main` 构建。

## 报告漏洞（唯一主渠道）

**请使用 GitHub 私密漏洞报告（Private Vulnerability Reporting / Security Advisories）：**

👉 <https://github.com/Lawyer-ray/FachuanHybridSystem/security/advisories/new>

- **不要**在公开 issue、PR、讨论区或社交媒体披露漏洞细节、PoC 或受影响数据。
- 如果私密报告入口暂时不可用（例如仓库设置尚未打开），请通过 GitHub 私信维护者 [@Lawyer-ray](https://github.com/Lawyer-ray) 说明来意，或通过其他 GitHub 私密渠道联系维护者；不要在公开区透露细节。

一份有帮助的报告通常包含：

- 受影响组件（后端 API / MCP 工具 / Agent 审批链 / 某端原生客户端 / 前端）
- 版本或提交（`git rev-parse HEAD`）与部署方式（Docker Compose / 本地 / systemd）
- 复现步骤与最小 PoC（请只使用**自建实例与虚构数据**）
- 实际影响与利用前提（需要登录？需要管理员？需要本地访问？）
- 如果你愿意，可以附上建议的修复方向

## 响应流程与 SLA

| 阶段 | 目标时间 |
|:--|:--|
| 确认收到 | 72 小时内 |
| 初步评估（是否受理、严重度、影响范围） | 7 天内 |
| 修复 | 视严重度：严重 / 高危尽快处理（目标 30 天内）；中低危按排期（目标 90 天内），或与报告人协商披露时间 |

- 确认受理后会在 GitHub Security Advisory 草稿中同步进展；修复合并后在 advisory 中公开致谢（除非你希望匿名）。
- 如你已申请 CVE，我们可配合提供受影响版本、修复版本与描述。
- 本项目是个人 / 小团队维护的开源项目，SLA 是尽力约定的目标；如果延期，我们会先告知你，而不是静默搁置。

## 范围

### 在范围内

- 后端 REST API（`backend/apps/**`、`backend/apiSystem/**`）：认证、会话 / 令牌、水平与垂直越权、对象级权限、下载票据、批量接口
- 共享 MCP 服务（`backend/mcp_server/**`，默认 :8011）：身份透传与验签、工具鉴权、SSRF / 出站请求守卫、文件读取、提示注入导致的越权或数据外带
- Agent 运行时与审批链：工具风险分级、审批闸门（fail-closed）、跨会话 / 跨用户审批台账、会话归属
- 上传与文档解析：PDF / Office / 图片 / 压缩包的解析、预览、转换与归档（路径穿越、XXE、Zip 炸弹、命令注入、模板注入等）
- 前端 Web（React SPA）：存储型 / 反射型 XSS、CSRF、敏感信息泄露
- 原生客户端（`native/apple`、`native/android`、`native/linux`、`native/windows`）：WebView / WebView2 / WebKit 桥接、`fachuan://` 深链、本地凭证存储、Web Tab、通知 / 分享入口
- 本仓库自带 CI 与开发工具链（`backend/devtools/**`、`.github/**`）中的安全缺陷（例如可导致密钥泄露或门禁被绕过）
- 依赖库已公开的 CVE，**当本项目存在实际可利用路径**时（例如守卫可被绕过、默认配置暴露）

### 不在范围内（通常不受理）

为避免噪声，以下类型一般不受理，除非你能证明其在本项目**默认配置**下造成实际安全影响：

- **设计内行为**：部署方以管理员身份自行配置的 MCP 工具 / 工作流 / 外部 URL / 模型端点 / 文件夹绑定路径；用户自己电脑上的本地调试模式；无认证的本地单机试用模式
- **部署配置问题**：弱密码、把后端 / MCP / 调试端口直接暴露公网、未配 HTTPS、反向代理或防火墙误配、`.env` 被第三方读取、宿主机已被入侵
- **依赖库已公开的 CVE**：由 Dependabot / `pip-audit` / Trivy 跟踪修复；仅扫描器报告版本号、无本项目可利用路径的不受理
- **无实际利用的 best-practice 加固建议**：缺少 CSP / HSTS / X-Frame-Options 等安全响应头、cookie 标记、版本号暴露。注：本项目 CSP 在非 DEBUG 默认强制执行（`CONTENT_SECURITY_POLICY_ENFORCE=0` 可退回 Report-Only；`/admin/` 仍靠独立 admin 策略、默认留空），仅报告「缺少 CSP 头」不受理；能证明绕过或实际利用的 XSS 在范围内
- **自 XSS**（用户在自己输入框粘贴脚本只影响自己）、需要受害者主动安装恶意软件、已取得同机或同账号权限后的提权
- **测试数据 / 文档示例 / 测试夹具**中的虚构信息、公开的测试密钥占位符
- **社会工程**、钓鱼邮件、针对维护者个人的攻击
- **拒绝服务 / 压力测试**：对生产实例或他人实例做 DoS、高并发、目录爆破；仅理论上的资源耗尽且无 PoC 的不受理
- 自动化扫描器直接输出、未经验证的报告；拼写错误、失效链接等功能性问题（请走普通 issue）

## 安全研究 / 红队测试约定

- 只在**你自己部署的实例**上测试，或取得部署方明确授权的实例；不要访问、下载、修改真实用户数据或他人的案件 / 当事人材料。
- 使用虚构数据；不要上传真实当事人材料。
- 不要做拒绝服务（DoS）、压力测试、大规模扫描、社会工程或物理入侵。
- 遵守最小影响原则：拿到访问即停，不留后门；访问到的数据不外传，并在报告后删除。
- 请先给我们修复与发布的时间，不要公开披露细节；修复后由 GitHub Security Advisory 协调公开（一般 90 天内，可与报告人协商提前或延后）。

## 致谢

确认有效的报告会在 [GitHub Security Advisories](https://github.com/Lawyer-ray/FachuanHybridSystem/security/advisories) 和 / 或本文件致谢中署名（可匿名）。当前暂无公开致谢名单。

## 安全基线（现状一句话）

仓库内置 `pre-commit` 钩子（`backend/devtools/security_guard.py` 敏感 / 隐私正则，以及依赖本机后端 LLM 池的本地 `llm-privacy-guard`；detect-secrets 只读基线）、PR CI 的确定性隐私门禁（`security_guard.py --check privacy`，无密钥、无 LLM）、CodeQL 与告警门禁、`pip-audit` 依赖审计（豁免带复评日期）、bandit 静态扫描、Trivy 镜像扫描、GitHub secret scanning 与 push protection 等多层门禁；CI 端不运行 LLM 隐私复审（无可用外部 LLM 通道，原 `privacy-review-llm.yml` 已撤除）；历史安全修复记录见 `changelog/` 中安全相关条目。

## 威胁模型与安全架构

系统的资产、信任边界、入口清单、OWASP LLM Top 10 (2025) / MCP 规范安全要点的缓解映射，以及剩余风险与后续计划，见仓库根目录 **[THREAT_MODEL.md](./THREAT_MODEL.md)**（含 OpenSSF Scorecard 首轮复盘与 DAST 首次运行验证附录）。

- 想理解「某类攻击在本项目里被什么拦住、证据在哪」：先看 `THREAT_MODEL.md` §4。
- 想找「已知未闭环的安全缺口」：见 `THREAT_MODEL.md` §5。
- 报告漏洞前先确认是否属于本文「范围」内的可受理项。
