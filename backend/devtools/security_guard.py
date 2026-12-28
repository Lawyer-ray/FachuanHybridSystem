"""Pre-commit / CI guardrails for sensitive patterns and diff-based checks."""

from __future__ import annotations

import argparse
import ast
import functools
import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

SOURCE_DIR_PREFIXES = (
    "backend/apps/",
    "backend/apiSystem/",
    "backend/mcp_server/",  # D-BENCHMARK §2.6：MCP 工具面/身份/审批闸门是运行时源码，凭证类检查必须覆盖
    "backend/scripts/",
    "scripts/",
)
FORBIDDEN_BINARY_EXTENSIONS = (".onnx", ".mp4", ".zip")
FORBIDDEN_PRIVATE_PATH_PREFIXES = (
    "backend/plugins/weike_api_private/",
    "backend/apps/legal_research/services/sources/weike_api_private/",
    "backend/apps/legal_research/services/sources/weike/api_private/",
)
#: 豁免本脚本检查的行内标记。注意**不含** `# nosec`：那是 bandit/ruff-S 的告警豁免记号
#: （"这行无 B308"），与此处的隐私/凭证门禁无关——2026-12-27 安全审计实测，任意新增行
#: 带 `# nosec` 就会跳过全部敏感与隐私检查，等于给门禁开了个无审计后门。
#:
#: 2026-12-27 安全复测 R2-13 收窄信任边界：这两类标记**不再无条件跳过检查**。
#: 标记只在「消息内容与 base 版本里同一条存量行完全一致」时生效（见
#: `_marker_allowance_error` / `_base_lines`）；PR 新增文件或新增行带标记一律失败，
#: 且必须按类别使用：隐私标记只豁免隐私正则，凭证标记只豁免凭证字面量。
ALLOWLIST_MARKERS = (
    "pragma: allowlist secret",
    "allowlist secret",
    "privacy-allow",
)

#: 隐私豁免标记（用拼接避免门禁自身扫描本文件的新增行时命中标记）。
PRIVACY_ALLOW_MARKER = "privacy" + "-allow"
#: 凭证字面量豁免标记（detect-secrets 约定；只豁免凭证检查，不放行隐私）。
CREDENTIAL_ALLOW_MARKERS = ("pragma: " + "allow" + "list secret", "allow" + "list secret")


#: bandit 专用的豁免记号：只供识别，**不**参与本脚本的放行判断（旧实现误把它放进
#: ALLOWLIST_MARKERS，导致 `# nosec` 可静默放行隐私/凭证新增行）。
BANDIT_ONLY_MARKERS = ("# nosec",)
PLACEHOLDER_PATTERN = re.compile(
    r"(?i)(example|sample|dummy|placeholder|changeme|redacted|masked|测试|示例|演示|虚构|占位|\*\*\*|xxxx)"
)
# 隐私扫描跳过的文件（按文件名匹配，仓库根 / backend 子目录两种 cwd 都能命中）：
# 生成物内容由代码决定且会整体重生成，行级标记放不进去；案由种子是最高法公开词库，
# 「××诉××」是案由命名法不是真实案名
PRIVACY_SKIP_BASENAMES = ("openapi.json", "api-schema.d.ts", "seed_causes_of_action.json")
# 公开第三方（爬取目标 / SDK 厂商 / 自家律所），不是当事人隐私
ALLOWED_ENTITY_NAMES = ("小米科技", "腾讯科技", "阳光财产保险", "上海道律", "金诚同达")
CN_ID_PATTERN = re.compile(r"\b[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx]\b")
CN_ID_BODY_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
CN_ID_CHECK_CHARS = "10X98765432"
CN_MOBILE_PATTERN = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)")
CN_LANDLINE_PATTERN = re.compile(r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")
# 统一社会信用代码（18 位，GB 32100）；首二位是登记管理部门/机构类别
USCC_PATTERN = re.compile(r"(?<![0-9A-Za-z])[159Y][1239][0-9A-HJ-NPQRTUWXY]{16}(?![0-9A-Za-z])")
USCC_CHARSET = "0123456789ABCDEFGHJKLMNPQRTUWXY"  # pragma: allowlist secret（GB 32100 字符集，非密钥）
USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)
# 法院案号：（20XX）粤01民终NNN号
COURT_CASE_NO_PATTERN = re.compile(
    r"[（(]\s*20\d{2}\s*[）)][\u4e00-\u9fa5]{1,4}?\d{0,5}[\u4e00-\u9fa5]{1,8}[\u4e00-\u9fa5\d]{0,6}号"
)
# 内部案号 / OA 合同号：20XX + 2–4 位大写字母 + 3–5 位数字
INTERNAL_CASE_NO_PATTERN = re.compile(r"(?<![0-9A-Za-z])20\d{2}[A-Z]{2,4}\d{3,5}(?![0-9A-Za-z])")
# 案名（X诉Y… / X与Y…纠纷），两侧任一是「某」式脱敏即放行
# 「诉」前面不能是这些字：「三个非诉场景各配一组」里的「非诉」是否定说法
# （非诉业务 / 非诉线），不是「X诉Y」；「自诉 / 公诉 / 应诉 / 参诉 / 涉诉」同理。
# 原有的「原告名以上/起/败/胜/申结尾」判断只能挡住「上诉」「起诉」这类，
# 挡不住「非诉」——它前面是「三个非」，压根没有这些字。
CASE_NAME_VS_BLOCK_CHARS_BEFORE = "非自公应参涉刑民行"
# 「诉」后面紧跟的形式：「诉前保全 / 诉调对接 / 诉源治理」是程序名词，不是案名
CASE_NAME_VS_BLOCK_CHARS_AFTER = "前中后源调裁讼外"
# 「与」前面不能是这些字：「参与 / 给予 / 赋予 / 授予」里的与是构词成分
CASE_NAME_WITH_BLOCK_CHARS_BEFORE = "参给赋授赠赋"
# 「X与执行不当」里的与是介词（对被申请人…执行不当），「执行」后面若直接跟
# 纠纷 / 仲裁 / 之诉 才是案名
CASE_NAME_WITH_FALSE_TAIL = re.compile(r"^执行[^纠纷仲裁之诉]")

