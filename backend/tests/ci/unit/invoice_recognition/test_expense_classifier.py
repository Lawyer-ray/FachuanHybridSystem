"""费用科目分类（services/expense_classifier.py）单元测试。

真实样本取自现场任务 14/13/12：同一类费用在不同发票上写法不同，旧「智能分组」
（模板里 3 条硬编码关键词）会漏掉机票款 / 旅游服务 / 综费 / 餐饮费，业务招待与
员工福利根本没有规则。这里把「18 个碎键 → 6 个科目」的口径钉住。
"""

from __future__ import annotations

import pytest

from apps.invoice_recognition.services.expense_classifier import (
    SUBJECT_ENTERTAIN,
    SUBJECT_FUEL,
    SUBJECT_MEAL,
    SUBJECT_TRAVEL,
    SUBJECT_WELFARE,
    build_merge_config,
    canonical_subject,
    classify_project_key,
    classify_record_subject,
    learn_subject_map,
    normalize_project_key,
)


class TestNormalizeProjectKey:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("*汽油*95号", "汽油95号"),  # 商家的 *汽油**汽油*95号 被解析成的脏 key
            ("95#车用汽油(ⅥB)", "95#车用汽油"),  # 尾部规格括注（罗马数字经 NFKC 归一）
            ("95#车用汽油（VIB）", "95#车用汽油"),
            (" *生产生活服务* 代订房费 ", "生产生活服务代订房费"),
            ("餐饮服务", "餐饮服务"),
            ("", ""),
        ],
    )
    def test_normalize(self, raw: str, expected: str) -> None:
        assert normalize_project_key(raw) == expected


class TestClassifyProjectKey:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            # —— 现场 18 个碎键实测口径 ——
            ("代订房费", SUBJECT_TRAVEL),
            ("机票款", SUBJECT_TRAVEL),
            ("旅游团费", SUBJECT_TRAVEL),
            ("房费", SUBJECT_TRAVEL),
            ("旅游服务", SUBJECT_TRAVEL),
            ("团费", SUBJECT_TRAVEL),
            ("住宿费", SUBJECT_TRAVEL),
            ("综费", SUBJECT_TRAVEL),
            ("餐费", SUBJECT_MEAL),
            ("餐饮服务", SUBJECT_MEAL),
            ("餐饮费", SUBJECT_MEAL),  # 旧规则写的是 '餐费'，这个键自己反而漏了
            ("95#车用汽油", SUBJECT_FUEL),
            ("95#车用汽油(ⅥB)", SUBJECT_FUEL),
            ("92#VIB汽油", SUBJECT_FUEL),
            ("95#汽油", SUBJECT_FUEL),
            ("*汽油*95号", SUBJECT_FUEL),
            ("方便食品", SUBJECT_ENTERTAIN),
            ("预付卡", SUBJECT_WELFARE),
            # —— 常见补充 ——
            ("通行费", "通行费"),
            ("办公用品", "办公费"),
            ("快递费", "快递费"),
            ("咨询服务费", "服务费"),
        ],
    )
    def test_classify_real_world_keys(self, key: str, expected: str) -> None:
        assert classify_project_key(key) == expected

    @pytest.mark.parametrize("key", ["", "other", "男衬衫", "会议室"])
    def test_unknown_key_is_not_guessed(self, key: str) -> None:
        assert classify_project_key(key) is None

    def test_hotel_is_not_drinks(self) -> None:
        """「酒」不能当关键词：否则「酒店」会被归到业务招待。"""
        assert classify_project_key("酒店住宿费") == SUBJECT_TRAVEL

    def test_meal_service_is_not_generic_service(self) -> None:
        assert classify_project_key("餐饮服务") == SUBJECT_MEAL


class TestClassifyRecordSubject:
    def test_falls_back_to_seller_name(self) -> None:
        """项目名称列没抽出来的票（任务 13 有一整组 key='other'）用销方兜底。"""
        # 销方名照抄票面业务字段，不是当事人信息；公司名本身为虚构示例
        assert classify_record_subject("", "某某市示例餐饮服务有限公司") == SUBJECT_MEAL  # privacy-allow 虚构样例

    def test_project_name_wins(self) -> None:
        assert classify_record_subject("机票款", "某某餐饮公司") == SUBJECT_TRAVEL

    def test_nothing_recognisable(self) -> None:
        assert classify_record_subject("", "") is None


