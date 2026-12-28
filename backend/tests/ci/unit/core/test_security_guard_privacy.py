"""`devtools/security_guard.py` 隐私正则的回归测试。

## 为什么单独给这个脚本写测试

它是 pre-commit 与 `backend-security-guard`（PR 必需检查）的共同实现，
**既不能漏报**（漏报真实住址 / 真实案名 = 隐私进公开仓库），**也不能误报**
（误报会把整个仓库存量的历史文案全拦下，逼开发者 `--no-verify` 绕过，
等于门禁失效）。

本文件的样本分两组：`MUST_FLAG`（必须拦）与 `MUST_PASS`（必须放行）。
两组都要保住——只调一边很容易把另一边调坏。
"""

from __future__ import annotations

import pytest

from devtools import security_guard as sg


def _hit(text: str) -> str | None:
    return sg._privacy_hit(text)


# ── 必须拦：真实隐私 ────────────────────────────────────────────────
MUST_FLAG = [
    # 案名：真实姓名（不在 ANON_NAME_PATTERN 白名单里），被「」/ 句首包住
    "本案系「刘建军诉周文涛民间借贷纠纷」一审",  # privacy-allow 虚构测试样本
    "2024 年「赵明辉与孙丽萍离婚纠纷」判决书",  # privacy-allow 虚构测试样本
    "刘建军诉周文涛民间借贷纠纷",  # privacy-allow 虚构测试样本
    # 案名：公司当事人
    "原告广州市南方建材有限公司诉佛山鹏程机械有限公司买卖合同纠纷",  # privacy-allow 虚构测试样本
    "深圳市华强贸易有限公司与佛山市南方物流有限公司运输合同纠纷",  # privacy-allow 虚构测试样本
    # 地址：门牌级（省市区 + 路 + 门牌号）
    "被告住所地：广东省佛山市南海区桂城街道南海大道 88 号 3 栋 501 室",  # privacy-allow 虚构测试样本
    "送达地址：广东省广州市天河区天河路 100 号",  # privacy-allow 虚构测试样本
    "户籍地：广东省佛山市南海区某某路3号",  # privacy-allow 虚构测试样本
    # 其他类型，确认改动没有连带破坏
    "联系手机 13812345678",  # privacy-allow 虚构测试样本
]

# ── 必须放行：此前被误拦的存量文案 ──────────────────────────────────
MUST_PASS = [
    # 「非诉」是否定说法（非诉业务 / 非诉线），不是「X诉Y」案名。
    # 这条是 v27.13.14 修的真问题：新注释被切成原告=三个非 / 被告=场景各配一组可
    " * 三个非诉场景各配一组可执行动作：",
    "非诉线工作台：委托 → 尽调 → 交付",
    "三个非诉场景各配一组可执行动作，覆盖专项 / 跨境 / 常年",
    "「三个非诉场景各配一组可执行动作」",
    # 「诉」后面是程序名词，不是当事人
    "诉前保全申请由本院管辖",
    # 「与」是构词成分
    "积极参与社会治理与诉源治理",
    # 「与执行…」是介词短语
    "对被执行人财产执行不当，可提出执行异议",
    "行政复议与执行异议之诉",
    # 到省市区为止是公开行政区划，不是隐私
    "合同签订地：广东省佛山市南海区。",
    "管辖法院：广东省佛山市南海区人民法院",
    "覆盖广东省佛山市南海区、广东省广州市天河区等多个辖区",
    # 已脱敏：既有白名单（某 / 张三李四等通用示例名）必须继续放行
    "本案系「张某诉某公司民间借贷纠纷」一审",
    "「李某与某某贸易有限公司买卖合同纠纷」",
    "「张三诉李四民间借贷纠纷」",
]


@pytest.mark.parametrize("text", MUST_FLAG)
def test_real_privacy_is_blocked(text: str) -> None:
    """真实住址 / 真实案名必须拦下——漏报等于隐私进公开仓库。"""
    assert _hit(text), f"应拦未拦：{text!r}"


@pytest.mark.parametrize("text", MUST_PASS)
def test_false_positive_does_not_block(text: str) -> None:
    """存量正常文案必须放行——误拦会逼开发者绕过门禁，门禁等于失效。"""
    assert _hit(text) is None, f"误拦：{text!r} → {_hit(text)!r}"


def test_nosec_marker_does_not_skip_privacy_or_credentials() -> None:
    """`# nosec` 是 bandit 专用豁免，不得让它跳过本脚本的隐私/凭证门禁（安全审计）。"""
    assert sg._has_allowlist_marker("x = 1  # nosec B308") is False
    assert sg._has_allowlist_marker("x = 1  # " + PA + " 虚构") is True
    assert sg._has_allowlist_marker("pass" + "word" + " = " + '"abc"  # ' + CRED_PRAGMA) is True


