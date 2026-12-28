namespace Fachuan.Core;

/// <summary>
/// 捕获保护 / 隐私遮罩的输入条件（全部由 Shell 组装，Core 不依赖任何 UI 类型）。
/// 对应 macOS <c>ScreenShareStealthPlan.Conditions</c> 的四个布尔量。
/// </summary>
public readonly record struct CaptureProtectionConditions(
    bool IsEnabled = false,
    bool IsPrivacyShielded = false,
    bool IsSignedOut = false,
    bool IsTerminating = false);

/// <summary>窗口对屏幕捕获 / 录屏流的可见性语义。</summary>
public enum CaptureWindowVisibility
{
    /// <summary>可被其它进程读取窗口内容（对应 <c>SetWindowDisplayAffinity(hwnd, WDA_NONE)</c> / AppKit 默认 <c>.readOnly</c>）。</summary>
    Visible,

    /// <summary>从屏幕捕获合成帧中剔除（对应 <c>SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)</c> / AppKit <c>sharingType = .none</c>）。</summary>
    Hidden,
}

/// <summary>自家通知横幅策略。</summary>
public enum CaptureBannerPolicy
{
    /// <summary>正常弹出 Toast。</summary>
    Allow,

    /// <summary>临时抑制自家 Toast，防止通知正文在共享屏幕上泄露（改走窗内静默轻提示）。</summary>
    Suppress,
}

/// <summary>
/// 屏幕共享隐身护盾 + 隐私遮罩 + 自家通知抑制的纯值状态机
/// （移植自 macOS <c>ScreenShareStealthPlan</c>；System 层 <c>SetWindowDisplayAffinity</c> 由 Shell 落）。
/// </summary>
public static class CaptureProtectionPlan
{
    /// <summary><c>SetWindowDisplayAffinity</c> 的 <c>WDA_NONE</c>：不做捕获保护（还原值）。</summary>
    public const uint DisplayAffinityNone = 0x0;

    /// <summary><c>SetWindowDisplayAffinity</c> 的 <c>WDA_EXCLUDEFROMCAPTURE</c>：窗口从捕获合成帧中剔除（Win10 2004+）。</summary>
    public const uint DisplayAffinityExcludeFromCapture = 0x11;

    /// <summary>护盾是否真正生效：开启且未被隐私锁 / 退登 / 退出阻断。</summary>
    public static bool IsActive(CaptureProtectionConditions conditions)
        => conditions.IsEnabled
           && !conditions.IsPrivacyShielded
           && !conditions.IsSignedOut
           && !conditions.IsTerminating;

    /// <summary>全窗口目标可见性：生效 → <see cref="CaptureWindowVisibility.Hidden"/>；其余一律按账本还原。</summary>
    public static CaptureWindowVisibility WindowVisibility(CaptureProtectionConditions conditions)
        => IsActive(conditions) ? CaptureWindowVisibility.Hidden : CaptureWindowVisibility.Visible;

    /// <summary>是否必须还原全部已改写窗口（关闭护盾 / 隐私锁 / 退登 / 退出）。</summary>
    public static bool RequiresRestore(CaptureProtectionConditions conditions) => !IsActive(conditions);

    /// <summary>
    /// 自家通知横幅策略：护盾开关开启且未退出时抑制（隐私锁时仍保持抑制，避免锁屏态通知正文泄露）。
    /// 只影响自家 Toast / 托盘气泡；Windows 无系统级通知抑制 API。
    /// </summary>
    public static CaptureBannerPolicy BannerPolicy(CaptureProtectionConditions conditions)
        => conditions.IsEnabled && !conditions.IsTerminating
            ? CaptureBannerPolicy.Suppress
            : CaptureBannerPolicy.Allow;

    /// <summary>Shell 的 Toast / 托盘气泡入口取值：为 true 时提前 return，不发通知。</summary>
    public static bool ShouldSuppressOwnNotification(CaptureProtectionConditions conditions)
        => BannerPolicy(conditions) == CaptureBannerPolicy.Suppress;
}

/// <summary>置顶层级（对应 macOS <c>WindowPinLevel</c>）。</summary>
public enum WindowPinLevel
{
    Normal,
    Floating,
}

