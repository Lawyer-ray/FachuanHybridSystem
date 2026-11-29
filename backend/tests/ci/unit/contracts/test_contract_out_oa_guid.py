"""ContractOut 必须暴露律所ID（law_firm_oa_guid）。

## 为什么这条要有测试

律所 OA 的开票申请页 / 案件归档页 / 用印登记页，都可以用「案件 GUID 拼参数」在本机浏览器
**秒开**（admin 的「申请开票」早就这么干）。前端要拼这个地址就必须拿到 GUID。

历史做法是从 `law_firm_oa_url` 的 `keyid=` 参数里抠——但那个字段可能为空（老数据、
只在后台填了律所ID 的合同），一抠不到就只能退回服务端 Playwright（登录 → 查案号 →
搜案件 → 填表，几十秒）。把 GUID 放进契约后，「能不能秒开」不再取决于数据是否完整。

这条测试守的就是这个契约：字段被谁从 `Meta.fields` 里删掉，前端会静默退回慢链路，
没有任何报错——所以必须在这里红一次。
"""

from __future__ import annotations

from apps.contracts.schemas.contract_schemas import ContractOut


def test_contract_out_exposes_law_firm_oa_guid() -> None:
    fields = ContractOut.model_fields
    assert "law_firm_oa_guid" in fields, "ContractOut 少了 law_firm_oa_guid，前端将无法本机直开 OA 页面"


def test_law_firm_oa_guid_is_nullable() -> None:
    """模型上是 blank=True / null=True：未绑定律所ID 的合同必须是 None 而不是校验失败。"""
    field = ContractOut.model_fields["law_firm_oa_guid"]
    assert field.is_required() is False
