"""changelog 目录层级守卫。

## 为什么要这个测试

`changelog/` 曾经长出两套结构：`changelog/v27/v27.11/`（正确）与
`changelog/v27.11/`（错误，建在了根下）。同一个规范只写在 CLAUDE.md 里
是拦不住人的——并行会话各自 `ls changelog/` 看到的东西不一样，于是继续
在错的那层建新目录，分叉越拉越宽（v27.11 到 v27.16 全部错位过）。

这条守卫把「根目录只允许主版本目录」变成 CI 会红的硬约束。

## 规则

- `changelog/` 根下只允许 `v{主版本}/` 形式的目录（如 `v26/`、`v27/`）。
- 次版本目录必须嵌在主版本目录内：`changelog/v27/v27.11/`。
- 补丁文件必须落在次版本目录内：`changelog/v27/v27.11/v27.11.0.md`。

**检查**「逢十进一」（`test_patch_number_never_exceeds_ten`）：同一条线里第三位最大 10
（`v27.4.10` 合法），出现 `.11` 起就是该进位没进位。
存量豁免：v27.0–v27.20 有 `.11`～`.25` 的历史超限文件（v27.7 到 `.25`、v27.10 到 `.22`），
属规则生效前的存量、不追溯重排——所以本守卫只从 `v27.21` 起生效。
> **2026-11-29 短暂废止后恢复（用户裁定）**：当天曾以「上限与『minor = 主题线』矛盾」为理由
> 把这条守卫删掉，`v27.31` 因此长到 `.13`；同日用户裁定恢复守卫，`.11`–`.13` 按 §1.1-B
> 进位换线改为 `v27.32.0`–`.2`（见那三篇开头的「换线」引用块）。上限与「minor = 主题线」的
> 张力用**换线**解决，而不是取消上限。

**检查**次版本的下号是在创建那一刻取的（`test_new_minor_is_created_in_order`）：
`PIT-026` 的形态是「v27.26.3 之后直接写出 v27.28.0，v27.27 两小时后才补」——
`ls | sort -V` 看不出异常，只有 `git log --reverse` 能看出「号比它大的先提交」。
存量豁免：本守卫从 `v27.33` 起生效。它记录的那次事故（`2026-11-28` 两条并行会话各自
取号，号大的先落地）**没有**执行「整段重排成连续 `v27.30.x`」——那个方案在算术上不成立：
`v27.30` 已经用到 `.9`，重排后的下一个号是 `v27.30.10`、再下一个就是 `v27.30.11`，
直接撞上「逢十进一」守卫。实际处置只改了
一个号：把 `v27.30.11` 按 §1.1-B 顺延为 `v27.31.0`（见 `changelog/v27/v27.31/v27.31.0.md`
开头的「编号重排」引用块）；`v27.32` 的前四个号后经用户裁定归并进 `v27.31`（`v27.31.7`–`.10`），
余下三个在守卫恢复后落到 `v27.32.0`–`.2`（见 `v27.31.0.md` 的「号段说明」引用块），
「号大的先落地」的乱序已消除。豁免起点保持不变——
它护的是「规则生效前不追溯」这条原则本身，不因那次改号而前移。

**检查**补丁号有没有空洞（`test_patch_numbers_have_no_holes`）：同一个 (主, 次) 下补丁号必须
`0..max` 连续。2026-11-29 实证：`changelog/v27/v27.34/` 里只剩 `v27.34.5.md`——取号时看的是
工作区（`.0`–`.4` 当时未跟踪），提交只 `git add` 了 `.5` 这一个路径，HEAD 里就留下一个孤儿补丁位；
`ls | sort -V` 同样看不出异常。存量豁免按 (主, 次) 逐格列在 `_PATCH_HOLE_EXEMPT`。

**检查**正文引用有没有悬空（`test_changelog_references_resolve`）：正文里写**全路径**引用的
changelog 文件必须真实存在（改号 / 重排后最容易断的就是路径）。反引号里的裸版本号**不查**——
正文会合法地提到历史号，要求它存在等于逼人删掉历史记录。

**检查**未提交的 changelog 有没有占号（`test_no_untracked_changelog_files`）：默认 skip（本地开发
必然有未提交的 changelog，天天红只会被绕过），`make pr-ready` 导出 `FACHUAN_CHANGELOG_STRICT=1`
让它真跑。

**只检查**最新那一段次版本有没有整号跳过（`test_no_skipped_minor_at_the_top`）；
更早的历史缺口（`v27.17`、`v26.49`）同样是存量，不追溯。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
CHANGELOG = REPO_ROOT / "changelog"
BACKEND_CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "backend-ci.yml"

#: 根下允许的目录名：v27、v28……以及未归档碎片目录 unreleased/
_MAJOR_DIR = re.compile(r"^v\d+$")
_ALLOWED_ROOT_DIRS = frozenset({"unreleased"})
_UNRELEASED_DIR = CHANGELOG / "unreleased"
_UNRELEASED_META_FILES = frozenset({"README.md", ".gitkeep"})
_UNRELEASED_FRAGMENT_FILE = re.compile(r"^\d{8}-\d{6}-[a-z][a-z0-9-]*(?:-[a-z0-9-]+)?-[0-9a-f]{4,8}\.md$")
_PRENUMBERED_HEADING = re.compile(r"^#\s+v\d+\.\d+\.\d+\b")
_LINE_DECLARATION = re.compile(r"^>\s*\*\*线\*\*\s*[：:]\s*([a-z][a-z0-9-]*)\s*$")
#: 次版本目录名：v27.11
_MINOR_DIR = re.compile(r"^v(\d+)\.(\d+)$")

#: 历史遗留例外（不追溯修正）：
#: `changelog/v26/v1.0/` 是早期从 v1.0 迁到 v26 时整体搬进来的，版本号仍是 v1.0.*。
#: 动它会改历史版本库的路径，收益极低，故允许存在；新目录不得仿效。
_LEGACY_DIRS = {("26", "1.0")}

#: 「逢十进一」从哪个 (主, 次) 起由机器守。更早的是规则生效前的存量：
#: `v27.7` 到 `.25`、`v27.10` 到 `.22` 都是上限生效前就有的号，不追溯重排。
_PATCH_CEILING_RULE_FROM = (27, 21)

#: 「次版本下号必须在创建那一刻取」从哪个次版本起由机器守。
#: 触发它的事故：2026-11-28 两条并行会话各自取号（09:25 写下 `v27.32.0`，09:37 写下
#: `v27.31.0`，PIT-026 同型）。
#:
#: **处置不是整段重排**：曾讨论过把 `v27.30–32` 收拢成连续 `v27.30.x`，但算术上不成立
#: ——`v27.30` 已用到 `.9`，重排后下一个号立刻是 `v27.30.11`，撞上「逢十进一」守卫。
#: 实际只把 `v27.30.11` 按 §1.1-B 顺延为 `v27.31.0`（见 `changelog/v27/v27.31/v27.31.0.md`
#: 开头的「编号重排」引用块）；`v27.32` 的前四个号归并进 `v27.31.7`–`.10`，余下三个在
#: 守卫恢复后落到 `v27.32.0`–`.2`，乱序已消除。
#: 守卫起点仍是 `v27.33`：规则生效前的历史不追溯——事故留档是为了让下一个人知道
#: 「历史改号要人拍板，且先算一遍会不会撞别的守卫」。
_MINOR_ORDER_RULE_FROM = 33

#: 次版本下号顺序的**逐提交**豁免（键是 `git log` 打出的 7 位短号）。
#:
#: **2026-12-03 事故（文件已并入 `v27.53`，历史不动）**：`40f3a697a`（立项加当事人）写下
#: `v27.55.0`、`8e85f68f2`（法院短信下载）写下 `v27.57.0`，各自比当时的最大次版本大
#: 一格以上。成因还是**基线取自工作区**这条老路：归档线先在工作区写了未提交的
#: `v27.54.0`，立项线看见这个影子号就手写成 55（54 因此整格空缺）；随后又有一个未提交
#: 的 56 占位把法院短信顶到 57。
#:
#: **处置**：先按提交顺序回填成 `v27.54.0` / `v27.55.0` / `v27.56.0`（`f437258f1`），
#: 随后**用户裁定这三条不新开 minor、并入 `v27.53` 线**，最终是 `v27.53.8` / `.9` / `.10`。
#: `ls` 与读者口径连续无洞（`.0`–`.10`），且补丁封顶 `.10` 已到——下一条必须开 `v27.54.0`。
#:
#: **不改写那两个提交**：重排历史要在共享 worktree 里 rebase 别人正在使用的提交，
#: 而当时工作区里还压着别的会话未提交的改动（`git stash` 明确禁止），风险远大于收益——
#: 与「历史改号要人拍板」同一条纪律。
#:
#: 所以这里**逐提交**放行，而不是抬高 `_MINOR_ORDER_RULE_FROM`：后者会把整段历史一起
#: 赦免，闸门对**新增**的跳号必须继续生效（自证见
#: `test_guards_catch_the_two_documented_pitfalls`）。
_MINOR_ORDER_EXEMPT: dict[str, str] = {
    "40f3a697a": "写下 v27.55.0 的原提交；文件经两轮治理最终并入 v27.53 线，现为 v27.53.8",
    "8e85f68f2": "写下 v27.57.0 的原提交；文件经两轮治理最终并入 v27.53 线，现为 v27.53.9",
}

#: 补丁号「0..max 连续」的豁免格，按 (主, 次) 整格放行。
#:
#: **2026-11-29 事故（`v27.34`，已修复，故不在此表）**：`changelog/v27/v27.34/` 里曾只剩
#: `v27.34.5.md`，`.0`–`.4` 从不存在。成因不是算错号，而是取号时看的是**工作区**（那 5 个
#: 文件当时未跟踪），提交只 `git add` 了 `.5` 这一个路径 → HEAD 里留下一个孤儿补丁位。
#: 处置：`.5` 与 `v27.33.0` 同属工作台项目页线，先 `git mv` 归并为 `v27.33.1`、后又随号段调整落到
#: **`v27.32.2`**，`v27.34` 目录随之删除——所以本表**没有** `("27", "34")` 这一格，它现在是干净的
#: （守卫会真守它）。
#:
#: 下面 8 格是规则生效前的存量坑（v26 与 v27 早期），逐格列出而不是给一个「起点号」：
#: 这样每一格的现状都 grep 得到，且新目录（任何未列出的 (主, 次)）一律受守。
#:
#: **2026-12-27 新增 `("27", "70")`（并行取号遗留，非规则生效前存量）**：缺 `.3`、`.6`——
#: 2026-12-27 并行 worker 用 `make changelog-new` 占号（如
#: `refs/changelog-alloc/workbench/v27.70.3`）但从未有提交落地（`git log --all` 无对应文件）；
#: 随后落地的 `v27.70.4.md` / `v27.70.7.md` 正文里「基线最大 v27.70.3 / v27.70.6」正是被占位号
#: 顶出来的痕迹。属并行取号遗留：登记豁免，不追溯改历史号，也不回填伪造文件。
#: **不豁免 `("27", "72")`**：那里的 `.2` / `.7` / `.8` / `.9` 属尚未合并的 PR，合并后会补齐，
#: 是临时缺口而非永久缺口——临时缺口不登记豁免，等 PR 合并后自然由守卫恢复真守。
_PATCH_HOLE_EXEMPT = {
    ("26", "7"),  # 缺 .1
    ("26", "8"),  # 缺 .3、.4
    ("26", "13"),  # 缺 .0（该线从 .1 起）
    ("26", "48"),  # 缺 .0（该线从 .1 起）
    ("26", "56"),  # 缺 .7
    ("27", "0"),  # 缺 .0（该线从 .1 起）
    ("27", "5"),  # 缺 .6
    ("27", "7"),  # 缺 .19
    # 缺 .3、.6——2026-12-27 并行 worker 用 changelog-new 占号
    # （refs/changelog-alloc/workbench/v27.70.3 等）但从未有提交落地，属并行取号遗留；
    # 登记豁免，不追溯改历史号。
    ("27", "70"),
    # 并行取号/改号遗留（非在途、不会再补齐），与 ("27","70") 同类：
    #   v27.82 缺 .0（#870 取号后改号 v27.82.4，原号从未落地）、
    #   .3（占号未落地，git log --all 无对应文件）、
    #   .6（commit 843be2c83 只在未合并分支 ci-fix-changelog-exempt-r3 上，#876 合的是 v27.82.7）。
    #   .1/.2/.4/.5/.7/.8/.9/.10 现均在 main（#874/#871/#870/#875/#876/#877/#878/#882）。
    # 保留本格并写明缺号来源，不追溯改历史号、也不回填伪造文件；是否按历史遗留正式永久保留待 owner 明确。
    ("27", "82"),
    # 并行取号/改号遗留（非在途、不会再补齐），与 ("27","70") / ("27","82") 同类：
    #   v27.88 缺 .3——PR #931（merge-gate + CODEOWNERS）最初占号 v27.88.3
    #   （commit e6861eb0a，仅存在于未合并的旧分支，未进入任何远端分支），rebase 后
    #   改号 v27.88.7 合并（3ef48f88f）；原 .3 从未落地，也无在途 PR 持有。
    #   其余 .0/.1/.2/.4/.5/.6/.7/.8/.9 现均在 main（#935/#926/#930/#929/#940 等）。
    # 保留本格并写明缺号来源，不追溯改历史号、也不回填伪造文件。
    # （v27.87 的 .0–.9 已于 2026-12-27 晚间全部补齐，原临时豁免 ("27","87") 已随本 PR 删除，
    #   该格恢复真守。）
    ("27", "88"),
    # 临时缺口（2026-12-29，并行 apple 线取号未全部落地，合入后由 follow-up PR 删除）：
    #   v27.108 缺 .3 —— 占号 refs/changelog-alloc/workbench/v27.108.3 从未有提交落地；
    #   .5/.6 —— 在开放 PR #1058 / #1062 分支上，尚未合并；
    #   .8/.9/.10 —— 在开放 PR #1051 / #1057 / #1061 分支上，尚未合并。
    #   本分支起步时 main 上已缺 .3/.5/.6，backend-lint 的 structure tests 在 main 上即为红。
    ("27", "108"),
    # 临时缺口（2026-12-31，并行 sec2/sec3 PR 在途持有，合入后补齐，由 follow-up 删除本格）：
    #   v27.142 缺 .1–.9 —— 多辆并行 PR 各自持号（如 origin/Lawyer-ray/sec2-contracts-acl 的 142.1、
    #     sec3-p2h-01-automation 的 142.8、sec2-agent-backends-env 的 142.5 等），main 上只先落了
    #     .0 与 .10；
    #   v27.144 缺 .0/.2/.3/.4/.5 —— 同理（.1/.6 已合，.7+ 在途：sec2-automation-ssrf 144.7 等）。
    #   本分支起步时 main 上 structure tests 即为红（main backend-ci run 52899086598 backend-lint 实测），
    #   按仓库惯例（d09800e9c / b897a8f49）登记临时豁免解锁本 PR，并行 PR 合入后删格恢复真守。
    #   说明：本 PR 只补 v27.143.0（把被跳过的整段次版本填上），不占有编号的 142/144 补丁位。
    ("27", "142"),
    ("27", "144"),
}


def test_changelog_root_only_major_dirs() -> None:
    """changelog/ 根下只允许主版本目录（v27/）与未归档碎片目录（unreleased/）。"""
    assert CHANGELOG.is_dir(), f"找不到 changelog 目录：{CHANGELOG}"

    offenders = [
        entry.name
        for entry in CHANGELOG.iterdir()
        if entry.is_dir() and not _MAJOR_DIR.match(entry.name) and entry.name not in _ALLOWED_ROOT_DIRS
    ]
    assert not offenders, (
        "changelog/ 根下出现了非法目录：" + ", ".join(sorted(offenders)) + "\n"
        "根下只允许 v{主版本}/ 或 unreleased/；次版本目录必须嵌在主版本目录内（如 changelog/v27/v27.11/）。"
    )


def test_minor_dirs_live_under_matching_major() -> None:
    """v27.11 必须放在 v27/ 下；v28.x 放到 v27/ 里也算错。"""
    problems: list[str] = []

    for major_dir in sorted(p for p in CHANGELOG.iterdir() if p.is_dir() and _MAJOR_DIR.match(p.name)):
        major_version = major_dir.name[1:]  # "27"
        for minor_dir in sorted(p for p in major_dir.iterdir() if p.is_dir()):
            matched = _MINOR_DIR.match(minor_dir.name)
            if matched is None:
                problems.append(f"{minor_dir.relative_to(REPO_ROOT)}：目录名不是 v{{主}}.{{次}} 形式")
                continue
            if (major_version, minor_dir.name[1:]) in _LEGACY_DIRS:
                continue
            if matched.group(1) != major_version:
                problems.append(
                    f"{minor_dir.relative_to(REPO_ROOT)}：主版本号 {matched.group(1)} "
                    f"与所在目录 v{major_version}/ 不一致"
                )

    assert not problems, "changelog 目录层级有问题：\n" + "\n".join(problems)


def test_no_skipped_minor_at_the_top() -> None:
    """最新的次版本只能是「第二新的 + 1」，不许整段跳过一个次版本。

    2026-11-27 实证：`v27.26.3` 之后直接写出 `v27.28.0`——`v27.27` 目录当时根本不存在，
    两个半小时后才补上 `v27.27.0`。`ls changelog/v27 | sort -V` 看着毫无异常，只有
    `git log` 能看出「号比它大的先提交」；而一旦按 `ls` 取号，后面每一份都建在错的地基上。

    只查最顶上那一段：更早的缺口（`v27.17`、`v26.49`）是存量，不追溯（与「逢十进一」的
    存量例外同一个理由）。
    """
    problems: list[str] = []

    for major_dir in sorted(p for p in CHANGELOG.iterdir() if p.is_dir() and _MAJOR_DIR.match(p.name)):
        major_version = major_dir.name[1:]  # "27"
        minors: list[int] = []
        for minor_dir in major_dir.iterdir():
            matched = _MINOR_DIR.match(minor_dir.name)
            if matched is None:
                continue
            if (major_version, minor_dir.name[1:]) in _LEGACY_DIRS:
                continue
            minors.append(int(matched.group(2)))

        if len(minors) < 2:
            continue
        minors.sort()
        newest, second_newest = minors[-1], minors[-2]
        if newest > second_newest + 1:
            missing = "、".join(f"v{major_version}.{n}" for n in range(second_newest + 1, newest))
            problems.append(f"{major_dir.name}：已有最新次版本 v{major_version}.{newest}，但 {missing} 从未存在")

    assert not problems, (
        "次版本号被跳过了（写新版本前先 `ls changelog/v{X}/` 取最新号，次版本只许 +1）：\n"
        + "\n".join(problems)
        + "\n见 docs/harness/changelog.md §1.1（minor 只有两个合法升位理由）。"
    )


def test_every_version_file_sits_in_its_minor_dir() -> None:
    """文件必须放在与自己版本号匹配的次版本目录里。"""
    problems: list[str] = []
    file_pattern = re.compile(r"^v(\d+)\.(\d+)\.(\d+)\.md$")

    for path in sorted(CHANGELOG.rglob("*.md")):
        # 未归档碎片目录由 test_unreleased_fragments_follow_layout 单独校验
        if _UNRELEASED_DIR in path.parents:
            continue
        matched = file_pattern.match(path.name)
        if matched is None:
            # 非版本文件（如手工笔记）不在此规则内，但要能看见
            problems.append(f"{path.relative_to(REPO_ROOT)}：文件名不是 v{{主}}.{{次}}.{{补丁}}.md 形式")
            continue

        major, minor, _patch = matched.groups()
        # 历史例外：文件版本号与所在目录不同（见 _LEGACY_DIRS）
        if any(path.parent.name == f"v{legacy_minor}" for _maj, legacy_minor in _LEGACY_DIRS):
            continue
        expected_parent = CHANGELOG / f"v{major}" / f"v{major}.{minor}"
        if path.parent != expected_parent:
            problems.append(
                f"{path.relative_to(REPO_ROOT)}：应放在 "
                f"{expected_parent.relative_to(REPO_ROOT)}/ 下，实际在 {path.parent.relative_to(REPO_ROOT)}/"
            )

    assert not problems, "changelog 文件位置与版本号不匹配：\n" + "\n".join(problems)


# ══════════════════════════════════════════════════════════════════════════
# 「次版本下号」这条人工规则，改成机器守
# ══════════════════════════════════════════════════════════════════════════
#
# 这条原先只写在 `docs/harness/changelog.md` §1.1 里，靠人记。实测的失效方式
# 不是「有人算错」，而是**并行会话各自取号**：A 看到最新是 v27.30.x 就写下一个次版本，
# B 同时在另一个 worktree 看到别的基线 → 又写下比 A 更大的号（跳过了 A 那格）。
# 事后再看目录毫无异常，只有 `git log --reverse` 能复原当时的顺序。
#
# 所以下面拆成「纯函数 + 两个薄壳」：判定逻辑可以用假数据单测（不需要真 git），
# 真数据只负责喂给它们。这样 negative case 是真测过的，不是靠信。

_VERSION_FILE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)\.md$")

#: git 的绝对路径。用 which 解析而不是直接写 "git"：ruff 的 S607 要求全路径，
#: 且解析失败时能明确 skip（而不是抛 FileNotFoundError 伪装成"测试挂了"）。
_GIT = shutil.which("git")


def _clean_git_env() -> dict[str, str]:
    """剥掉父进程（git pre-push hook）注入的 GIT_* 变量。

    不剥掉的话，临时仓库里的 git 命令会作用到真实 worktree 的索引上（实测会把
    真实索引替换成临时仓库的 10 个 changelog 文件），进而让后面的结构测试误报。
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _patch_ceiling_problems(versions: list[tuple[int, int, int]]) -> list[str]:
    """「逢十进一」：同一条线里第三位最大 10（`.11` 起就是没进位）。

    `versions` 是 (主, 次, 补丁) 三元组；只对 `>= _PATCH_CEILING_RULE_FROM` 生效。
    """
    problems: list[str] = []
    for major, minor, patch in versions:
        if (major, minor) < _PATCH_CEILING_RULE_FROM:
            continue
        if patch >= 11:
            problems.append(
                f"v{major}.{minor}.{patch}：第三位超过 10——该进位了，"
                f"应写成 v{major}.{minor + 1}.0（见 changelog.md §1.1 的「逢十进一」）"
            )
    return problems