# 案名正则：不覆盖原有行为是硬要求——`X诉Y纠纷` 在任何位置都照旧识别，
# 此前只补了「连接词前一字」与「与→执行」两处白名单，没有引入位置定界。
CASE_NAME_VS_PATTERN = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,24})诉([\u4e00-\u9fa5（）()·、，,]{2,60}?)(?:一案|纠纷|之诉|仲裁|执行)"
)
CASE_NAME_WITH_PATTERN = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,24})与([\u4e00-\u9fa5（）()·、，,]{2,60}?)(?:纠纷|仲裁|之诉)"
)
ANON_NAME_PATTERN = re.compile(r"某|张三|李四|王五|赵六|[甲乙丙丁]方|[A-Za-z]某")
# 公司 / 机构名：甲方运动用品有限公司 放行，佛山市某某有限公司 看是否含「某」
COMPANY_PATTERN = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,24})(?:股份有限公司|有限责任公司|有限公司|集团有限公司|律师事务所|会计师事务所|合伙企业|经营部)"
)
# 解析代码里裸写的后缀字面量（"股份有限公司"）会退化成 body=「股份有限」；
# 文档里「机构名（有限公司 / …」这种枚举写法 body 以标点结尾——都不是公司名
COMPANY_SUFFIX_ARTIFACT_TAILS = ("有限", "公司", "股份", "集团", "责任", "（", "(", "、", "/", "：", ":")
# 完整地址链：省…市…区/县/镇/路…**且继续到门牌号**。
#
# 判定门槛是「门牌级」：到省市区为止属于公开行政区划，不是隐私（LLM 复审提示词
# B/C 条同口径：「只到省市区一级的地名」放行）；只有再往下落到具体楼栋 / 门牌才
# 能定位到自然人。此前只判到「区」就报，导致 `签约地：广东省佛山市南海区。`
# 这种纯辖区表述被拦下——那是合同要素，不是隐私。
#
# 注意：LLM 提示词里写的是「精确到街道门牌」，正则口径不能比它严，
# 否则同一段文本正则拦、大模型放行，两边结论打架。
ADDRESS_PATTERN = re.compile(
    r"[\u4e00-\u9fa5]{1,8}(?:省|自治区)[\u4e00-\u9fa5]{1,8}市[\u4e00-\u9fa5]{1,14}(?:区|县|旗|镇|街道)"
    # 路名与门牌之间几乎总有空格（「南海大道 88 号」），字符类必须放行 \s，
    # 否则整条地址链在空格处断掉——门牌级地址反而判不出，等于放行真实住址。
    r"[\u4e00-\u9fa5\s]{0,20}?(?:路|街|巷|道|村|里)"
    r"[\u4e00-\u9fa5\d\s]{0,10}?(?:\d+\s*号|\d+\s*栋|\d+\s*楼|\d+\s*室|\d+\s*单元)"
)
SENSITIVE_LITERAL_ASSIGN_PATTERN = re.compile(
    r"(?i)\b(?:password|passwd|pwd|token|access[_-]?token|refresh[_-]?token|api[_-]?key|secret(?:[_-]?key)?|authorization|cookie|sessionid)\b"
    r"\s*[:=]\s*['\"][^'\"]{4,}['\"]"
)
BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{12,}\b")
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# ---- 大模型隐私复审：正则看不见的孤立人名 / 无后缀机构名 / 门牌级地址 ----
CJK_PATTERN = re.compile(r"[\u4e00-\u9fa5]")
# kimi 每把 key 限 3 并发；LLMProvider 表可配多把 key，槽位 = Σ(每 key 并发 × key 数)，
# 走后端进程级 KeyPool 轮转，无需自己记账
LLM_PRIVACY_CHUNK_LINES = 40
LLM_PRIVACY_MAX_LINES = 400
LLM_PRIVACY_MAX_CHARS = 24_000
LLM_PRIVACY_LINE_CHARS = 300
#: 单片输出上限。原值 2000 实测会把「先说一段话再给数组」的输出截断在数组中间，
#: 于是整片被判「不是 JSON 数组」→ 静默放行（隐私复审最不该发生的失败方向）。
LLM_PRIVACY_MAX_TOKENS = 3000

LLM_PRIVACY_TIMEOUT_S = 60
LLM_PRIVACY_MAX_SLOTS = 12
# 模型自己在理由里说「应放行 / 虚构 / 示例」的条目不算命中
LLM_REASON_PASS_PATTERN = re.compile(r"放行|虚构|示例")
LLM_PRIVACY_SYSTEM_PROMPT = """你是律所办案系统代码仓库的隐私合规审查员。仓库对外公开，任何真实当事人信息都不得入库。
下面是即将提交的新增文本行，格式「编号|内容」。请找出含有**真实隐私**的行：
A. 自然人姓名：未脱敏的中文全名或外文全名。放行：张某 / 李某某 / 某某式脱敏；张三、李四、王五等通用示例名；测试、示例、演示、虚构语境；公众人物与历史人物；代码标识符与拼音变量名。
B. 公司 / 机构名：未脱敏的具体企业、律师事务所、合作单位全称或可识别简称。放行：含「某」或甲方 / 乙方的虚构名；法院、检察院、仲裁委等公共机关；小米、腾讯、微信、支付宝等知名公开品牌与开源项目。
C. 地址：精确到街道门牌 / 楼栋楼层的地址。放行：只到省市区一级的地名。
D. 其他可直接识别特定个人或案件的信息：律师执业证号、银行卡号、车牌号、把具体当事人组合在一起的案件描述。
不要报告：电话号码、身份证号、法院案号（另有规则检查）；代码、URL、版本号、日期、日志、UI 文案里的功能名词。
只输出一个 JSON 数组，每项为 {"id": 编号整数, "kind": "姓名|机构|地址|其他", "evidence": "原文片段", "reason": "不超过 20 字"}；没有隐私输出 []。不要输出任何其他文字。"""


def _run_git(args: list[str]) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True)
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout


def _parse_added_lines(diff_text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    current_line = 0
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                current_line = int(match.group(1)) - 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current_line += 1
            lines.append((current_line, line[1:]))
            continue
        if line.startswith("-"):
            continue
        current_line += 1
    return lines


def _get_changed_files(mode: str, base: str | None, head: str) -> list[str]:
    root = _repo_root()
    if mode == "staged":
        output = _run_git(["git", "-C", root, "diff", "--cached", "--name-only", "--diff-filter=ACMR"])
    else:
        if not base:
            return []
        output = _run_git(["git", "-C", root, "diff", "--name-only", "--diff-filter=ACMR", f"{base}..{head}"])
    return [line.strip() for line in output.splitlines() if line.strip()]


def _get_added_lines(filepath: str, mode: str, base: str | None, head: str) -> list[tuple[int, str]]:
    root = _repo_root()
    rel = _to_repo_relative(filepath)
    if mode == "all":
        target = Path(root) / rel if rel else Path(filepath)
        try:
            content = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []
        return [(i + 1, line) for i, line in enumerate(content.splitlines())]
    if mode == "staged":
        output = _run_git(["git", "-C", root, "diff", "--cached", "-U0", "--", rel or filepath])
    else:
        if not base:
            return []
        output = _run_git(["git", "-C", root, "diff", f"{base}..{head}", "-U0", "--", rel or filepath])
    return _parse_added_lines(output)


def _resolve_candidates(files: list[str], mode: str, base: str | None, head: str) -> list[str]:
    if files:
        return files
    if mode == "all":
        root = _repo_root()
        return [line.strip() for line in _run_git(["git", "-C", root, "ls-files"]).splitlines() if line.strip()]
    return _get_changed_files(mode, base, head)


def _check_todo(filepath: str, mode: str, base: str | None, head: str) -> list[str]:
    errors: list[str] = []
    for lineno, content in _get_added_lines(filepath, mode, base, head):
        if "TODO" in content or "FIXME" in content:
            errors.append(f"{filepath}:{lineno}: 新增了 TODO/FIXME 标记")
    return errors


#: 宽异常捕获：只按**暂存差异**看净增，不去碰仓库里的历史存量。
#:
#: 为什么不看全仓计数：仓库有一道全局棘轮
#: （``tests/ci/structure/test_exception_ratchet.py``，基线 1602 且**只许下调**），
#: 但它只在跑单测时才发现——而多会话并行改同一分支时，别人提交的宽 except
#: 会把主线顶红，让「谁加的最后没人知道」（2026-11-21 实测：域外法线两处
#: ``except Exception`` 让棘轮 1604 > 1602，卡住所有人的 ``make pr-ready``）。
#: 改成在**提交那一刻**按人按差异拦：本次新增了宽 except 就必须同时删掉一条，
#: 否则先收窄再提交。存量再怎么变都不会被这道钩子打扰。
BROAD_EXCEPT_PATTERN = re.compile(r"^\s*except\s+Exception\b")


#: 宽 except 的「按提交净额」统计：``(新增总数, 删除总数, {文件: [(行号, 内容)]})``。
#:
#: **必须跨文件统计，不能逐文件判**：纯搬移（把一个大文件拆成两个模块）时，旧文件里
#: 删掉的 ``except Exception`` 记在旧文件头上，新文件里原样搬过去的却全算「新增」，
#: 逐文件判就必然假红（2026-11-28 实测：pipeline.py → page_text_extractor.py 拆分，
#: 净额恰好 +5/-5 = 0，但逐文件判把新文件顶红，导致文件拆分这类正常重构被门禁锁死）。
#: 本钩子的意图本来就是「净额不增长」（见 CLAUDE.md「本次新增几条就必须同时删掉几条」），
#: 全仓棘轮 ``tests/ci/structure/test_exception_ratchet.py`` 仍兜底总量，强度不变。
@functools.lru_cache(maxsize=1)
def _repo_root() -> str:
    """仓根绝对路径：diff 里的路径必须与传入的 filepath 用同一基准，否则从
    ``backend/`` 子目录运行时 git 报 ``apps/...`` 而钩子拿到 ``backend/apps/...``，
    比对永不相同（表现为门禁静默放行）。"""
    root = _run_git(["git", "rev-parse", "--show-toplevel"]).strip()
    return root or os.getcwd()


def _to_repo_relative(filepath: str) -> str | None:
    """把调用方给的路径统一成仓根相对（POSIX 分隔）；不在仓内返回 None。

    ``git diff --name-only`` / ``git ls-files``（``-C root``）输出的都是仓根相对
    路径，而 CLI / pre-commit 传入的可能是 cwd 相对（例如在 ``backend/`` 下给
    ``apps/...``）。不统一基准时，subprocess 里的 ``git -C root diff -- 路径`` 会
    被拼成 ``backend/backend/apps/...`` 匹配不到任何文件——门禁静默空扫。
    """
    root = os.path.realpath(_repo_root())
    resolved = os.path.realpath(filepath)
    # git 输出的是仓根相对路径，CLI / pre-commit 传入的可能又是 cwd 相对路径；
    # cwd != 仓根时两者只差一个前缀，以文件（或所在目录）真实存在的那一种为准。
    if not os.path.exists(resolved):
        from_root = os.path.realpath(os.path.join(root, filepath))
        if os.path.exists(from_root) or (
            not os.path.isdir(os.path.dirname(resolved)) and os.path.isdir(os.path.dirname(from_root))
        ):
            resolved = from_root
    try:
        rel = os.path.relpath(resolved, root)
    except ValueError:  # Windows 跨盘符
        return None
    rel = rel.replace("\\", "/")
    if rel == ".." or rel.startswith("../"):
        return None
    return rel


def _broad_except_balance(mode: str, base: str | None, head: str) -> tuple[int, int, dict[str, list[tuple[int, str]]]]:
    root = _repo_root()
    if mode == "staged":
        diff = _run_git(["git", "-C", root, "diff", "--cached", "-U0"])
    elif base:
        diff = _run_git(["git", "-C", root, "diff", f"{base}..{head}", "-U0"])
    else:
        return 0, 0, {}

    added: dict[str, list[tuple[int, str]]] = {}
    removed_total = 0
    current_path = ""
    current_line = 0
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current_path = line[6:].strip()
            continue
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                current_line = int(match.group(1)) - 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current_line += 1
            if BROAD_EXCEPT_PATTERN.match(line[1:]):
                added.setdefault(current_path, []).append((current_line, line[1:].strip()))
            continue
        if line.startswith("-") and not line.startswith("---"):
            if BROAD_EXCEPT_PATTERN.match(line[1:]):
                removed_total += 1

    added_total = sum(len(entries) for entries in added.values())
    return added_total, removed_total, added


def _check_broad_except(filepath: str, mode: str, base: str | None, head: str) -> list[str]:
    """新增宽 ``except Exception`` 而没同时减少一条 → 报错（按**整个提交**净额判）。

    只对 ``backend/apps/**`` 与 ``backend/mcp_server/**`` 生效（测试里的
    ``pytest.raises(Exception)`` 不算，所以按行首 ``except`` 匹配）。

    判净额而不是判本文件：文件拆分/搬移是正常重构，逐文件判会把搬过去的存量
    全部当成新增（见 ``_broad_except_balance`` 的说明）。报错仍只报**本文件**
    新增的那些行，指针不漂。
    """
    normalized = _to_repo_relative(filepath)
    if normalized is None:
        return []
    if not (
        normalized.startswith("apps/")
        or normalized.startswith("mcp_server/")
        or "/apps/" in normalized
        or "/mcp_server/" in normalized
    ):
        return []

    added_total, removed_total, added_by_file = _broad_except_balance(mode, base, head)
    if added_total <= removed_total:
        return []

    mine = added_by_file.get(normalized, [])
    if not mine:
        return []
    return [
        f"{filepath}:{lineno}: 新增宽异常捕获（本次全提交 +{added_total} / -{removed_total}）："
        "换成具体类型，或同时删掉一条旧的（棘轮只许下调）"
        for lineno, _content in mine
    ]


#: 允许 ``print`` 的路径前缀：这些是**命令行验收/诊断工具**，stdout 就是它们的
#: 输出接口。改成 logger 反而会让用法退化（要配 handler 才有输出，且格式变成
#: "INFO: ..."），而它们的使用方式是「跑一遍、把输出贴进验收报告」。
#:
#: 放行 ``scripts/verify_*.py`` 与 ``scripts/perf/*.py``（性能基准 CLI，stdout 就是
#: 它的结果输出接口，同 read-only 诊断脚本的定位）；应用代码（``backend/apps/**``）
#: 里的 print 仍然一律拦下——那里的 print 是「忘了写日志」的代名词，会污染服务端 stdout。
PRINT_ALLOWED_PREFIXES: tuple[str, ...] = ("scripts/verify_", "scripts/perf/")


def _print_allowed(filepath: str) -> bool:
    normalized = filepath.replace("\\", "/")
    # 仓储根相对路径才算；绝对路径先砍到 scripts/ 之后
    idx = normalized.find("scripts/")
    if idx >= 0:
        normalized = normalized[idx:]
    return any(normalized.startswith(prefix) for prefix in PRINT_ALLOWED_PREFIXES)


def _check_print(filepath: str, mode: str, base: str | None, head: str) -> list[str]:
    errors: list[str] = []
    if _print_allowed(filepath):
        return errors
    try:
        source = Path(filepath).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=filepath)
    except (SyntaxError, OSError, UnicodeDecodeError):
        return errors

    added_linenos = {ln for ln, _ in _get_added_lines(filepath, mode, base, head)}
    if not added_linenos:
        return errors

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = ""
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name in ("print", "pprint") and node.lineno in added_linenos:
                errors.append(f"{filepath}:{node.lineno}: 新增了 {name}() 调用，请改用 logger")
    return errors