/// <summary>
/// 窗口置顶状态（移植自 macOS <c>WindowPinState</c>）。
/// Shell 侧落到 <c>OverlappedPresenter.IsAlwaysOnTop</c> 或 <c>SetWindowPos(HWND_TOPMOST)</c>；
/// 图标字形由 Shell 选（Segoe Fluent Icons），本类型只保留状态与文案。
/// </summary>
public readonly record struct WindowPinState
{
    public WindowPinState(bool isPinned = false) => IsPinned = isPinned;

    public WindowPinState(WindowPinLevel level) => IsPinned = level == WindowPinLevel.Floating;

    public bool IsPinned { get; }

    public WindowPinLevel Level => IsPinned ? WindowPinLevel.Floating : WindowPinLevel.Normal;

    public WindowPinState Toggled => new(!IsPinned);

    public string ActionTitle => IsPinned ? "取消置顶窗口" : "置顶当前窗口";

    public string StatusText => IsPinned ? "已置顶" : "未置顶";
}

/// <summary>剪贴板内容敏感度分级（移植自 macOS <c>PasteboardSensitivity</c>）。</summary>
public enum ClipboardSensitivity
{
    /// <summary>普通文本：仅在用户开启「免记入第三方剪贴板历史」时写隐形信标。</summary>
    Standard,

    /// <summary>案情敏感字段 / 脱敏前原文：强制写隐形信标，第三方历史工具应跳过。</summary>
    Sensitive,

    /// <summary>极高敏单次复制项（证件号、和解底价等）：强制写隐形信标，并在 60 秒后（若未被覆盖）自动清空。</summary>
    HighlySensitive,
}

/// <summary>
/// 一次剪贴板写入的隐私动作计划（纯值，「敏感度 × 免记入历史开关」矩阵可单测钉住）。
/// Windows 没有 nspasteboard.org 行业约定的隐形信标类型：<see cref="WritesConcealedMarkers"/> 在 Shell 侧
/// 映射为「不写入 / 以自定义剪贴板格式标记」，真正兜底靠 <see cref="SchedulesAutoClear"/> 的自动清空。
/// </summary>
public readonly record struct ClipboardWritePlan(ClipboardSensitivity Sensitivity, bool RespectHistoryOptOut = true)
{
    /// <summary>是否应尽量让第三方剪贴板历史器跳过该条。</summary>
    public bool WritesConcealedMarkers => Sensitivity != ClipboardSensitivity.Standard || RespectHistoryOptOut;

    /// <summary>是否启动 60 秒自动清空倒计时（仅极高敏）。</summary>
    public bool SchedulesAutoClear => Sensitivity == ClipboardSensitivity.HighlySensitive;
}

/// <summary>
/// 极高敏剪贴板条目自动清空的纯值判定（移植自 macOS <c>FachuanPasteboardAutoClear</c>）。
/// Windows 用 <c>GetClipboardSequenceNumber</c> 替 macOS 的 <c>changeCount</c>：到点后只有序列号仍等于
/// 写入时快照才清空；用户已复制别的内容（序列号变化）时绝不误清用户的新内容。
/// </summary>
public sealed record ClipboardAutoClearPlan
{
    /// <summary>极高敏条目默认存活时长（秒）。</summary>
    public const int DefaultLifetimeSeconds = 60;

    public ClipboardAutoClearPlan(long sequenceNumber, int lifetimeSeconds = DefaultLifetimeSeconds)
    {
        SequenceNumber = sequenceNumber;
        LifetimeSeconds = lifetimeSeconds > 0 ? lifetimeSeconds : DefaultLifetimeSeconds;
    }

    /// <summary>写入完成时记录的剪贴板序列号快照。</summary>
    public long SequenceNumber { get; }

    /// <summary>存活时长（秒）；非正值回落默认 60 秒。</summary>
    public int LifetimeSeconds { get; }

    /// <summary>倒计时是否已到点。</summary>
    public bool IsExpired(TimeSpan elapsed) => elapsed.TotalSeconds >= LifetimeSeconds;

    /// <summary>剪贴板序列号是否仍等于写入快照（未被用户覆盖）。</summary>
    public bool IsSequenceUnchanged(long currentSequenceNumber) => currentSequenceNumber == SequenceNumber;

    /// <summary>到点判定：倒计时已到点 <b>且</b> 序列号未变才应清空剪贴板。</summary>
    public bool ShouldClear(long currentSequenceNumber, TimeSpan elapsed)
        => IsExpired(elapsed) && IsSequenceUnchanged(currentSequenceNumber);
}