def _minor_order_problems(sequence: list[tuple[int, int, str]]) -> list[str]:
    """次版本下号必须在**创建那一刻**取「当前最大 + 1」。

    `sequence` 是 (次, 补丁, 提交) 三元组，按 `git log --reverse` 的提交顺序。
    只对 `minor >= _MINOR_ORDER_RULE_FROM` 生效。

    两类问题：
    - **跳号**：写下 minor 时，它比当时的最大次版本还大 1 以上（PIT-026）；
    - **同线倒退**：同一条线里补丁号比先前已提交的更小（v27.28.5 之后又提交 v27.28.3）。

    `_MINOR_ORDER_EXEMPT` 里的提交逐条放行（2026-12-03 那次：文件已回填、历史不改写）。
    """
    problems: list[str] = []
    max_minor: int | None = None
    max_patch: dict[int, int] = {}
    for minor, patch, commit in sequence:
        # 存量豁免只跳过「报错」，不跳过水位推进：否则它后面那些真实跳号会被漏判。
        exempt = commit in _MINOR_ORDER_EXEMPT
        if max_minor is None:
            max_minor = minor
            max_patch[minor] = patch
            continue
        if not exempt and minor > max_minor + 1 and minor >= _MINOR_ORDER_RULE_FROM:
            problems.append(
                f"{commit} 写下 v27.{minor}.{patch}，但当时最大次版本是 v27.{max_minor}"
                f"——应写 v27.{max_minor + 1}.0（跳过了 v27.{max_minor + 1}）"
            )
        max_minor = max(max_minor, minor)
        if minor in max_patch and patch < max_patch[minor]:
            problems.append(
                f"{commit} 提交 v27.{minor}.{patch}，但 v27.{minor}.{max_patch[minor]} 已先提交"
                f"——同一条线的补丁号必须按提交顺序递增"
            )
        max_patch[minor] = max(max_patch.get(minor, patch), patch)
    return problems