class TestCanonicalSubject:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("差旅费", "差旅费"),
            ("加油费", "汽油费"),  # 任务 12 用户自己起的组名
            ("过路费", "通行费"),
            ("招待费", "业务招待"),
            ("男衬衫", None),  # 用户自起的非科目名不学
            ("", None),
        ],
    )
    def test_canonical(self, name: str, expected: str | None) -> None:
        assert canonical_subject(name) == expected


class TestLearnSubjectMap:
    def test_learns_from_history(self) -> None:
        configs = [
            [{"name": "差旅费", "keys": ["代订房费", "机票款"]}],
            [{"name": "加油费", "keys": ["95#车用汽油"]}],  # 别名归一成 汽油费
        ]

        learned = learn_subject_map(configs)

        assert learned["代订房费"] == SUBJECT_TRAVEL
        assert learned["95#车用汽油"] == SUBJECT_FUEL

    def test_majority_wins(self) -> None:
        configs = [
            [{"name": "差旅费", "keys": ["综费"]}],
            [{"name": "业务招待", "keys": ["综费"]}],
            [{"name": "差旅费", "keys": ["综费"]}],
        ]

        assert learn_subject_map(configs)["综费"] == SUBJECT_TRAVEL

    def test_tie_goes_to_most_recent_task(self) -> None:
        configs = [
            [{"name": "业务招待", "keys": ["团费"]}],
            [{"name": "差旅费", "keys": ["团费"]}],  # 更近的任务
        ]

        assert learn_subject_map(configs)["团费"] == SUBJECT_TRAVEL

    def test_user_defined_group_names_are_not_learned(self) -> None:
        learned = learn_subject_map([[{"name": "男衬衫", "keys": ["男衬衫"]}]])
        assert learned == {}

    def test_tolerates_garbage(self) -> None:
        assert learn_subject_map([[{"name": None, "keys": None}, "not-a-dict", {}]]) == {}


class TestBuildMergeConfig:
    def test_saved_config_is_kept_and_new_key_joins_same_subject_group(self) -> None:
        saved = [{"id": "餐费", "name": "餐饮费", "keys": ["餐费", "餐饮服务"]}]

        config = build_merge_config(["餐费", "餐饮服务", "餐饮费"], saved=saved)

        assert config == [{"id": "餐费", "name": "餐饮费", "keys": ["餐费", "餐饮服务", "餐饮费"]}]

    def test_new_subject_creates_group(self) -> None:
        config = build_merge_config(["机票款", "餐费"], saved=[])

        assert [(g["name"], g["keys"]) for g in config] == [
            ("差旅费", ["机票款"]),
            ("餐饮费", ["餐费"]),
        ]

    def test_learned_beats_keyword_rules(self) -> None:
        """用户手调过的科目优先于关键词表。"""
        config = build_merge_config(["方便食品"], saved=[], learned={"方便食品": "员工福利"})

        assert config[0]["name"] == "员工福利"

    def test_unknown_key_stays_standalone(self) -> None:
        config = build_merge_config(["男衬衫"], saved=[])

        assert config == [{"id": "男衬衫", "name": "男衬衫", "keys": ["男衬衫"]}]

    def test_does_not_duplicate_or_drop_keys(self) -> None:
        saved = [{"id": "差旅费", "name": "差旅费", "keys": ["房费"]}]

        config = build_merge_config(["房费", "住宿费", "机票款", "男衬衫"], saved=saved)

        keys = [key for group in config for key in group["keys"]]
        assert sorted(keys) == sorted(["房费", "住宿费", "机票款", "男衬衫"])
        assert len(keys) == len(set(keys))

    def test_empty_saved_groups_are_dropped(self) -> None:
        config = build_merge_config(["餐费"], saved=[{"id": "x", "name": "餐饮费", "keys": []}])

        assert [(g["name"], g["keys"]) for g in config] == [("餐饮费", ["餐费"])]
