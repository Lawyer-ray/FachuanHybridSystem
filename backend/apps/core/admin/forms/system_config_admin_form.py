"""SystemConfig Admin 表单。"""

from __future__ import annotations

from typing import Any, cast

from django import forms
from django.core.exceptions import ValidationError

from apps.core.config.metadata import ENUM_CONFIGS, MULTI_KEY_CONFIGS
from apps.core.models import SystemConfig
from apps.core.security.secret_codec import SecretCodec
from apps.core.security.secret_display import SecretValueUndecryptable, reveal_stored_value

#: 支持多凭证的配置项（单一定义在 ``apps.core.config.metadata``，此处保留历史别名供既有测试导入）。
_MULTI_KEY_CONFIGS = set(MULTI_KEY_CONFIGS)

#: 枚举型配置：key → ((值, 展示文案), ...)（单一定义在 ``apps.core.config.metadata``）。
_ENUM_CONFIGS: dict[str, tuple[tuple[str, str], ...]] = ENUM_CONFIGS


class SystemConfigAdminForm(forms.ModelForm):  # pragma: no cover
    class Meta:  # pragma: no cover
        model = SystemConfig
        fields = "__all__"
        widgets = {
            "value": forms.Textarea(attrs={"rows": 6}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        super().__init__(*args, **kwargs)
        self.fields["value"].widget.attrs.setdefault("rows", 6)

        instance = self.instance
        if not instance or not instance.pk:
            return

        # 枚举型配置换成下拉框：把自由文本 Textarea 换成 Select。
        # 必须在 instance 就绪后做——新建页（无 pk）还没有 key，无从判断类型。
        # secret 优先：敏感值必须保留「留空=不修改」的文本框语义，不能变成下拉枚举。
        choices = None if instance.is_secret else _ENUM_CONFIGS.get(str(instance.key or ""))
        if choices:
            current = str(instance.value or "")
            # 库里的值若不在此次枚举中（历史遗留值），补一条以免静默丢失。
            if current and current not in {value for value, _label in choices}:
                choices = (*choices, (current, f"{current}（当前值，非标准选项）"))
            self.fields["value"] = forms.ChoiceField(
                choices=choices,
                initial=current,
                required=False,
                label="值",
                help_text="从下拉框选择；非法值会导致运行时报错。",
            )

        if instance.is_secret and instance.value:
            # 2026-11-25 口径调整：直接把当前明文回填到「配置值」输入框。
            # 原先是"留空=不修改 + 不回显"（v27.3.0 安全审计），代价是管理员完全看不到
            # 自己存了什么，只能翻数据库。回填后「清空再保存」仍按原规则保留库中原值
            # （见 clean()），所以不会因为误清空而丢配置。
            try:
                self.initial["value"] = reveal_stored_value(str(instance.value))
            except SecretValueUndecryptable as exc:
                self.initial["value"] = ""
                self.fields["value"].help_text = str(exc)
            else:
                self.fields["value"].help_text = "已回填当前值（明文）。清空后保存会保留原值不变。"

        if instance.key in _MULTI_KEY_CONFIGS:
            hint = "支持多个 API Key，每行一个；也兼容逗号或分号分隔，调用时会自动轮询切换可用 Key。"
            existing = str(self.fields["value"].help_text or "")
            self.fields["value"].help_text = f"{existing} {hint}".strip() if existing else hint

    def clean(self) -> dict[str, Any]:  # pragma: no cover
        """表单级清洗：secret 值加密落库。

        注意：加密必须放在表单级 clean() 而非 clean_value()——Django 按字段声明顺序
        逐个清洗，SystemConfig.value 声明在 is_secret 之前，clean_value() 执行时
        cleaned_data 里还没有 is_secret（恒为 None），加密分支永不可达。
        """
        cleaned = super().clean()
        assert cleaned is not None  # super().clean() 返回 cleaned_data，校验阶段不会为 None
        value = str(cleaned.get("value") or "")
        if not value:
            # 安全审计：编辑既有 secret 配置时留空 → 保留库中密文原值，避免清空敏感配置
            if self.instance and self.instance.pk and self.instance.is_secret and self.instance.value:
                cleaned["value"] = self.instance.value
            return cleaned
        if not bool(cleaned.get("is_secret")):
            return cleaned
        try:
            cleaned["value"] = SecretCodec().encrypt(value)
        except RuntimeError as exc:
            raise ValidationError("缺少敏感配置加密密钥，无法保存 secret 配置。") from exc
        return cleaned