def _is_forbidden_binary_path(filepath: str) -> str | None:
    normalized = filepath.replace("\\", "/")
    if not any(normalized.startswith(prefix) for prefix in SOURCE_DIR_PREFIXES):
        return None
    lowered = normalized.lower()
    for ext in FORBIDDEN_BINARY_EXTENSIONS:
        if lowered.endswith(ext):
            return ext
    return None


def _check_binary_ext(files: list[str], mode: str, base: str | None, head: str) -> list[str]:
    errors: list[str] = []
    for filepath in _resolve_candidates(files, mode, base, head):
        ext = _is_forbidden_binary_path(filepath)
        if ext:
            errors.append(f"{filepath}: 禁止在源码目录提交 {ext} 文件，请改用制品仓/对象存储")
    return errors


def _check_private_paths(files: list[str], mode: str, base: str | None, head: str) -> list[str]:
    errors: list[str] = []
    for filepath in _resolve_candidates(files, mode, base, head):
        normalized = filepath.replace("\\", "/").lower()
        if any(normalized.startswith(prefix) for prefix in FORBIDDEN_PRIVATE_PATH_PREFIXES):
            errors.append(f"{filepath}: 禁止提交WK私有实现目录（weike_api_private/api_private）")
    return errors


def _has_allowlist_marker(content: str) -> bool:
    lowered = content.lower()
    return any(marker in lowered for marker in ALLOWLIST_MARKERS)


def _has_privacy_allow_marker(content: str) -> bool:
    """行内是否带隐私豁免标记。"""
    return PRIVACY_ALLOW_MARKER in content.lower()


def _has_credential_allow_marker(content: str) -> bool:
    """行内是否带凭证字面量豁免标记（只用于凭证检查，不放行隐私）。"""
    lowered = content.lower()
    return any(marker in lowered for marker in CREDENTIAL_ALLOW_MARKERS)


@functools.lru_cache(maxsize=4096)
def _git_show_lines(ref: str, rel_path: str) -> frozenset[str]:
    """读取 `ref:rel_path` 的 stripped 行集合；不可读返回空集（fail-closed）。"""
    output = _run_git(["git", "-C", _repo_root(), "show", f"{ref}:{rel_path}"])
    return frozenset(line.strip() for line in output.splitlines() if line.strip())


def _base_lines(filepath: str, mode: str, base: str | None) -> frozenset[str]:
    """返回比较基线版本里该文件的 stripped 行集合。

    `staged` 以 HEAD 为基线；`range` 以 `--base` 为基线；`all` 以 HEAD 为基线
    （已提交的存量行可继续沿用标记，未提交/未跟踪的新行不行）。
    """
    rel = _to_repo_relative(filepath) or filepath.replace("\\", "/")
    if mode == "range":
        ref = base or ""
    else:
        ref = "HEAD"
    if not ref:
        return frozenset()
    return _git_show_lines(ref, rel)


def _marker_approved(
    content: str,
    base_lines: frozenset[str],
    *,
    privacy: bool = False,
    secret: bool = False,
) -> bool:
    """行的豁免标记是否在 base 存量行里（R2-13：只认 base 已存在的精确行）。"""
    if content.strip() not in base_lines:
        return False
    if privacy and _has_privacy_allow_marker(content):
        return True
    return bool(secret and _has_credential_allow_marker(content))


def _marker_rejection_note(content: str) -> str:
    """命中敏感/隐私且行内带未登记豁免标记时的附加说明。"""
    if not _has_allowlist_marker(content):
        return ""
    return (
        "（行内豁免标记仅允许沿用 base 版本里已存在的存量行，"
        "新增行/新增文件不得用标记绕过；确属虚构请脱敏或改写为占位符）"
    )


def _unapproved_marker_error(filepath: str, lineno: int, content: str) -> str:
    return f"{filepath}:{lineno}: 新增行使用了未登记的豁免标记{_marker_rejection_note(content)}"