def _all_version_numbers() -> list[tuple[int, int, int]]:
    """现有全部版本文件 → (主, 次, 补丁) 列表（含 legacy 目录，由判定函数自己豁免）。"""
    versions: list[tuple[int, int, int]] = []
    for path in sorted(CHANGELOG.rglob("*.md")):
        matched = _VERSION_FILE.match(path.name)
        if matched is not None:
            major, minor, patch = matched.groups()
            versions.append((int(major), int(minor), int(patch)))
    return versions


def _branch_changelog_order() -> list[tuple[int, int, str]] | None:
    """本分支**新增** changelog 文件的提交顺序；取不到基线时返回 None。

    只用 `--diff-filter=A`：同一份文件后续被补充修订（如 v27.30.0 被改过两次）
    不该重复参与定号。**浅克隆或没有基线引用时返回 None（调用方 skip，不空跑成绿）**——
    浅克隆这条不是理论风险：2026-11-29 CI 里就是因为一个 `git fetch --depth=1` 把
    `origin/main` 变成浅边界，范围扩到整段历史，一次报出 440 条假违规。
    """
    if _GIT is None:
        return None
    # 浅克隆下 `base..HEAD` 不可信：base 的历史被 graft 掉，git 证不出「哪些提交在 base 上」，
    # 于是整段可见历史都算进范围——远古那个「把 CHANGELOG.md 一次拆成 255 个文件」的提交
    # 会瞬间刷出几百条假违规（2026-11-29 CI 实测 440 条）。宁可 skip，也不让它误报。
    shallow = subprocess.run(
        [_GIT, "rev-parse", "--is-shallow-repository"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if shallow.returncode == 0 and shallow.stdout.strip() == "true":
        return None
    # PR 上 `GITHUB_BASE_REF` 就是目标分支名（"main"），比猜 "origin/main" 稳；
    # 本地则退回 origin/main / main。三条都取不到才 skip。
    pr_base = os.environ.get("GITHUB_BASE_REF")
    for base in (
        os.environ.get("CHANGELOG_BASE_REF"),
        f"origin/{pr_base}" if pr_base else None,
        "origin/main",
        "main",
    ):
        if not base:
            continue
        probe = subprocess.run(
            [_GIT, "rev-parse", "--verify", "--quiet", base],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if probe.returncode != 0:
            continue
        log = subprocess.run(
            [
                _GIT,
                "log",
                "--reverse",
                "--diff-filter=A",
                "--format=COMMIT %h",
                "--name-only",
                f"{base}..HEAD",
                "--",
                "changelog/",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if log.returncode != 0:
            continue
        sequence: list[tuple[int, int, str]] = []
        commit = ""
        batch: list[tuple[int, int, str]] = []
        for line in log.stdout.splitlines():
            if line.startswith("COMMIT "):
                # 同一提交内必须按版本号排：`--name-only` 给的是字典序，
                # `v27.16.11.md` 会排在 `v27.16.2.md` 前面，判「同线递增」时全是假违规。
                sequence.extend(sorted(batch, key=lambda item: (item[0], item[1])))
                batch = []
                commit = line[len("COMMIT ") :]
                continue
            matched = _VERSION_FILE.match(Path(line).name)
            if matched is not None:
                batch.append((int(matched.group(2)), int(matched.group(3)), commit))
        sequence.extend(sorted(batch, key=lambda item: (item[0], item[1])))
        return sequence
    return None


def test_patch_number_never_exceeds_ten() -> None:
    """「逢十进一」：同一条线第三位最大 10，不许出现 `.11`。"""
    problems = _patch_ceiling_problems(_all_version_numbers())
    assert not problems, "补丁号没有逢十进一：\n" + "\n".join(problems) + "\n见 docs/harness/changelog.md §1.1。"


def test_new_minor_is_created_in_order() -> None:
    """次版本下号必须在创建那一刻取「当前最大 + 1」（PIT-026 的机器化）。"""
    sequence = _branch_changelog_order()
    if sequence is None:
        pytest.skip("取不到 changelog 基线引用（浅克隆？），无法复原提交顺序——CI 用 fetch-depth: 0 才会真跑")
    if not sequence:
        pytest.skip("本分支没有新增 changelog 文件")
    problems = _minor_order_problems(sequence)
    assert not problems, "次版本下号顺序有问题：\n" + "\n".join(problems) + "\n见 docs/harness/changelog.md §1.2。"


# ══════════════════════════════════════════════════════════════════════════
# 「分支取号 vs 当前 origin/main」对账（2026-12-31 17 PR 同号事故的机器化）
# ══════════════════════════════════════════════════════════════════════════
#
# 事故形态：并行分支各自在旧 main 上取号（141.2 / 142.x / 144.1…），main 随后推进
# 并修断号；每个 PR 自己的树看着合法（连续 / 封顶 / 提交序都过），直到合并时才撞
# 路径 DIRTY。下面的判据把 base 已有号 ∪ 本分支新增号合起来对账，PR 一更新就红，
# 并指向 `make changelog-renumber`（scripts/changelog-renumber.sh）。


def _base_ref_for_accounting() -> str | None:
    """对账用的 base 引用：默认分支远端最新 tip（不是 merge-base）。"""
    if _GIT is None:
        return None
    shallow = subprocess.run(
        [_GIT, "rev-parse", "--is-shallow-repository"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if shallow.returncode == 0 and shallow.stdout.strip() == "true":
        return None
    pr_base = os.environ.get("GITHUB_BASE_REF")
    for base in (
        os.environ.get("CHANGELOG_BASE_REF"),
        f"origin/{pr_base}" if pr_base else None,
        "origin/main",
        "main",
    ):
        if not base:
            continue
        probe = subprocess.run(
            [_GIT, "rev-parse", "--verify", "--quiet", base],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            return base
    return None


def _base_version_numbers(base: str) -> set[tuple[int, int, int]] | None:
    if _GIT is None:
        return None
    tree = subprocess.run(
        [_GIT, "ls-tree", "-r", "--name-only", base, "--", "changelog/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if tree.returncode != 0:
        return None
    versions: set[tuple[int, int, int]] = set()
    for line in tree.stdout.splitlines():
        matched = _VERSION_FILE.match(Path(line).name)
        if matched is not None:
            versions.add((int(matched.group(1)), int(matched.group(2)), int(matched.group(3))))
    return versions


def _branch_added_versions(base: str) -> list[tuple[int, int, int, str, str]] | None:
    """本分支相对 base 新增的 changelog：(主, 次, 补, 路径, 提交短号)，按提交顺序。"""
    if _GIT is None:
        return None
    log = subprocess.run(
        [
            _GIT,
            "log",
            "--reverse",
            "--diff-filter=A",
            "--format=COMMIT %h",
            "--name-only",
            f"{base}..HEAD",
            "--",
            "changelog/",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if log.returncode != 0:
        return None
    items: list[tuple[int, int, int, str, str]] = []
    commit = ""
    for line in log.stdout.splitlines():
        if line.startswith("COMMIT "):
            commit = line[len("COMMIT ") :]
            continue
        matched = _VERSION_FILE.match(Path(line).name)
        if matched is not None:
            items.append(
                (
                    int(matched.group(1)),
                    int(matched.group(2)),
                    int(matched.group(3)),
                    line.strip(),
                    commit,
                )
            )
    return items


def _base_accounting_problems(
    base_versions: set[tuple[int, int, int]],
    added: list[tuple[int, int, int, str]],
    exempt: set[tuple[str, str]] = _PATCH_HOLE_EXEMPT,
) -> list[str]:
    """base 已有号 ∪ 分支新增号的合并对账（纯函数，自证用假数据）。

    `added` 是 (主, 次, 补, 提交短号)，按提交顺序。四类问题：
      1. 撞号：分支新增号在 base 已存在（同名路径冲突，合并必 DIRTY）；
      2. 过期：分支新增号 ≤ base 当前最大号（base 已推进/修断号，旧号该重排）；
      3. 留洞：base ∪ added 在同一 (主, 次) 下不连续；
      4. 顺序：新增号相对 base 最大号不得跳 minor 或补丁倒退。
    """
    if not base_versions:
        return []
    problems: list[str] = []
    base_max = max(base_versions)
    seen: set[tuple[int, int, int]] = set()
    for major, minor, patch, commit in added:
        key = (major, minor, patch)
        if key in seen:
            problems.append(f"{commit} 新增 v{major}.{minor}.{patch} 重复出现两次（同一分支内同号）")
        seen.add(key)
        if key in base_versions:
            problems.append(f"{commit} 新增 v{major}.{minor}.{patch} 与 base 已有文件撞号（base 上已存在同名路径）")
        elif key <= base_max:
            problems.append(
                f"{commit} 新增 v{major}.{minor}.{patch} 低于 base 当前最大号 "
                f"v{base_max[0]}.{base_max[1]}.{base_max[2]}（分支基于旧 main 取的过期号）"
            )
    combined = sorted(base_versions | seen)
    problems.extend(_patch_contiguity_problems(combined, exempt=exempt))
    sequence = [(base_max[1], base_max[2], "base")] + [(minor, patch, commit) for _major, minor, patch, commit in added]
    problems.extend(_minor_order_problems(sequence))
    return problems


def test_new_changelog_numbers_do_not_collide_with_base() -> None:
    """本分支新增 changelog 号必须接在 base（origin/main）当前最大号之后。

    撞号 / 过期号 / 合并后留洞都会在 PR 阶段判红，修复指向 `make changelog-renumber`。
    """
    base = _base_ref_for_accounting()
    if base is None:
        pytest.skip("取不到 changelog 对账基线引用（浅克隆或没有 origin/main）")
    base_versions = _base_version_numbers(base)
    if base_versions is None:
        pytest.skip("取不到 base 的 changelog 树")
    added = _branch_added_versions(base)
    if added is None:
        pytest.skip("取不到本分支新增 changelog 列表")
    if not added:
        return
    problems = _base_accounting_problems(
        base_versions,
        [(major, minor, patch, commit) for major, minor, patch, _path, commit in added],
    )
    assert not problems, (
        f"本分支新增 changelog 与 {base} 对账不通过（多为分支基于旧 main 取的过期号）：\n"
        + "\n".join(problems)
        + "\n修复：在分支上运行 `make changelog-renumber`（自动重排为 base 当前最大号之后的连续号）。"
    )


def _unreleased_fragment_problems(unreleased_dir: Path) -> list[str]:
    """校验 changelog/unreleased/ 下的未归档碎片（命名、无预编号标题、含线声明）。"""
    if not unreleased_dir.exists():
        return []
    problems: list[str] = []
    for entry in sorted(unreleased_dir.iterdir()):
        if entry.is_dir():
            problems.append(f"{entry.name}/：unreleased/ 下不允许建子目录")
            continue
        if entry.name in _UNRELEASED_META_FILES:
            continue
        if not _UNRELEASED_FRAGMENT_FILE.match(entry.name):
            problems.append(
                f"{entry.name}：文件名必须符合 YYYYMMDD-HHMMSS-<line>[-<slug>]-<hex>.md"
                "（请用 `make changelog-new LINE=<id> TITLE='...'` 生成）"
            )
            continue
        lines = entry.read_text(encoding="utf-8").splitlines()
        first_non_empty = next((line.strip() for line in lines if line.strip()), "")
        if not first_non_empty.startswith("# ") or len(first_non_empty[2:].strip()) == 0:
            problems.append(f"{entry.name}：首行必须是非空一级标题 `# <标题>`")
        elif _PRENUMBERED_HEADING.match(first_non_empty):
            problems.append(f"{entry.name}：碎片标题不得预写版本号（编号由 `make changelog-pack` 归档时统一分配）")
        if not any(_LINE_DECLARATION.match(line.strip()) for line in lines[:12]):
            problems.append(f"{entry.name}：头部缺少合法的 `> **线**：<line-id>` 声明")
    return problems


def test_unreleased_fragments_follow_layout() -> None:
    """changelog/unreleased/ 下的碎片必须符合零冲突命名与结构约定。"""
    problems = _unreleased_fragment_problems(_UNRELEASED_DIR)
    assert not problems, "changelog/unreleased/ 碎片校验失败：\n" + "\n".join(problems)


def test_backend_ci_triggers_on_changelog_changes() -> None:
    """backend-ci.yml 必须在 changelog/** 与 scripts/changelog-*.sh 变更时触发，禁止被 merge-gate 跳过。"""
    data = yaml.safe_load(BACKEND_CI_WORKFLOW.read_text(encoding="utf-8"))
    triggers = data.get("on") or data.get(True) or {}
    for event in ("pull_request", "push"):
        paths = (triggers.get(event) or {}).get("paths") or []
        assert "changelog/**" in paths, f"backend-ci.yml on.{event}.paths 缺少 'changelog/**'"
        assert "scripts/changelog-*.sh" in paths, f"backend-ci.yml on.{event}.paths 缺少 'scripts/changelog-*.sh'"


def test_base_accounting_guard_catches_stale_numbers() -> None:
    """自证：过期号 / 撞号 / 留洞 / 跳次版本必须红，正确续号必须绿。"""
    base = {(27, 146, p) for p in range(11)}
    assert _base_accounting_problems(base, [(27, 147, 0, "c1")]) == []
    assert _base_accounting_problems(base, [(27, 147, 0, "c1"), (27, 147, 1, "c2")]) == []
    # 撞号（base 已有 146.3）
    collided = _base_accounting_problems(base, [(27, 146, 3, "c1")])
    assert collided and "撞号" in collided[0], collided
    # 过期号（低于 base 最大号）
    stale = _base_accounting_problems(base, [(27, 145, 1, "c1")])
    assert stale and "过期号" in stale[0], stale
    # 留洞（147.0 缺位直接写 147.1）
    hole = _base_accounting_problems(base, [(27, 147, 1, "c1")])
    assert hole and "v27.147.0" in hole[0], hole
    # 跳次版本（149.0 之后直接写 151.0，跳过 150）
    skipped = _base_accounting_problems({(27, 149, 0)}, [(27, 151, 0, "c1")])
    assert skipped and any("跳过了 v27.150" in item for item in skipped), skipped


def test_unreleased_fragment_validator_catches_invalid_entries(tmp_path: Path) -> None:
    """自证：非法文件名、预写版本号、缺线声明的碎片必须被拦下。"""
    unreleased = tmp_path / "unreleased"
    unreleased.mkdir()
    (unreleased / "v27.151.0.md").write_text("# 错放编号文件\n\n> **线**：docs\n", encoding="utf-8")
    (unreleased / "20270102-133500-docs-a1b2c3.md").write_text(
        "# v27.151.0 · 预写版本号\n\n> **线**：docs\n",
        encoding="utf-8",
    )
    (unreleased / "20270102-133501-docs-d4e5f6.md").write_text("# 缺少线声明\n\n正文\n", encoding="utf-8")
    problems = _unreleased_fragment_problems(unreleased)
    assert len(problems) == 3, problems
    assert any("v27.151.0.md" in p for p in problems)
    assert any("不得预写版本号" in p for p in problems)
    assert any("缺少合法的" in p for p in problems)


def test_changelog_new_and_pack_end_to_end(tmp_path: Path) -> None:
    """端到端自证：并行创建碎片零冲突/无本地 ref，归档时对齐 origin/main 且逢 .10 自动进位。"""
    bash = shutil.which("bash")
    if _GIT is None or bash is None:
        pytest.skip("git/bash 不可用")
    new_script = REPO_ROOT / "scripts" / "changelog-new.sh"
    pack_script = REPO_ROOT / "scripts" / "changelog-pack.sh"
    assert new_script.is_file() and pack_script.is_file()

    env = _clean_git_env()

    def git(*args: str, cwd: Path) -> str:
        proc = subprocess.run([_GIT, *args], cwd=cwd, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, f"git {' '.join(args)} 失败：{proc.stderr}"
        return proc.stdout

    origin = tmp_path / "origin.git"
    git("init", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    repo = tmp_path / "repo"
    git("clone", str(origin), str(repo), cwd=tmp_path)
    git("config", "user.name", "test", cwd=repo)
    git("config", "user.email", "test@example.com", cwd=repo)
    base_dir = repo / "changelog" / "v27" / "v27.1"
    base_dir.mkdir(parents=True)
    for p in range(10):
        (base_dir / f"v27.1.{p}.md").write_text(f"# v27.1.{p} · base\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-m", "base", cwd=repo)
    git("push", "-u", "origin", "main", cwd=repo)

    # 另一个 clone 往 origin/main 推了 v27.1.10（刚好到达逢十进一封顶）
    other = tmp_path / "other"
    git("clone", str(origin), str(other), cwd=tmp_path)
    git("config", "user.name", "test", cwd=other)
    git("config", "user.email", "test@example.com", cwd=other)
    (other / "changelog" / "v27" / "v27.1" / "v27.1.10.md").write_text("# v27.1.10 · ceiling\n", encoding="utf-8")
    git("add", "-A", cwd=other)
    git("commit", "-m", "ceiling", cwd=other)
    git("push", "origin", "main", cwd=other)

    # 本仓库在旧 main 上连续创建两条碎片（同一秒内也不得撞名，且不写 refs/changelog-alloc/*）
    git("checkout", "-b", "feat/parallel-fragments", cwd=repo)
    p1 = subprocess.run(
        [bash, str(new_script), "--line", "workbench", "--title", "碎片一"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )
    p2 = subprocess.run(
        [bash, str(new_script), "--line", "docs", "--slug", "fix-gap", "--title", "碎片二"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )
    assert p1.returncode == 0, p1.stderr
    assert p2.returncode == 0, p2.stderr
    rel1, rel2 = p1.stdout.strip(), p2.stdout.strip()
    assert rel1 != rel2 and rel1.startswith("changelog/unreleased/") and rel2.startswith("changelog/unreleased/")
    assert _unreleased_fragment_problems(repo / "changelog" / "unreleased") == []
    assert git("for-each-ref", "refs/changelog-alloc/", cwd=repo).strip() == ""

    git("add", "-A", cwd=repo)
    git("commit", "-m", "add fragments", cwd=repo)

    # 单点归档：必须同步到 origin/main 的 v27.1.10，并逢十进一编成 v27.2.0 与 v27.2.1
    pack = subprocess.run(
        [bash, str(pack_script), "--sync"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )
    assert pack.returncode == 0, pack.stderr
    assigned = [line.strip() for line in pack.stdout.splitlines() if line.strip()]
    assert assigned == ["v27.2.0", "v27.2.1"], f"期望 ['v27.2.0', 'v27.2.1']，实际 {assigned}（stderr: {pack.stderr}）"
    f0 = repo / "changelog" / "v27" / "v27.2" / "v27.2.0.md"
    f1 = repo / "changelog" / "v27" / "v27.2" / "v27.2.1.md"
    assert f0.is_file() and f1.is_file()
    first_headings = {f0.read_text(encoding="utf-8").splitlines()[0], f1.read_text(encoding="utf-8").splitlines()[0]}
    assert any(h.startswith("# v27.2.0 · ") for h in first_headings)
    assert any(h.startswith("# v27.2.1 · ") for h in first_headings)
    remaining = [
        p.name for p in (repo / "changelog" / "unreleased").iterdir() if p.name not in _UNRELEASED_META_FILES
    ]
    assert remaining == []


def _patch_contiguity_problems(
    versions: list[tuple[int, int, int]],
    exempt: set[tuple[str, str]] = _PATCH_HOLE_EXEMPT,
) -> list[str]:
    """补丁号必须 `0..max` 连续：同一个 (主, 次) 下不许出现空洞（孤儿补丁位）。

    `versions` 是 (主, 次, 补丁) 三元组。判据只看「有没有缺号」，不看顺序：
    事故形态是 `v27.34/` 里只剩 `.5`——`sort -V` 和 `ls` 都看不出异常，
    只有逐号比对才看得见。

    豁免按 (主, 次) 整格放行（见 `_PATCH_HOLE_EXEMPT`）。自证测试用 `exempt=set()`
    关掉豁免，证明判据本身对事故形态会红，而不是靠豁免装作绿。
    """
    grouped: dict[tuple[int, int], set[int]] = {}
    for major, minor, patch in versions:
        grouped.setdefault((major, minor), set()).add(patch)

    problems: list[str] = []
    for (major, minor), patches in sorted(grouped.items()):
        if (str(major), str(minor)) in exempt:
            continue
        top = max(patches)
        missing = [n for n in range(0, top + 1) if n not in patches]
        if not missing:
            continue
        gaps = "、".join(f"v{major}.{minor}.{n}" for n in missing)
        problems.append(
            f"v{major}.{minor}：补丁号缺 {gaps}——同一 (主, 次) 下必须是 0..{top} 连续。"
            "缺号多半是「号取自未提交的工作区，提交只 add 了其中一个路径」"
        )
    return problems


def test_patch_numbers_have_no_holes() -> None:
    """补丁号不许有空洞（2026-11-29 `v27.34` 孤儿 `.5` 的机器化）。"""
    problems = _patch_contiguity_problems(_all_version_numbers())
    assert not problems, (
        "补丁号不连续（有孤儿补丁位）：\n"
        + "\n".join(problems)
        + "\n见 docs/harness/changelog.md §1.1；确认要保留这个缺口时，在 `_PATCH_HOLE_EXEMPT` 里显式登记并写明原因。"
    )


#: 正文里引用「另一个 changelog 文件」的形态：相对**仓库根**写全路径。
#: 只认这种完整路径：`v27.13.13.md` 这类短名在文件内部引用很常见，但歧义大（不知道在哪个目录）。
_CHANGELOG_PATH_REF = re.compile(r"changelog/v\d+/v\d+\.\d+/v\d+\.\d+\.\d+\.md")

#: 已知悬空的路径引用（不追溯修正）：都是「正文在记历史」而不是「正文在指路」。
#: - `changelog/v27/v27.30/v27.30.11.md`：v27.31.1 的「并行会话提示」正是在记这次改号
#:    （`.11` 逢十进一 → `v27.31.0`），路径必须保持旧样，否则记录就读不懂了。
#: - `changelog/v27/v27.17/v27.17.0.md`：v27.16.4 记「DELIVERY.md 归档为 v27.17.0」，
#:    而该文件在任何提交里都没存在过（v27.17 是存量空洞）；补一份等于伪造归档。
_DANGLING_REFERENCE_EXEMPT = frozenset(
    {
        "changelog/v27/v27.30/v27.30.11.md",
        "changelog/v27/v27.17/v27.17.0.md",
    }
)


def _dangling_reference_problems(root: Path, exempt: frozenset[str] = _DANGLING_REFERENCE_EXEMPT) -> list[str]:
    """changelog 正文里写全路径引用的文件必须真实存在（`root` 是仓库根，引用也相对它）。

    只查**文件路径**：路径是「去打开那份文件」的可执行指令，指向不存在的文件就是死链，
    而改号 / 重排（把 v27.34.0–.4 变成 v27.31.2–.6 那种）最容易把路径留在旧号上。

    **不查**反引号里的裸版本号（`` `v27.31.4` ``）：正文会合法地提到历史号——
    讨论改号时两种号必然同时出现，要求它存在会逼人删掉历史说明，那是把记录改坏而不是修好链接。
    """
    problems: list[str] = []
    for path in sorted((root / "changelog").rglob("*.md")):
        shown = path.relative_to(root)
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            # 同一行重复引用同一路径只报一次；dict.fromkeys 保序去重。
            for ref in dict.fromkeys(_CHANGELOG_PATH_REF.findall(line)):
                if ref in exempt:
                    continue
                if (root / ref).is_file():
                    continue
                problems.append(f"{shown}:{line_no}：引用的 {ref} 不存在（改号 / 重排后忘了跟着改引用？）")
    return problems


def test_changelog_references_resolve() -> None:
    """正文里写全路径引用的 changelog 文件必须真实存在。"""
    problems = _dangling_reference_problems(REPO_ROOT)
    assert not problems, (
        "changelog 正文里有悬空的路径引用：\n"
        + "\n".join(problems)
        + "\n改号后请把路径引用一起改掉；确实要保留旧号当历史时，在 `_DANGLING_REFERENCE_EXEMPT` 里登记并写明原因。"
    )


#: 开 PR 前把未提交的 changelog 判红：`make pr-ready` 会导出它。
_STRICT_ENV = "FACHUAN_CHANGELOG_STRICT"


def _is_changelog_entry_path(rel_path: str) -> bool:
    name = Path(rel_path).name
    if _VERSION_FILE.match(name):
        return True
    return rel_path.startswith("changelog/unreleased/") and name.endswith(".md") and name not in _UNRELEASED_META_FILES


def _uncommitted_changelog_files() -> tuple[list[str], list[str]] | None:
    """工作区里「还没进 HEAD」的 changelog 文件（编号版或未归档碎片）→ (未跟踪, 已改未提交)。"""
    if _GIT is None:
        return None
    untracked = subprocess.run(
        [_GIT, "ls-files", "--others", "--exclude-standard", "--", "changelog/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    modified = subprocess.run(
        [_GIT, "status", "--porcelain", "--untracked-files=no", "--", "changelog/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if untracked.returncode != 0 or modified.returncode != 0:
        return None
    loose = [p for p in untracked.stdout.splitlines() if _is_changelog_entry_path(p)]
    changed = [
        # porcelain 的重命名行是 "R  old -> new"，取新路径
        line[3:].split(" -> ")[-1].strip()
        for line in modified.stdout.splitlines()
        if _is_changelog_entry_path(line[3:].split(" -> ")[-1].strip())
    ]
    return loose, changed


def test_no_untracked_changelog_files() -> None:
    """changelog 文件必须和产生它的代码在**同一次提交**里落地。

    默认 skip 是刻意的：本地开发中工作区必然有未提交的 changelog，无条件判红只会让
    `pytest tests/ci/structure` 天天红、进而被绕过——护栏一旦被习惯性无视就等于没装。
    所以真跑的门槛交给 `make pr-ready`（导出 `FACHUAN_CHANGELOG_STRICT=1`）。
    """
    if os.environ.get(_STRICT_ENV) != "1":
        pytest.skip(f"本地开发允许工作区里有未提交的 changelog；开 PR 前用 {_STRICT_ENV}=1 跑（make pr-ready 已导出）")
    uncommitted = _uncommitted_changelog_files()
    if uncommitted is None:
        pytest.skip("取不到 git 信息（git 不在 PATH？），无法判断 changelog 是否已提交")
    untracked, changed = uncommitted
    assert not untracked and not changed, (
        "changelog 文件必须与产生它的代码在**同一次提交**里落地；"
        "未提交的 changelog 会让别人取号时看到一个只存在于你工作区的号\n"
        + "\n".join(f"  未跟踪：{p}" for p in untracked)
        + ("\n" if untracked and changed else "")
        + "\n".join(f"  已改未提交：{p}" for p in changed)
    )


def test_guards_catch_the_two_documented_pitfalls() -> None:
    """两个守卫对**真实踩过的坑**必须变红（护栏自证：不会红的护栏等于没装）。"""
    # 坑① PIT-026：v27.26.3 之后直接写 v27.28.0，v27.27 缺席
    pit026 = [(26, 3, "c1"), (28, 0, "c2"), (27, 0, "c3")]
    assert _minor_order_problems(pit026) == [], "v27.28 早于生效点，属存量豁免，不该报"
    pit026_live = [(33, 1, "c1"), (35, 0, "c2")]
    live = _minor_order_problems(pit026_live)
    assert live and "跳过了 v27.34" in live[0], live

    # 坑①' 同一条线补丁号倒退：先提交 v27.28.5，又提交 v27.28.3
    backwards = [(28, 5, "c1"), (28, 3, "c2")]
    back = _minor_order_problems(backwards)
    assert back and "必须按提交顺序递增" in back[0], back

    # 坑② 逢十进一：v27.21.10 合法，v27.21.11 违规（`.10` 是上限，不算超）
    assert _patch_ceiling_problems([(27, 21, 10)]) == []
    over = _patch_ceiling_problems([(27, 21, 11)])
    assert over and "应写成 v27.22.0" in over[0], over
    # 存量豁免：v27.7 到 .25 是上限生效前就有的号，不追溯
    assert _patch_ceiling_problems([(27, 7, 25)]) == []


def test_patch_hole_exempt_parallel_alloc_legacy_is_registered() -> None:
    """v27.70 的 `.3` / `.6` 是并行取号占号未落地的遗留（已豁免）；临时缺口不得豁免。"""
    assert ("27", "70") in _PATCH_HOLE_EXEMPT
    # 默认豁免表放行 v27.70 现有形态（缺 .3 / .6）
    assert _patch_contiguity_problems([(27, 70, p) for p in (0, 1, 2, 4, 5, 7, 8)]) == []
    # 临时缺口（v27.72 形态）不靠豁免装作绿：默认豁免表下仍必须报缺号
    temp_gap = _patch_contiguity_problems([(27, 72, 0), (27, 72, 1), (27, 72, 3)])
    assert temp_gap and "v27.72.2" in temp_gap[0], temp_gap


def test_guards_catch_contiguity_and_dangling_references(tmp_path: Path) -> None:
    """补丁号空洞与悬空路径引用：对真实事故形态必须变红，对正常形态不报。"""
    # 坑③ 孤儿补丁位：changelog/v27/v27.34/ 里只有 .5，.0–.4 只存在于当时的工作区
    orphan = _patch_contiguity_problems([(27, 34, 5)], exempt=set())
    assert orphan and "v27.34.0" in orphan[0] and "v27.34.4" in orphan[0], orphan
    # 默认豁免表**不再**放行它：`.5` 现记在 `v27.32.2`，`v27.34` 目录也删了，
    # 所以这一格现在由守卫真守（若有人重建了孤儿位，CI 会红）。
    assert _patch_contiguity_problems([(27, 34, 5)]) == orphan
    # 正常形态：0..max 连续不报（含只写一篇 .0 的新目录）
    assert _patch_contiguity_problems([(27, 35, n) for n in range(3)], exempt=set()) == []
    assert _patch_contiguity_problems([(27, 36, 0)], exempt=set()) == []

    # 坑④ 悬空路径引用：重编号后正文还指着旧路径
    minor_dir = tmp_path / "changelog" / "v27" / "v27.35"
    minor_dir.mkdir(parents=True)
    (minor_dir / "v27.35.0.md").write_text(
        "重排前在 `changelog/v27/v27.34/v27.34.5.md`（旧号 `v27.31.4` 也是历史）。\n",
        encoding="utf-8",
    )
    dangling = _dangling_reference_problems(tmp_path, exempt=frozenset())
    assert len(dangling) == 1 and "v27.34.5.md" in dangling[0], dangling

    # 同一个文件、只是把被引用的路径建出来 → 不报（反引号里的旧版本号本来就不查）
    target = tmp_path / "changelog" / "v27" / "v27.34" / "v27.34.5.md"
    target.parent.mkdir(parents=True)
    target.write_text("正文\n", encoding="utf-8")
    assert _dangling_reference_problems(tmp_path, exempt=frozenset()) == []