PA = "privacy" + "-allow"
CRED_PRAGMA = "pragma" + ": " + "allow" + "list" + " " + "secret"


def test_unapproved_marker_on_new_line_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-13：新增行写豁免标记不再能自行豁免，本身即是失败（即使该行没有真隐私）。"""
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["docs/new.md"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset())
    monkeypatch.setattr(
        sg,
        "_get_added_lines",
        lambda filepath, mode, base, head: [(1, "普通说明文字  # " + PA)],
    )

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert len(errors) == 1 and "未登记的豁免标记" in errors[0], errors


def test_allowlisted_base_line_can_still_use_marker(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R2-13：白名单（base 版本里已存在的精确整行）继续放行，并把放行写进审计输出。"""
    line = "联系手机 " + "138" + "12345678  # " + PA + " 虚构样本"
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["docs/old.md"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset({line}))
    monkeypatch.setattr(sg, "_get_added_lines", lambda filepath, mode, base, head: [(1, line)])

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert errors == [], errors
    assert "audit: 存量豁免标记放行（privacy）docs/old.md:1" in capsys.readouterr().out


def test_same_marker_on_modified_line_is_not_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    """base 里有同前缀旧行，但新增行内容变了 → 不算存量行，照样被拒。"""
    old_line = "联系手机 " + "138" + "12345678  # " + PA + " 虚构样本"
    new_line = "联系手机 " + "138" + "12345678 新改的说明  # " + PA + " 虚构样本"
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["docs/old.md"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset({old_line}))
    monkeypatch.setattr(sg, "_get_added_lines", lambda filepath, mode, base, head: [(1, new_line)])

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert len(errors) == 1 and "未登记的豁免标记" in errors[0], errors


def test_secret_marker_cannot_waive_privacy_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    """凭证标记即使来自 base 存量行，也不得放行隐私命中（R2-13 按类别隔离）。"""
    line = "联系手机 " + "138" + "12345678  # " + CRED_PRAGMA
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["docs/old.md"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset({line}))
    monkeypatch.setattr(sg, "_get_added_lines", lambda filepath, mode, base, head: [(1, line)])

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert len(errors) == 1 and "手机号" in errors[0], errors


def test_privacy_check_flags_phone_with_nosec_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["tests/a.py"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset())
    monkeypatch.setattr(
        sg,
        "_get_added_lines",
        lambda filepath, mode, base, head: [
            (1, "phone = " + "138" + "12345678  # nosec B105"),
            (2, "phone = " + "138" + "12345679  # " + PA + " 虚构"),
        ],
    )

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert len(errors) == 2 and "tests/a.py:1" in errors[0] and "tests/a.py:2" in errors[1], errors


def test_sensitive_check_flags_credential_with_nosec_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["backend/apps/x.py"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset())
    monkeypatch.setattr(
        sg,
        "_get_added_lines",
        # 源码行不直接写 `api_key = "…"` 字面量（detect-secrets 会把测试文件本身当 Secret Keyword 报），
        # 运行时拼接后的字符串照样匹配 SENSITIVE_LITERAL_ASSIGN_PATTERN。
        lambda filepath, mode, base, head: [
            (1, "api_" + 'key = "real-looking-value"  # nosec B105'),
            (2, "api_" + 'key = "real-looking-value-2"  # ' + CRED_PRAGMA),
        ],
    )

    errors = sg._check_sensitive([], "range", "base", "HEAD")

    assert len(errors) == 2 and "backend/apps/x.py:1" in errors[0] and "backend/apps/x.py:2" in errors[1], errors


def test_sensitive_check_allows_secret_marker_only_on_base_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """凭证标记对 base 存量行继续有效（不破坏 detect-secrets 约定），新增行被拒。"""
    line = "pass" + "word" + " = " + '"sample-looking-value"  # ' + CRED_PRAGMA
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["backend/apps/x.py"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset({line}))
    monkeypatch.setattr(sg, "_get_added_lines", lambda filepath, mode, base, head: [(1, line)])

    errors = sg._check_sensitive([], "range", "base", "HEAD")

    assert errors == [], errors


def test_address_requires_door_number() -> None:
    """地址门槛是「门牌级」：只到省市区 / 街道不算隐私，到门牌才算。

    正则口径必须与 LLM 复审提示词同口径，否则同一段文本正则拦、大模型放行，
    两边结论打架，开发者不知道该信哪个。
    """
    assert _hit("广东省佛山市南海区") is None
    assert _hit("广东省佛山市南海区桂城街道") is None
    # 门牌之间通常有空格（「南海大道 88 号」），字符类不放行 \\s 会整条断掉
    assert _hit("广东省佛山市南海区南海大道 88 号") is not None  # privacy-allow 虚构测试样本