def _audit_allowlisted_marker(filepath: str, lineno: int, content: str, base_lines: frozenset[str]) -> None:
    """把放行的存量豁免标记写入审计输出（谁被豁免、哪一行）。"""
    if not _has_allowlist_marker(content) or content.strip() not in base_lines:
        return
    kinds: list[str] = []
    if _has_privacy_allow_marker(content):
        kinds.append("privacy")
    if _has_credential_allow_marker(content):
        kinds.append("credential")
    sys.stdout.write(f"audit: 存量豁免标记放行（{'+'.join(kinds) or 'marker'}）{filepath}:{lineno}\n")


def _valid_cn_id_checksum(number: str) -> bool:
    """GB 11643 校验位：真实证件号校验位必然合法，乱造的测试假数据基本过不了。"""
    body, check = number[:17], number[17].upper()
    total = sum(int(c) * w for c, w in zip(body, CN_ID_BODY_WEIGHTS))
    return CN_ID_CHECK_CHARS[total % 11] == check


def _valid_uscc_checksum(number: str) -> bool:
    """GB 32100 统一社会信用代码校验位（ISO 7064 MOD 31,3）。"""
    values = [USCC_CHARSET.index(c) for c in number[:17].upper()]
    total = sum(v * w for v, w in zip(values, USCC_WEIGHTS))
    return USCC_CHARSET[(31 - total % 31) % 31] == number[17].upper()


def _is_anonymized(name: str) -> bool:
    """当事人名是否已脱敏：张某 / 某公司 / 甲方 / 张三 这类放行。"""
    return bool(ANON_NAME_PATTERN.search(name)) or bool(PLACEHOLDER_PATTERN.search(name))


# 案名前面常有的定界：引号 / 括号 / 句读 / 冒号 / 行首。真实案名几乎都跟在
# 这些符号后面；用它把「本案系「张三」这种贪婪前缀切掉。
_CASE_NAME_TRIM_DELIMS = "「」『』“”\"'（）()《》【】[]、，,。；;：:·| \t"


def _trim_case_name_prefix(
    pattern: re.Pattern[str],
    content: str,
    start: int,
    end: int,
    plaintiff: str,
    defendant: str,
) -> tuple[str, str, int] | None:
    """把贪婪吃进来的无关前缀切掉，返回 (原告, 被告, 新起点) 或 None（跳过）。

    只在「切完更像案名」时才切，判断依据是**离定界符的距离**：案名起点应紧贴
    上一个定界符，而不是浮在句子中间。这样位置不定界的原行为不会退化——

      · 引号内的 `本案系「甲某诉乙某纠纷」` → 切出「甲某」，起点紧跟引号
      · 紧跟行首的 `甲某诉乙某纠纷` → 本就在最左，无需切
      · `某非诉业务……` 这类词内乱切 → 连接词守卫先拦下，到不了这里
    """
    last_delim = max((content.rfind(ch, 0, start) for ch in _CASE_NAME_TRIM_DELIMS), default=-1)
    # 已经在定界符之后 / 行首：无需切
    if start - last_delim <= 1 and (last_delim >= 0 or start == 0):
        return plaintiff, defendant, start
    if last_delim < 0:
        return plaintiff, defendant, start
    trimmed_candidate = content[last_delim + 1 : end]
    for trimmed in pattern.finditer(trimmed_candidate):
        if trimmed.start() != 0:
            continue
        new_plaintiff = trimmed.group(1)
        new_defendant = trimmed.group(2)
        if not new_plaintiff or not new_defendant:
            continue
        return new_plaintiff, new_defendant, last_delim + 1
    # 切不出更贴定界符的案名：保留原样（宁可多报，不可漏报）
    return plaintiff, defendant, start


def _case_name_hit(content: str) -> str | None:
    """X诉Y… / X与Y…纠纷，两侧都不是脱敏名 → 疑似真实案名。"""
    for pattern in (CASE_NAME_VS_PATTERN, CASE_NAME_WITH_PATTERN):
        already_kept: list[int] = []
        for match in pattern.finditer(content):
            plaintiff, defendant = match.group(1), match.group(2)
            # 贪婪吃进的无关前缀：真实案名几乎总在引号 / 括号 / 句读之后，或直接
            # 起于行首。若在原告名内部还能找到一个 `[定界符] + X诉Y` 的更窄切法，
            # 以更窄的为准——「本案系「张三诉李四…」」的原告应是「张三」，
            # 不是「本案系「张三」。只在更窄切法**更接近定界符**时切换，
            # 保证位置不定界的原行为不退化成漏报。
            trimmed = _trim_case_name_prefix(
                pattern,
                content,
                match.start(),
                match.end(),
                plaintiff,
                defendant,
            )
            if trimmed is None:
                continue
            plaintiff, defendant, start = trimmed
            if start in already_kept:
                continue
            already_kept.append(start)
            # 「上诉」「起诉」「败诉」里的诉不是案名连接词
            if plaintiff.endswith(("上", "起", "败", "胜", "申")):
                continue
            if pattern is CASE_NAME_VS_PATTERN:
                # 「非诉」「自诉」「公诉」「应诉」「参诉」「涉诉」：不是 X诉Y
                if plaintiff and plaintiff[-1] in CASE_NAME_VS_BLOCK_CHARS_BEFORE:
                    continue
                # 「诉前保全」「诉调对接」：诉 后面不是当事人
                if defendant and defendant[0] in CASE_NAME_VS_BLOCK_CHARS_AFTER:
                    continue
            else:
                # 「参与 / 给予 / 授予」：与 是构词成分
                if plaintiff and plaintiff[-1] in CASE_NAME_WITH_BLOCK_CHARS_BEFORE:
                    continue
                # 「X与执行不当」：与 后面是介词短语，不是当事人
                if CASE_NAME_WITH_FALSE_TAIL.match(defendant):
                    continue
            defendant_head = re.split(r"[、，,]", defendant)[0]
            if not _is_anonymized(plaintiff) and not _is_anonymized(defendant_head):
                return f"疑似真实案名「{plaintiff}诉{defendant_head}…」，请改为「张某诉某公司」式脱敏"
    return None


