"""文档解析器工厂"""

import logging
from typing import Any

from django.db import DatabaseError

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.services.document_parse_provider_service import ParseProviderService
from apps.document_parsing.protocols.document_parser_protocol import IDocumentParserProtocol

logger = logging.getLogger(__name__)


class ParserFactory:
    """文档解析器工厂

    根据配置或参数创建对应的解析器后端。

    新增后端只需在 _BACKEND_REGISTRY 注册一行，无需改 create_parser 逻辑：
        _BACKEND_REGISTRY["xxx"] = "apps.document_parsing.services.backends.xxx_backend.XxxBackend"
    """

    # 后端注册表：backend name → 后端类路径（延迟 import，避免循环依赖）
    # 每个后端类必须支持 timeout 关键字参数（云端）或 **kwargs（本地）
    _BACKEND_REGISTRY: dict[str, str] = {
        "mineru": "apps.document_parsing.services.backends.mineru_backend.MineruBackend",
        "textin": "apps.document_parsing.services.backends.textin_backend.TextinBackend",
        "local": "apps.document_parsing.services.backends.local_backend.LocalBackend",
        # 本地版面（Docling，macOS / Linux 皆可）：未装 docling 时内部降级 local，
        # 见 layout_backend 模块注释
        "layout": "apps.document_parsing.services.backends.layout_backend.LayoutBackend",
        "macos_accel": "apps.document_parsing.services.backends.macos_accel_backend.MacosAccelBackend",
        # Office（docx/xlsx/xls）：本地读 OOXML，毫秒级，无需云服务/DS
        "office": "apps.document_parsing.services.backends.office_backend.OfficeBackend",
        # DeepSeek OCR：凭证在 SystemConfig（DEEPSEEK_OCR_API_KEY），不走 DocumentParseProvider
        "deepseek": "apps.document_parsing.services.backends.deepseek_backend.DeepSeekOCRBackend",
    }


# ↓↓ 由 ParserFactory 下沉的模块级纯函数（四层架构静态方法棘轮）
def _load_backend_class(class_path: str) -> type:
    """从完整路径加载后端类（延迟 import）"""
    module_path, class_name = class_path.rsplit(".", 1)
    import importlib

    module = importlib.import_module(module_path)
    backend_cls: type = getattr(module, class_name)
    return backend_cls


# ↓↓ 由 ParserFactory 下沉的模块级纯函数（四层架构静态方法棘轮）
def _instantiate(backend_cls: type, **kwargs: Any) -> IDocumentParserProtocol:
    """实例化后端，透传所有 kwargs（timeout、显式凭证、provider 等）。"""
    return backend_cls(**kwargs)  # type: ignore[no-any-return]


# ↓↓ 由 ParserFactory 下沉的模块级纯函数（四层架构静态方法棘轮）
def create_parser(
    backend: str = "auto",
    **kwargs: Any,
) -> IDocumentParserProtocol:
    """创建解析器

    Args:
        backend: 后端类型
            - "mineru": MinerU API（云端）
            - "textin": TextinParse API（云端，xparse-client SDK）
            - "local": 本地 PyMuPDF + OCR
            - "auto": 根据「解析平台」管理页按优先级自动选择
        **kwargs: 传递给后端的参数（如 timeout、provider）

    Returns:
        IDocumentParserProtocol 解析器实例
    """
    if backend in (None, "", "auto"):
        backend = resolve_auto_backend()

    class_path = ParserFactory._BACKEND_REGISTRY.get(backend)
    if class_path is None:
        raise ValueError(f"未知的后端类型: {backend}")

    backend_cls = _load_backend_class(class_path)
    return _instantiate(backend_cls, **kwargs)


#: 可显式锁定的云端平台（与 _BACKEND_REGISTRY 的键一致）
#:
#: ``deepseek`` 是唯一**凭证不在 DocumentParseProvider** 的平台：它的 Key 放在
#: SystemConfig 的 ``DEEPSEEK_OCR_API_KEY``（见 ``_system_config_data/_service_configs.py``）。
#: 因此它「可用与否」的判据与另两个不同，见 ``_deepseek_configured``。
CLOUD_BACKEND_CHOICES: tuple[str, ...] = ("mineru", "textin", "deepseek")

#: 自动模式：按优先级挑，失败可切下一个
AUTO_BACKEND = "auto"

#: 本机版面后端名（``_BACKEND_REGISTRY`` 的键；本机跑 Docling，macOS / Linux 皆可）
LOCAL_LAYOUT_BACKEND = "layout"

#: macOS 原生加速 sidecar 版面后端名（``_BACKEND_REGISTRY`` 的键）
MACOS_ACCEL_LAYOUT_BACKEND = "macos_accel"