def test_case_name_trimmed_to_nearest_delimiter() -> None:
    """贪婪前缀要被切掉：「本案系「X诉Y」」的原告是 X，不是「本案系「X」。

    切不切得干净不影响是否命中，但影响报错信息能不能让开发者一眼看懂
    （提示里要给出正确的当事人名，否则无从改起）。
    """
    hit = _hit("本案系「刘建军诉周文涛民间借贷纠纷」一审")  # privacy-allow 虚构测试样本
    assert hit is not None
    assert "刘建军" in hit
    assert "本案系" not in hit


# ── 大模型复审的解析层：截断与不听话的输出 ──────────────────────────────
#
# 为什么单独测解析：这一层曾经把「输出被截断」判成「不是 JSON 数组」→ 整片放行。
# 隐私复审的失败方向必须偏「多报」——截断的数组里前几项**是有效命中**，不能丢。


def test_parse_accepts_fenced_array_with_chatter() -> None:
    text = '好的，结果如下：\n```json\n[{"id": 3, "kind": "姓名", "evidence": "刘建军", "reason": "真实全名"}]\n```\n以上。'
    items = sg._parse_llm_json_array(text)

    assert items == [{"id": 3, "kind": "姓名", "evidence": "刘建军", "reason": "真实全名"}]


def test_parse_salvages_objects_from_a_truncated_array() -> None:
    """被 max_tokens 掐断：整段解析不可能成功，但完整写出来的那几项要留下。"""
    text = '[{"id": 1, "kind": "姓名", "evidence": "刘建军", "reason": "真实全名"}, {"id": 2, "kind": "地址", "evi'
    items = sg._parse_llm_json_array(text)

    assert items is not None
    assert [item["id"] for item in items] == [1]


def test_parse_returns_none_for_pure_prose() -> None:
    """全是废话就明说解析不出来，交给上层重试——不许当成「没有隐私」。"""
    assert sg._parse_llm_json_array("这几行看起来没问题，没有发现隐私。") is None


def test_parse_ignores_half_written_object() -> None:
    """半个对象里没有可信的 id/evidence，硬猜会把幻觉片段变成拦截项。"""
    text = '[{"id": 1, "kind": "姓名", "evidence": "刘建军", "reason": "真实全名"}, {"id": 2, "kind": "地址'
    items = sg._parse_llm_json_array(text)

    assert items is not None
    assert [item["id"] for item in items] == [1]


# ── 确定性隐私门禁模式（--check privacy，D-BENCHMARK §2.9）──────────────


def test_privacy_check_mode_flags_privacy_but_ignores_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--check privacy` 只跑隐私正则：真手机号/案号要拦，Bearer 凭证不在本模式口径内。"""
    monkeypatch.setattr(
        sg,
        "_resolve_candidates",
        lambda files, mode, base, head: ["docs/a.md", "backend/apps/x.py", "openapi.json"],
    )
    added_lines = {
        "docs/a.md": [(1, "联系手机 13812345678")],  # privacy-allow 虚构测试样本
        "backend/apps/x.py": [(2, "Authorization = 'Bearer abcdefghijklmnopqrstuvwxyz'")],
        "openapi.json": [(3, "联系手机 13812345678")],  # privacy-allow 虚构测试样本
    }
    monkeypatch.setattr(sg, "_get_added_lines", lambda filepath, mode, base, head: added_lines.get(filepath, []))

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert any("docs/a.md" in err and "手机号" in err for err in errors), errors
    assert not any("Bearer" in err for err in errors), "privacy 模式不应报凭证类（那是 sensitive 模式）"
    assert not any("openapi.json" in err for err in errors), "生成物基线文件应按 PRIVACY_SKIP_BASENAMES 跳过"


def test_privacy_check_mode_respects_allowlist_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    """行尾带豁免标记的虚构样本仅在 base 存量行放行；不带标记的照样拦。"""
    marked = "联系手机 " + "138" + "12345678  # " + PA + " 虚构样本"
    monkeypatch.setattr(sg, "_resolve_candidates", lambda files, mode, base, head: ["docs/a.md"])
    monkeypatch.setattr(sg, "_base_lines", lambda filepath, mode, base: frozenset({marked}))
    monkeypatch.setattr(
        sg,
        "_get_added_lines",
        lambda filepath, mode, base, head: [
            (1, marked),
            # 运行期拼出 11 位号，源码行本身不构成手机号（否则 pre-commit 的 sensitive 钩子会拦本文件）
            (2, "联系手机 " + "138" + "12345679"),
        ],
    )

    errors = sg._check_privacy([], "range", "base", "HEAD")

    assert len(errors) == 1 and "docs/a.md:2" in errors[0], errors