def _privacy_hit(content: str) -> str | None:
    """单行隐私检测，返回给用户看的拒绝原因；None = 放行。"""
    for match in CN_ID_PATTERN.finditer(content):
        if _valid_cn_id_checksum(match.group(0)):
            return "检测到疑似真实身份证号（校验位合法），请脱敏或改为校验位不合法的假数据"
    if CN_MOBILE_PATTERN.search(content) and not PLACEHOLDER_PATTERN.search(content):
        return "检测到疑似手机号，请脱敏或改为占位符（如 138****1234），确属假数据可在行尾加 privacy-allow 标记"
    if CN_LANDLINE_PATTERN.search(content) and not PLACEHOLDER_PATTERN.search(content):
        return "检测到疑似座机号，请脱敏，确属假数据可在行尾加 privacy-allow 标记"
    if EMAIL_PATTERN.search(content) and not PLACEHOLDER_PATTERN.search(content):
        return "检测到疑似邮箱地址，请脱敏或改为占位符"
    for match in USCC_PATTERN.finditer(content):
        if _valid_uscc_checksum(match.group(0)):
            return "检测到疑似统一社会信用代码（校验位合法），请脱敏"
    if COURT_CASE_NO_PATTERN.search(content):
        return "检测到疑似法院案号，请脱敏（如（20XX）粤01民初某某号）"
    if INTERNAL_CASE_NO_PATTERN.search(content):
        return "检测到疑似内部案号/OA 合同号，请脱敏"
    case_hit = _case_name_hit(content)
    if case_hit:
        return case_hit
    for match in COMPANY_PATTERN.finditer(content):
        name = match.group(0)
        body = match.group(1)
        if body.endswith(COMPANY_SUFFIX_ARTIFACT_TAILS):
            continue
        if any(allowed in name for allowed in ALLOWED_ENTITY_NAMES):
            continue
        if not _is_anonymized(name):
            return f"疑似真实公司/机构名「{name}」，请改为「某公司 / 甲方公司」式虚构名"
    if ADDRESS_PATTERN.search(content) and not PLACEHOLDER_PATTERN.search(content):
        return "检测到疑似完整地址（省市区链），请脱敏"
    return None


def _check_sensitive(files: list[str], mode: str, base: str | None, head: str) -> list[str]:
    errors: list[str] = []
    for filepath in _resolve_candidates(files, mode, base, head):
        normalized = _to_repo_relative(filepath) or filepath.replace("\\", "/")
        # 锁文件：自动生成、体量大，两种检查都跳过
        if normalized.endswith((".lock", "uv.lock", "poetry.lock", "Pipfile.lock")):
            continue
        in_source_dir = any(normalized.startswith(prefix) for prefix in SOURCE_DIR_PREFIXES)
        # 凭证类（Bearer / 密钥字面量）只盯运行时源码目录；全库凭证由 detect-secrets 兜底
        # 隐私类（姓名/案名/证件号/电话/案号/公司/地址）扫全部入库文件——
        # changelog、docs、前端、测试都泄漏过；存量行不阻塞，只拦新增行（棘轮式）
        skip_privacy = Path(normalized).name in PRIVACY_SKIP_BASENAMES
        base_lines: frozenset[str] = frozenset()
        base_loaded = False
        for lineno, content in _get_added_lines(filepath, mode, base, head):
            has_marker = _has_allowlist_marker(content)
            if has_marker and not base_loaded:
                base_lines = _base_lines(filepath, mode, base)
                base_loaded = True
            approved_privacy = has_marker and _marker_approved(content, base_lines, privacy=True)
            approved_credential = has_marker and _marker_approved(content, base_lines, secret=True)
            if has_marker and (approved_privacy or approved_credential):
                _audit_allowlisted_marker(filepath, lineno, content, base_lines)
            unapproved_marker = has_marker and not (approved_privacy or approved_credential)
            line_flagged = False
            if in_source_dir and not approved_credential:
                if BEARER_PATTERN.search(content):
                    errors.append(
                        f"{filepath}:{lineno}: 检测到 Bearer Token 字符串，请移除{_marker_rejection_note(content)}"
                    )
                    line_flagged = True
                elif SENSITIVE_LITERAL_ASSIGN_PATTERN.search(content) and not PLACEHOLDER_PATTERN.search(content):
                    errors.append(
                        f"{filepath}:{lineno}: 检测到密码/Token 关键词字面量赋值，请改为环境变量或密钥管理"
                        f"{_marker_rejection_note(content)}"
                    )
                    line_flagged = True
            if not line_flagged and not skip_privacy and not approved_privacy:
                hit = _privacy_hit(content)
                if hit:
                    errors.append(f"{filepath}:{lineno}: {hit}{_marker_rejection_note(content)}")
                    line_flagged = True
            if unapproved_marker and not line_flagged:
                errors.append(_unapproved_marker_error(filepath, lineno, content))
    return errors


def _check_privacy(files: list[str], mode: str, base: str | None, head: str) -> list[str]:
    """确定性隐私门禁（D-BENCHMARK §2.9）：只跑隐私正则，不含凭证模式。

    ``backend-ci.yml`` 的 ``privacy-review`` job 在 pull_request 上跑这一模式（无密钥、
    无需 LLM）：姓名/案名/证件号/电话/案号/公司/地址在新增行里出现即失败。
    这是本仓**唯一**的 CI 隐私门禁：CI 端 LLM 隐私复审（受信事件 workflow
    ``privacy-review-llm``，先后用 claude CLI 与 GitHub Models）因无可用外部 LLM 通道
    （GitHub Models 实测返回非 JSON、owner 无 secret）已整体撤除，CI 不再宣称 LLM 复审。
    本地 pre-commit 的 ``llm-privacy`` 模式走后端 LLM 池，不属 CI。

    豁免标记仅对 base 版本里已存在的存量行生效（R2-13）；新增行的标记直接失败，
    且凭证标记不再能放行隐私命中。
    """
    errors: list[str] = []
    for filepath in _resolve_candidates(files, mode, base, head):
        normalized = _to_repo_relative(filepath) or filepath.replace("\\", "/")
        if normalized.endswith((".lock", "uv.lock", "poetry.lock", "Pipfile.lock")):
            continue
        if Path(normalized).name in PRIVACY_SKIP_BASENAMES:
            continue
        base_lines: frozenset[str] = frozenset()
        base_loaded = False
        for lineno, content in _get_added_lines(filepath, mode, base, head):
            has_marker = _has_allowlist_marker(content)
            if has_marker and not base_loaded:
                base_lines = _base_lines(filepath, mode, base)
                base_loaded = True
            approved_privacy = has_marker and _marker_approved(content, base_lines, privacy=True)
            if approved_privacy:
                _audit_allowlisted_marker(filepath, lineno, content, base_lines)
                continue
            hit = _privacy_hit(content)
            if hit:
                errors.append(f"{filepath}:{lineno}: {hit}{_marker_rejection_note(content)}")
            elif has_marker:
                errors.append(_unapproved_marker_error(filepath, lineno, content))
    return errors


# ---- 大模型隐私复审 ----