#: 没有任何可用云平台时，``auto`` 是否允许落到**本机**版面后端（``layout``，或显式开启且
#: 可用的 ``macos_accel``；SystemConfig；默认关）。
#:
#: 为什么默认关：``layout`` 在本机跑 Docling（MPS + Apple Vision OCR），同一份 37 页卷宗要
#: 几十秒，且是单机的 CPU/GPU。它至今只由材料预处理**显式点名**（经
#: ``resolve_local_layout_backend()`` 选后端），默认打开等于把所有走 ``auto`` 的入口一起换成
#: 这条慢路径。
#: 反过来，「有版面块和坐标」确实比「只有文本行」强，所以留一个**显式**开关，而不是靠平台
#: 探测自动决定——开不开是部署的选择，不该由代码替部署拍板。
ALLOW_LOCAL_LAYOUT_KEY = "DOCUMENT_PARSE_ALLOW_LOCAL_LAYOUT"

#: 读 SystemConfig 开关时视为「读不到」的失败族：配置表不可用 + 缓存层抖动。
#:
#: 复用 ``CACHE_ERRORS`` 而不是自己列类型（同源 idiom 见 ``mcp_sources._READ_ERRORS``）：
#: 缓存层的失败模式归那个元组所有，漏掉它的后果实测过——Redis 不可达时 ``cache.get``
#: 抛 ``redis.exceptions.RedisError``（既不是 ``OSError`` 也不是 ``RuntimeError``），于是
#: 「读一个开关」会把 ``create_parser("auto")`` 整条链带下去。
SWITCH_READ_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, *CACHE_ERRORS)


# ↓↓ 由 ParserFactory 下沉的模块级纯函数（四层架构静态方法棘轮）
def _deepseek_configured() -> bool:
    """DeepSeek OCR 是否可用的唯一判据：SystemConfig 里有没有 Key。

    刻意不复用 ``ParseProviderService``：DeepSeek 是单一渠道，凭证放 SystemConfig
    （用户明确要求「在系统配置里加一个默认项」），没有 provider 行可查。
    """
    try:
        from apps.core.services.system_config_service import SystemConfigService

        return bool(str(SystemConfigService().get_value("DEEPSEEK_OCR_API_KEY", "") or "").strip())
    except SWITCH_READ_ERRORS:  # pragma: no cover - 读不到配置时不阻断其它平台
        logger.warning("读取 DEEPSEEK_OCR_API_KEY 失败，按未配置处理", exc_info=True)
        return False


def _allow_local_layout() -> bool:
    """``DOCUMENT_PARSE_ALLOW_LOCAL_LAYOUT``（默认 ``0`` = 关）。

    读不到就按**关**处理（失败族见 ``SWITCH_READ_ERRORS``，含 pytest-django 拒绝无库
    访问时抛的 ``RuntimeError``）：开关代表运维的显式意图，猜成「开」会悄悄改掉默认
    行为，而这个开关的全部意义就是「不改默认行为」。
    """
    try:
        from apps.core.services.system_config_service import SystemConfigService

        raw = str(SystemConfigService().get_value(ALLOW_LOCAL_LAYOUT_KEY, "0") or "")
    except SWITCH_READ_ERRORS:
        logger.warning("读取 %s 失败，按关闭处理", ALLOW_LOCAL_LAYOUT_KEY, exc_info=True)
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _local_layout_available() -> bool:
    """本机能不能真跑版面后端：Docling 可用（macOS / Linux 同等对待）或 macos_accel sidecar 已开且可用。

    判据**复用** ``layout_backend`` 的 ``_docling_module_missing`` 与
    ``macos_accel_backend`` 的开关/可用性判断，不另写一份：它们就是各后端降级链的
    前几级，抄一份迟早劈叉，而劈叉的表现是「auto 选了 layout，parse 时又降级回 local」
    ——白付探测和排障成本，拿到的仍是本地文本行。
    平台不再是前提：Linux/Ubuntu 上 docling 跑 CPU + 可用 OCR 后端，见 layout_backend。
    """
    from apps.document_parsing.services.backends import layout_backend, macos_accel_backend

    if not layout_backend._docling_module_missing():
        return True
    return macos_accel_backend.is_macos_accel_enabled() and macos_accel_backend.is_macos_accel_available()


def resolve_local_layout_backend() -> str:
    """本机版面后端选路：``macos_accel``（显式开启且 sidecar 可用）或 ``layout``。

    开关判定复用 ``macos_accel_backend.is_macos_accel_enabled()``（只有显式 ``1/true/yes``
    才算开），不复制环境变量解析；默认开关关时恒返回 ``layout``，不探活 sidecar。
    """
    from apps.document_parsing.services.backends import macos_accel_backend

    if macos_accel_backend.is_macos_accel_enabled() and macos_accel_backend.is_macos_accel_available():
        return MACOS_ACCEL_LAYOUT_BACKEND
    return LOCAL_LAYOUT_BACKEND


def _local_layout_auto_allowed() -> bool:
    """没有云平台时能不能落本机版面：开关开了**且**本机真能用任一版面后端。

    两件事必须分开判：开关是运维意图，可用性是机器事实。只看开关会让「没装 docling 的机器
    上有人开了开关」变成一条每次解析都报「未知后端」的坑；只看可用性则等于默认行为被机器
    替人改了。
    """
    if not _allow_local_layout():
        return False
    if _local_layout_available():
        return True
    logger.info(
        "%s 已开启，但本机版面后端不可用（未安装 docling 且 macos_accel sidecar 未开/不可用），auto 仍回退 local",
        ALLOW_LOCAL_LAYOUT_KEY,
    )
    return False


