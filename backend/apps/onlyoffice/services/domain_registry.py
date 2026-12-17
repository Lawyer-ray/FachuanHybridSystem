"""OnlyOffice 业务域注册表：一份文档属于哪个业务、怎么取、谁能看。

**为什么要这层**：`EditorSession.task_type` 早就预留了「未来接入其它业务域」，
但实现里三处写死了 `"contract_review"`——保存回写、取文件代理、内容版本。
于是起诉状 / 答辩状 / 和解协议这些同属「AI 出一批修订、律师逐条决策」的文书
没法复用复审台：加一个业务域要改三个分散的位置，且每处都要重复一遍权限口径。

注册表把「业务域 = 一组钩子」固化下来：

```
OODomain(
    key="contract_review",                  # 与 EditorSession.task_type 对应
    path_pattern=r"/api/v1/contract-review/(uuid)/(download|download-original)",
    get_owner_id=lambda task: task.user_id,
    resolve_file=lambda svc, task_id, which: svc.get_result_file(...) / svc.get_original_file(...),
    adopt_edited=lambda task_id, data, version_tag: svc.adopt_edited_output(...),
)
```

新增业务域（例如起诉状）只要在 `_registry` 里加一条，三处调用点自动支持，
权限判定也统一走 `is_owner_or_admin`。

**没有做过度抽象**：钩子只覆盖实际用到的四件事，不做通用「文档适配器」——
`Revision` 怎么定位、怎么写入是各业务自己的事，不塞进注册表。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from apps.core.exceptions import BusinessException

logger = logging.getLogger(__name__)

# 下载路径里的两种取法
WHICH_RESULT = "download"
WHICH_ORIGINAL = "download-original"


@dataclass(frozen=True)
class OODomain:
    """一个业务域的 OnlyOffice 接入钩子。"""

    key: str
    """与 EditorSession.task_type 对应的业务标识。"""

    path_pattern: str
    """DS 取文件代理放行的路径正则；第 1 组是业务主键，第 2 组（可选）是子路径。

    contract_review 的第 2 组是 download / download-original；contract_folder /
    case_folder 是 subpath；demo 域没有第 2 组（parse_path 会补空串）。"""

    get_owner_id: Callable[[Any], Any]
    """任务对象 → 属主 user id（权限判定用）。"""

    resolve_file: Callable[[Any, Any, str], Any]
    """(service, owner_id, which) → 产物文件 Path。"""

    adopt_edited: Callable[..., Any]
    """(session, data, version_tag) → 落库目标。

    统一收 session 而不是 owner_id：folder 域要从 `session.source_path`
    反解 subpath，只给 id 不够；review 域从 `session.task_id` 取即可。"""

    cast_id: Callable[[str], Any] = UUID
    """路径里第 1 组 → 业务主键。默认转 UUID（contract_review 是 UUID 主键）；
    contract / case 这类自增 int 主键需显式传 int。"""

    resolve_for_proxy: Callable[[Any, Any, str], Any] | None = None
    """更灵活的取文件钩子：(user, owner_id, rest) → Path。

    传了它就不走 `resolve_file` + `get_review_service`——有些业务域（如
    contract_folder）根本不是 review task，拿不到 review service，且需要
    从 query string 拼出 subpath。返回 None 表示无权/不存在。
    """

    def parse_path(self, path: str) -> tuple[Any, str] | None:
        m = re.match(self.path_pattern, path)
        if not m:
            return None
        # 第 2 组不是所有域都有：demo 域只需要 sid（路径里没有「取哪种文件」
        # 的语义），正则只有一组；直接 m.group(2) 会抛 IndexError 把代理打成 500。
        groups = m.groups()
        rest = groups[1] if len(groups) > 1 else ""
        return self.cast_id(groups[0]), (rest or "")


def _adopt_review(task_id: Any, data: bytes, version_tag: int) -> str:
    """审查产物落盘：交给 contract_review 的 service（它自己管版本命名与留档）。"""
    from apps.contract_review.services.wiring import get_review_service

    return get_review_service().adopt_edited_output(task_id, data, version_tag=version_tag)


def _contract_review_domain() -> OODomain:
    return OODomain(
        key="contract_review",
        # 分支顺序不能反：正则从左到右匹配，`download` 在前会把
        # `download-original` 截成 `download`（取错文件：拿到修订版而不是原稿）。
        # 不能用 `$` 锚定：真实下载路径带 `?fn=合同.docx` 查询串，
        # 锚定后整条路径都不匹配，代理会 404。
        path_pattern=r"^/api/v1/contract-review/([0-9a-f-]{36})/(download-original|download)(?:\?|$)",
        get_owner_id=lambda task: getattr(task, "user_id", None),
        resolve_file=lambda svc, task_id, which: (
            svc.get_result_file(task_id) if which == WHICH_RESULT else svc.get_original_file(task_id)
        ),
        adopt_edited=lambda session, data, version_tag: _adopt_review(session.task_id, data, version_tag),
    )


def _bound_folder_domain(
    *,
    key: str,
    path_pattern: str,
    label: str,
    make_service: Callable[[], Any],
) -> OODomain:
    """绑定文件夹域的通用构造（合同 contract_folder / 案件 case_folder 共用）。

    **为什么抽工厂**：两个域的接入面完全同构——DS 取文件走
    `resolve_for_proxy`（复用对应 browse service 的行级 ACL，代理不放宽权限），
    保存回写从 `session.source_path` 反解 owner + subpath 后原地覆写。差别只有
    路径前缀（/contracts/ vs /cases/）与 browse service 类；各写一份必然漂移
    （contract_folder 先接、case_folder 照抄时最容易抄漏回写细节）。

    **subpath 双层编码**：前端 `folderFileUrl` 先 encodeURIComponent 一次，
    `/onlyoffice/file` 的 `src` 参数又包一层。DS 只解开外层，后端拿到的仍是
    `%E5%90%88...` 字面百分号串，直接拼路径必然 404（编辑器报「文档打开失败」），
    两处都要 unquote 一次还原真实文件名。
    """

    def _resolve(_svc: Any, owner_id: Any, which: str) -> Any:
        # which 就是 subpath 原文（URL 里已 urlencode，Django 已解码）
        raise RuntimeError(f"{key} 取文件必须走 subpath：{which}")

    def _adopt_edited(session: Any, data: bytes, version_tag: int) -> Any:
        """DS 保存回写：把编辑产物写回文件夹。

        从 `session.source_path` 反解 owner_id + subpath，而不是另外存字段：
        落盘目标必须与「当初打开的是哪一份」严格一致，多存一份副本就可能
        指向别处。解析失败就报错让 DS 重试，绝不猜。

        **两条路**：
        - `session.pending_save_as_name` 为空 → 原地覆写原文件（不留备份）；
        - 非空 → 另存为新文件（同目录，同名自动加序号），**原文件不动**。

        **意图是一次性的：只有成功落盘才清空**。三个失败分支（解析失败、
        原地覆写抛错、另存抛错）一律不清——DS 在回调回 error 1 时会在几秒后
        重试，若失败时就先把意图清了，重试那一次就降级成「原地覆写」，
        律师点的是另存而原稿被改，属于不可逆损害。

        原地覆写那条路本身有更硬的保障：另存意图在 service 层已经被
        `sanitize_file_name` 清洗过（见 register_save_as_intent 的调用方），
        这里不重复清洗；但万一意图被外部写脏成空串之外的空格串，`strip()`
        后为空就当没有意图处理（绝不把「空白名」当成另存目标）。

        单人隔离：两人同开同一份时各有独立的 EditorSession 行（`user` 外键
        区分，unique 约束是 task_type + task_id + user），意图天然不串。
        注意落盘的是 DS 协同会话内容（同 key），谁触发保存都写同一份内容；
        有意图的那一方生效，没意图的那一方仍是原地覆盖——这正是各自点击时
        的语义。
        """
        from urllib.parse import unquote

        parsed = domain_for_path(session.source_path or "")
        if parsed is None or parsed[0].key != key:
            raise RuntimeError(f"无法从会话反解文件夹路径: {session.source_path}")
        owner_id = parsed[1]
        subpath = unquote(parsed[2])

        owner = getattr(session, "user", None)
        save_as_name = str(getattr(session, "pending_save_as_name", "") or "").strip()
        svc = make_service()
        # org_access 是请求中间件挂在 request 上的属性，用户模型本身没有；
        # 这里没有 request，必须按用户补算（带缓存），否则团队共享/extra_cases
        # 的行级 ACL 会退化为仅本人，共享文档的保存回写被拒。
        from apps.organization.middleware import get_or_compute_org_access

        org_access = get_or_compute_org_access(owner)

        if save_as_name:
            result = svc.save_new_file(
                owner_id=owner_id,
                subpath=subpath,
                name=save_as_name,
                data=data,
                user=owner,
                org_access=org_access,
                perm_open_access=False,
            )
            # 同名已存在时 service 会加 `_1` 序号，返回的才是真实落盘路径
            new_subpath = str((result or {}).get("subpath") or "")
            if not new_subpath:
                # 落盘了却拿不到目标路径 = 无法回给上层只能算失败，宁可让 DS 重试
                raise RuntimeError(f"另存后未返回目标路径: {save_as_name}")
            session.pending_save_as_name = ""
            logger.info("文件夹文件已另存: %s=%s 源=%s 新=%s v%d", label, owner_id, subpath, new_subpath, version_tag)
            return f"{owner_id}:{new_subpath}"

        _snapshot_before_overwrite(
            kind=key.removesuffix("_folder"),
            owner_id=owner_id,
            subpath=subpath,
            svc=svc,
            owner=owner,
            org_access=org_access,
            reason="editor_save",
        )

        svc.save_file_content(
            owner_id=owner_id,
            subpath=subpath,
            data=data,
            # 回写不校验 mtime：这次保存就是当前会话产生的，校验只会
            # 在「编辑器开着时文件被外部改动」这种少见场景下误报
            expect_mtime=None,
            user=owner,
            org_access=org_access,
            perm_open_access=False,
        )
        logger.info("文件夹文件已回写: %s=%s subpath=%s v%d", label, owner_id, subpath, version_tag)
        return f"{owner_id}:{subpath}"

    def _snapshot_before_overwrite(
        *,
        kind: str,
        owner_id: int,
        subpath: str,
        svc: Any,
        owner: Any,
        org_access: dict[str, Any] | None,
        reason: str,
    ) -> None:
        """覆盖之前把旧内容存成快照。

        **为什么要在这里做而不是在 `save_file_content` 里**：那是 `apps/core` 的
        通用基础设施，让它反向 import 业务 app 会搞乱分层（core 不依赖任何
        `apps.*`）。代价是「新增写路径要自己记得快照」——由结构测试兜住。

        读取失败只记 warning 不阻断保存：拿不到旧字节时拒绝落盘会让律师的
        编辑器从此永远存不上；而快照缺失是可观测、可修的数据缺陷，不是
        静默丢内容。
        """
        try:
            from apps.doc_workspace.services import snapshot_service

            path = svc.resolve_file(
                owner_id=owner_id,
                user=owner,
                org_access=org_access,
                perm_open_access=False,
                subpath=subpath,
            )
            old = Path(path).read_bytes()
            snapshot_service.capture(
                kind=kind,
                owner_id=owner_id,
                subpath=subpath,
                data=old,
                reason=reason,
                actor_kind=snapshot_service.ActorKind.HUMAN,
                actor_id=getattr(owner, "pk", None),
            )
        except (OSError, ValueError, RuntimeError, KeyError, AttributeError, BusinessException):
            # 只接「读文件 / 权限 / 业务校验 / 序列化」这几类可预期的失败。
            # `BusinessException` 必须在内：快照是**额外**的一次读，读的权限口径若与
            # 写路径不同（或文件不在预期的位置），不该因此把律师的保存整单拒掉。
            # 真正的编程错误（TypeError 等）仍然不吞——那说明代码坏了，得炸出来。
            logger.warning(
                "覆盖前快照失败（不影响本次保存）: %s=%s subpath=%s",
                kind,
                owner_id,
                subpath,
                exc_info=True,
            )

    def _resolve_proxy(user: Any, owner_id: int, subpath: str) -> Any:
        """按签名用户身份解析文件夹里的文件（权限口径与 REST 端点一致）。

        不自己判 ACL：直接调 browse service 的 resolve_file，它内部走各自的
        行级 ACL（合同 ContractAccessPolicy / 案件 CaseAccessPolicy）——
        代理绝不能比 REST 端点宽松。
        """
        from urllib.parse import unquote

        real_subpath = unquote(subpath)
        try:
            # 代理请求只拿得到签名解析出的 user，没有 request；按用户补算 org_access，
            # 否则团队共享/extra_cases 的合同与案件会被行级 ACL 拒成 404。
            from apps.organization.middleware import get_or_compute_org_access

            return make_service().resolve_file(
                owner_id=owner_id,
                user=user,
                org_access=get_or_compute_org_access(user),
                perm_open_access=False,
                subpath=real_subpath,
            )
        except Exception:
            logger.warning("OnlyOffice 代理取文件夹文件失败: %s=%s subpath=%s", label, owner_id, subpath, exc_info=True)
            return None

    return OODomain(
        key=key,
        # 第 2 组捕获 subpath 原文（Django 已在解析 query 时解码一次）
        path_pattern=path_pattern,
        cast_id=int,
        get_owner_id=lambda owner: getattr(owner, "owner_id", None),
        resolve_file=_resolve,
        adopt_edited=_adopt_edited,
        resolve_for_proxy=_resolve_proxy,
    )


def _contract_folder_domain() -> OODomain:
    """合同绑定文件夹里的单个文件（客户来件、发票、监督卡…）。

    以前文件夹里的 docx 只能下载——浏览器没有 docx 渲染器，`window.open`
    结果必然落到本地磁盘。注册进代理白名单后 DS 能拉这个文件，律师直接
    看内容（甚至就地改），保存回写覆写原文件（见 `_bound_folder_domain`）。
    """

    def _make() -> Any:
        from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

        return ContractFolderBrowseService()

    return _bound_folder_domain(
        key="contract_folder",
        path_pattern=r"^/api/v1/contracts/(\d+)/folder-file\?(?:.*?&)?subpath=([^&]*)",
        label="contract",
        make_service=_make,
    )


def _demo_domain() -> OODomain:
    """OnlyOffice 演示域：读写都被限定在 `MEDIA_ROOT/demo-sessions/<sid>/` 副本里。

    **为什么要独立业务域**：演示要真跑协同、修订署名与保存回写，但真实合同/
    案件域都带行级 ACL，演示文件又不在任何绑定文件夹里。这里用「sid 即凭证」
    代替 ACL：sid 由 uuid4 生成、32 hex 不可枚举，每次取文件都校验会话未过期；
    保存回写只覆写会话目录里的 `contract.docx`，绝不触碰 `demo_files/` 模板。

    取文件必须走 `resolve_for_proxy`：`resolve_file` 是 review service 的形状，
    演示域没有 task，调用它是编程错误，直接抛错而不是静默返回空。
    """

    def _resolve(_svc: Any, sid: Any, which: str) -> Any:
        raise RuntimeError(f"demo 域取文件必须走 resolve_for_proxy: {sid}/{which}")

    def _resolve_proxy(_user: Any, sid: Any, _rest: str) -> Any:
        from .demo_session import contract_path

        # 无 ACL：sid 是唯一凭证；contract_path 内部校验格式 + 过期 + 副本存在
        return contract_path(str(sid))

    def _adopt_edited(session: Any, data: bytes, version_tag: int) -> str:
        from .demo_session import DEMO_FILE_NAME, session_dir

        parsed = domain_for_path(session.source_path or "")
        if parsed is None or parsed[0].key != "demo":
            raise RuntimeError(f"无法从演示会话反解 sid: {session.source_path}")
        sid = str(parsed[1])
        directory = session_dir(sid)
        if directory is None:
            raise RuntimeError(f"演示会话不存在或已过期: {sid}")
        (directory / DEMO_FILE_NAME).write_bytes(data)
        logger.info("演示合同已回写: sid=%s v%d", sid, version_tag)
        return f"{sid}:{DEMO_FILE_NAME}"

    return OODomain(
        key="demo",
        # 只放行取文件路径；evidence 等端点不经过 DS 代理，无需注册
        path_pattern=r"^/api/v1/onlyoffice/demo/([0-9a-f]{32})/file(?:\?|$)",
        cast_id=str,
        get_owner_id=lambda sid: sid,
        resolve_file=_resolve,
        adopt_edited=_adopt_edited,
        resolve_for_proxy=_resolve_proxy,
    )


def _case_folder_domain() -> OODomain:
    """案件绑定文件夹里的单个文件（起诉状、证据、判决书…）——诉讼项目的文件主体。

    **为什么要它**：诉讼详情页（DealDetailPage）的合同常常没绑文件夹，文件
    全在案件绑定目录里；只注册 contract_folder 时这些 docx 点开仍是「下载」
    老逻辑。行为与合同域完全一致（预览 / 就地编辑 / 保存回写原地覆写），
    ACL 走 CaseAccessPolicy（在 CaseFolderBrowseService 内，与 REST 端点同口径）。
    """

    def _make() -> Any:
        from apps.cases.services.material.case_folder_browse_service import CaseFolderBrowseService

        return CaseFolderBrowseService()

    return _bound_folder_domain(
        key="case_folder",
        path_pattern=r"^/api/v1/cases/(\d+)/folder-file\?(?:.*?&)?subpath=([^&]*)",
        label="case",
        make_service=_make,
    )


_registry: dict[str, OODomain] = {}


def register_domain(domain: OODomain) -> None:
    _registry[domain.key] = domain


def get_domain(key: str) -> OODomain | None:
    return _registry.get(key)


def all_domains() -> list[OODomain]:
    return list(_registry.values())


def domain_for_path(path: str) -> tuple[OODomain, Any, str] | None:
    """按站内路径反查业务域。"""
    for domain in _registry.values():
        parsed = domain.parse_path(path)
        if parsed is not None:
            return domain, parsed[0], parsed[1]
    return None


def is_owner_or_admin(user: Any, owner_id: Any) -> bool:
    """统一的文档权限口径：属主或超管。各业务不再各写一遍。"""
    if user is None:
        return False
    if getattr(user, "is_superuser", False):
        return True
    return owner_id is not None and owner_id == getattr(user, "pk", None)


def _bootstrap() -> None:
    """内置业务域。新业务域在这里注册（或在自己的 apps.ready 里 register_domain）。"""
    register_domain(_contract_review_domain())
    register_domain(_contract_folder_domain())
    register_domain(_case_folder_domain())
    register_domain(_demo_domain())


_bootstrap()