def _collect_llm_privacy_lines(files: list[str], mode: str, base: str | None, head: str) -> list[tuple[str, int, str]]:
    """送审候选：有中文、未带豁免标记的新增行（纯代码 / URL / 数字行不含人名机构名，不送省 token）。"""
    out: list[tuple[str, int, str]] = []
    for filepath in _resolve_candidates(files, mode, base, head):
        normalized = filepath.replace("\\", "/")
        if normalized.endswith((".lock", "uv.lock", "poetry.lock", "Pipfile.lock")):
            continue
        if Path(normalized).name in PRIVACY_SKIP_BASENAMES:
            continue
        base_lines: frozenset[str] | None = None
        for lineno, content in _get_added_lines(filepath, mode, base, head):
            if not CJK_PATTERN.search(content):
                continue
            if _has_privacy_allow_marker(content):
                if base_lines is None:
                    base_lines = _base_lines(filepath, mode, base)
                if content.strip() in base_lines:
                    continue
            out.append((filepath, lineno, content.strip()[:LLM_PRIVACY_LINE_CHARS]))
    return out


def _bootstrap_django_for_llm() -> str | None:
    """让脚本能用后端的 LLMService（LLMProvider 表是模型配置唯一来源）。返回失败原因，None=成功。"""
    backend_dir = Path(__file__).resolve().parents[1]
    for path in (backend_dir, backend_dir / "apiSystem"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    # 应用启动 INFO 日志会刷屏；hook 以 verbose 运行时输出必须干净
    logging.disable(logging.INFO)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apiSystem.settings")
    try:
        import django

        django.setup()
    except Exception as exc:  # 任何初始化失败都放行，不能让离线 / 环境缺失挡住提交
        return f"{exc.__class__.__name__}: {exc}"
    return None


def _llm_slot_capacity() -> int:
    """并发槽位 = Σ 启用平台的（每 key 并发 × key 数），上限兜底；取不到按单 key 3 并发。"""
    try:
        from apps.core.models.llm_provider import LLMProvider

        total = sum(
            max(1, p.concurrency_per_key) * max(1, len(p.parsed_api_keys()))
            for p in LLMProvider.objects.filter(enabled=True)
        )
    except Exception:
        return 3
    return max(1, min(total, LLM_PRIVACY_MAX_SLOTS))


def _parse_llm_json_array(text: str) -> list[dict] | None:
    """宽松取出模型输出里的 JSON 数组（容忍 ``` 围栏与前后废话）；解析不出返回 None。

    两级解析，第二级是为了**截断**：推理模型常在数组中间被 max_tokens 掐断，
    整段 `json.loads` 必然失败，但里面**已经完整写出来的对象仍然是有效命中**。
    把它们抢救出来，比整片放行安全得多——隐私复审的失败方向必须偏「多报」。
    """
    start, end = text.find("["), text.rfind("]")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    salvaged = _salvage_json_objects(text)
    return salvaged or None


def _salvage_json_objects(text: str) -> list[dict]:
    """从**截断**的数组里抢救出完整的 `{...}` 对象（无嵌套，本协议的对象都是扁平的）。

    解析不出来的片段直接丢弃：半个对象里没有可信的 `id`/`evidence`，
    硬猜会把「幻觉片段」也变成拦截项。
    """
    objects: list[dict] = []
    for match in re.finditer(r"\{[^{}]*\}", text):
        try:
            item = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            objects.append(item)
    return objects


def _review_chunk(chunk: list[tuple[str, int, str]]) -> tuple[list[dict], str | None]:
    """审查一片候选行。返回 (命中列表, 错误原因)；错误时该片放行并由调用方提示。"""
    from apps.core.llm.service import get_llm_service

    prompt = "\n".join(f"{idx}|{content}" for idx, (_, _, content) in enumerate(chunk))
    try:
        response = get_llm_service().complete(
            prompt,
            system_prompt=LLM_PRIVACY_SYSTEM_PROMPT,
            temperature=0,
            max_tokens=LLM_PRIVACY_MAX_TOKENS,
            caller="security_guard.llm_privacy",
        )
    except Exception as exc:
        return [], f"{exc.__class__.__name__}: {str(exc)[:120]}"
    items = _parse_llm_json_array(response.content or "")
    if items is None:
        items = _parse_llm_json_array(_retry_for_json(chunk))
    if items is None:
        head = " ".join((response.content or "").split())[:120]
        return [], f"模型输出不是 JSON 数组（重试一次仍失败；开头：{head or '空'}）"
    findings: list[dict] = []
    for item in items:
        idx = item.get("id")
        if not isinstance(idx, int) or not 0 <= idx < len(chunk):
            continue
        evidence = str(item.get("evidence", ""))[:60]
        reason = str(item.get("reason", ""))[:40]
        # 确定性兜底：模型偶尔一边写「含甲方虚构名应放行」一边照样输出条目——
        # 证据本身符合脱敏规则（某 / 甲方 / 张三 / 测试…），或它自己的理由就说该放行，都不算命中
        if (evidence and _is_anonymized(evidence)) or LLM_REASON_PASS_PATTERN.search(reason):
            continue
        filepath, lineno, _ = chunk[idx]
        findings.append(
            {
                "file": filepath,
                "lineno": lineno,
                "kind": str(item.get("kind", "隐私"))[:8],
                "evidence": evidence,
                "reason": reason,
            }
        )
    return findings, None


def _retry_for_json(chunk: list[tuple[str, int, str]]) -> str:
    """解析失败后重试一次：把「只要 JSON」再说一遍，并压到更小的片段。

    同一份 chunk、temperature=0 重发一次是有意义的——失败几乎都来自输出被截断或
    模型插了一句解释，而这两件事都不是确定性的。
    """
    from apps.core.llm.service import get_llm_service

    prompt = "\n".join(f"{idx}|{content}" for idx, (_, _, content) in enumerate(chunk))
    try:
        response = get_llm_service().complete(
            prompt,
            system_prompt=LLM_PRIVACY_SYSTEM_PROMPT
            + "\n\n再次强调：本次只许输出 JSON 数组本体，不要任何解释、不要围栏。",
            temperature=0,
            max_tokens=LLM_PRIVACY_MAX_TOKENS,
            caller="security_guard.llm_privacy",
        )
    except Exception:
        return ""
    return response.content or ""


def _run_llm_review(candidates: list[tuple[str, int, str]]) -> tuple[list[dict], list[str]]:
    """分片并发送审；槽位吃满多 key 配额。返回 (命中, 提示)。"""
    from concurrent.futures import ThreadPoolExecutor

    chunks = [candidates[i : i + LLM_PRIVACY_CHUNK_LINES] for i in range(0, len(candidates), LLM_PRIVACY_CHUNK_LINES)]
    workers = max(1, min(len(chunks), _llm_slot_capacity()))
    findings: list[dict] = []
    notices: list[str] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, (chunk_findings, error) in enumerate(pool.map(_review_chunk, chunks), start=1):
            if error:
                notices.append(
                    f"llm-privacy: ⚠️ 第 {index}/{len(chunks)} 片**未审**（已放行，{error}）"
                    "——隐私审查没覆盖这几行，要补审请重跑本钩子"
                )
            findings.extend(chunk_findings)
    notices.insert(0, f"llm-privacy: 大模型复审 {len(candidates)} 行，{len(chunks)} 片 × {workers} 并发")
    return findings, notices


def _check_llm_privacy(files: list[str], mode: str, base: str | None, head: str) -> tuple[list[str], list[str]]:
    """大模型隐私复审入口。返回 (拦截项, 状态提示)；模型不可达一律放行并提示，不能挡住离线提交。"""
    if os.environ.get("FACHUAN_LLM_PRIVACY", "").strip().lower() in {"off", "0", "false"}:
        return [], ["llm-privacy: 已由 FACHUAN_LLM_PRIVACY=off 禁用"]
    candidates = _collect_llm_privacy_lines(files, mode, base, head)
    if not candidates:
        return [], ["llm-privacy: 没有需要复审的中文新增行"]
    truncated = False
    if len(candidates) > LLM_PRIVACY_MAX_LINES:
        candidates, truncated = candidates[:LLM_PRIVACY_MAX_LINES], True
    total_chars = 0
    for cut, (_, _, content) in enumerate(candidates):
        total_chars += len(content)
        if total_chars > LLM_PRIVACY_MAX_CHARS:
            candidates, truncated = candidates[:cut], True
            break
    failure = _bootstrap_django_for_llm()
    if failure:
        return [], [f"llm-privacy: 后端初始化失败，跳过大模型复审（{failure[:120]}）"]

    result: dict[str, tuple[list[dict], list[str]]] = {}

    def runner() -> None:
        result["value"] = _run_llm_review(candidates)

    worker = threading.Thread(target=runner, daemon=True)
    worker.start()
    worker.join(LLM_PRIVACY_TIMEOUT_S)
    if "value" not in result:
        return [], [f"llm-privacy: 超过 {LLM_PRIVACY_TIMEOUT_S}s 未返回，跳过大模型复审"]
    findings, notices = result["value"]
    if truncated:
        notices.append(f"llm-privacy: 新增行过多，只复审了前 {len(candidates)} 行")
    errors = [
        f"{f['file']}:{f['lineno']}: 大模型判定疑似{f['kind']}「{f['evidence']}」——{f['reason']}（确属虚构请在行尾加 privacy-allow 标记）"
        for f in findings
    ]
    if not errors:
        notices.append("llm-privacy: 大模型未发现隐私")
    return errors, notices


def _resolve_pre_commit_range() -> tuple[str, str] | None:
    """把 pre-commit 钩子里的 ``--mode staged`` 解析成真实比较区间。

    为什么需要：pre-commit 的 hook 配置写死 ``--mode staged``，它对应的是
    「git 直接 commit 时 diff --cached 里有本次暂存改动」的场景。但 CI 的
    backend-lint、scripts/ci-local.sh 与 backend/Makefile 都是用
    ``pre-commit run --files`` 对**已经提交的区间**跑：此时 index 相对 HEAD
    是空的，``git diff --cached`` 一条新增行也看不到 → detect-secrets 之外的
    差分级护栏（sensitive / todo / broad-except / print / binary-ext）
    全部空扫放行（hook 从 Skipped 变 Passed 但仍然没看任何改动）。

    因此三处调用都显式传 ``FACHUAN_PRE_COMMIT_RANGE_BASE``（和可选的
    ``..._HEAD``，缺省 HEAD）；也兼容 pre-commit 在 ``--from-ref/--to-ref``
    时设置的 ``PRE_COMMIT_FROM_REF`` / ``PRE_COMMIT_TO_REF``。
    """
    base = os.environ.get("FACHUAN_PRE_COMMIT_RANGE_BASE", "").strip()
    if not base:
        base = os.environ.get("PRE_COMMIT_FROM_REF", "").strip() or os.environ.get("PRE_COMMIT_ORIGIN", "").strip()
    head = os.environ.get("FACHUAN_PRE_COMMIT_RANGE_HEAD", "").strip()
    if not head:
        head = os.environ.get("PRE_COMMIT_TO_REF", "").strip() or os.environ.get("PRE_COMMIT_SOURCE", "").strip()
    if base and head:
        return base, head
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--check",
        choices=[
            "todo",
            "print",
            "binary-ext",
            "private-path",
            "sensitive",
            "privacy",
            "llm-privacy",
            "broad-except",
        ],
        required=True,
    )
    parser.add_argument("--mode", choices=["staged", "range", "all"], default="staged")
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args()

    mode, base, head = args.mode, args.base, args.head
    if mode == "staged":
        pre_commit_range = _resolve_pre_commit_range()
        if pre_commit_range is not None:
            (base, head) = pre_commit_range
            mode = "range"

    if mode == "range" and not base:
        print("--mode range 必须提供 --base", file=sys.stderr)
        sys.exit(2)

    all_errors: list[str] = []
    if args.check == "binary-ext":
        all_errors.extend(_check_binary_ext(args.files, mode, base, head))
    elif args.check == "private-path":
        all_errors.extend(_check_private_paths(args.files, mode, base, head))
    elif args.check == "sensitive":
        all_errors.extend(_check_sensitive(args.files, mode, base, head))
    elif args.check == "privacy":
        all_errors.extend(_check_privacy(args.files, mode, base, head))
    elif args.check == "llm-privacy":
        errors, notices = _check_llm_privacy(args.files, mode, base, head)
        sys.stdout.write("".join(f"{notice}\n" for notice in notices))
        all_errors.extend(errors)
    else:
        for filepath in args.files:
            if args.check == "broad-except":
                all_errors.extend(_check_broad_except(filepath, mode, base, head))
            elif args.check == "todo":
                all_errors.extend(_check_todo(filepath, mode, base, head))
            else:
                all_errors.extend(_check_print(filepath, mode, base, head))

    if all_errors:
        for err in all_errors:
            print(err)
        sys.exit(1)


if __name__ == "__main__":
    main()