def resolve_cloud_backends(cloud_backend: str | None = None) -> list[str]:
    """给出**按尝试顺序**排列的云端平台列表。

    这是「容灾」与「锁定」两种意图的统一入口：

    · ``auto``（默认）：按优先级排序的全部可用平台。调用方从第一个开始试，
      失败再试下一个 —— 这就是容灾。
    · ``mineru`` / ``textin``（锁定）：**只返回这一个**。锁定意味着可预期：
      若允许它偷偷降级到另一个平台，用户拿它做的比对/复核就失去意义，
      而且计费也会落到他没选的平台上。所以锁定时不提供备选。
    · 调用方传入的平台若未配置，返回空表 —— 让上层明确报"该平台不可用"，
      而不是悄悄换成别的（同样是为了可预期）。

    Args:
        cloud_backend: ``auto`` / ``mineru`` / ``textin``；None 视同 auto。

    Returns:
        平台类型名列表（按尝试顺序）；空表表示没有可用平台。
    """
    want = str(cloud_backend or AUTO_BACKEND).strip().lower()

    providers = ParseProviderService.get_providers()
    deepseek_ready = _deepseek_configured()
    if not providers and not deepseek_ready:
        return []
    ordered = sorted(providers, key=lambda p: (p.priority, p.pk))

    if want and want != AUTO_BACKEND:
        if want not in CLOUD_BACKEND_CHOICES:
            # 未知值：按 auto 处理而不是静默失败——调用方传脏值时仍能出结果
            logger.warning("未知的 cloud_backend=%r，按 auto 处理", cloud_backend)
            want = AUTO_BACKEND
        elif want == "deepseek":
            # 它没有 provider 行，可用性只看 SystemConfig 有没有填 Key
            if deepseek_ready:
                logger.info("锁定解析平台: deepseek")
                return ["deepseek"]
            logger.warning("指定的解析平台未启用: deepseek（DEEPSEEK_OCR_API_KEY 未配置）")
            return []
        else:
            picked = [str(p.provider_type) for p in ordered if str(p.provider_type) == want]
            if picked:
                logger.info("锁定解析平台: %s", want)
            else:
                logger.warning("指定的解析平台未启用: %s", want)
            return picked

    # auto：全部已启用平台，按优先级；去重（同类型配多个平台时只留最先的）
    seen: set[str] = set()
    out: list[str] = []
    for provider in ordered:
        pt = str(provider.provider_type)
        if pt in seen:
            continue
        seen.add(pt)
        out.append(pt)
    # DeepSeek 追加在**最后**：它是「MinerU/Textin 整批失败时的兜底」，不是默认首选。
    # 默认首选的取舍（快 vs 稳）属于产品决策，不该由这里替用户定；想让它当首选就显式锁定。
    if deepseek_ready and "deepseek" not in seen:
        out.append("deepseek")
    logger.info("auto 解析平台尝试顺序: %s", " -> ".join(out) or "(无)")
    return out


def resolve_auto_backend() -> str:
    """auto 模式：选择优先级最高的启用云平台；没有可用云平台时回退本机后端。

    下发回调参数之前要先知道 auto 实际落到哪个平台，否则不知道要不要带回调、
    带哪个平台的，所以这个内部函数额外提供一个公开名字供任务执行侧使用。

    本机版面后端（``resolve_local_layout_backend()``：默认 ``layout``，macOS sidecar 显式
    开启且可用时为 ``macos_accel``）**只在** ``DOCUMENT_PARSE_ALLOW_LOCAL_LAYOUT=1`` 且确实
    没有可用云平台时才被选中（且本机要真能跑 Docling 或 sidecar，否则仍回退 ``local``）；
    有云平台时它不参与竞争——云端有版面块与更强的表格识别，也不占本机 CPU/GPU。

    「可用云平台」只认 ``CLOUD_BACKEND_CHOICES``：``DocumentParseProvider.ProviderType``
    现在也有 ``layout`` 这个值，provider 表里出现一行 layout 时不能把它当成云平台。
    """
    providers = [
        provider
        for provider in ParseProviderService.get_providers()
        if str(provider.provider_type) in CLOUD_BACKEND_CHOICES
    ]
    if not providers:
        if _local_layout_auto_allowed():
            local_layout = resolve_local_layout_backend()
            logger.info("无可用解析平台，auto 回退到本机版面后端 %s", local_layout)
            return local_layout
        logger.info("未配置任何解析平台，auto 回退到 local")
        return "local"
    providers = sorted(providers, key=lambda p: (p.priority, p.pk))
    best = str(providers[0].provider_type)
    logger.info("auto 选择解析平台: %s (%s)", providers[0].name, best)
    return best
