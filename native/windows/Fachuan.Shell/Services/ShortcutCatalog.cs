namespace Fachuan.Shell.Services;

/// <summary>One row of the in-app shortcut reference (F1). Single source for the table text.</summary>
public sealed class ShortcutDescriptor
{
    public ShortcutDescriptor(string gesture, string description)
    {
        Gesture = gesture;
        Description = description;
    }

    public string Gesture { get; }
    public string Description { get; }

    /// <summary>Line-level accessible name so Narrator reads "Ctrl+N，新建对话" as one item.</summary>
    public string AccessibleText => $"{Gesture}，{Description}";
}

/// <summary>
/// Keyboard shortcut reference shown by F1. Kept in sync with the KeyboardAccelerators declared in
/// MainWindow.xaml / registered in code (Ctrl+,); tests cannot reach WinUI, so the list is data-only.
/// </summary>
public static class ShortcutCatalog
{
    public static IReadOnlyList<ShortcutDescriptor> All { get; } = new[]
    {
        new ShortcutDescriptor("Ctrl+N", "新建对话"),
        new ShortcutDescriptor("Ctrl+K", "搜索会话（切到 Bot 并展开侧栏）"),
        new ShortcutDescriptor("Ctrl+F", "关闭错误提示条"),
        new ShortcutDescriptor("Ctrl+Shift+F", "搜索当前会话已加载消息"),
        new ShortcutDescriptor("Ctrl+R", "重新加载当前会话 / 网页"),
        new ShortcutDescriptor("Ctrl+1", "切换到 Bot 标签页"),
        new ShortcutDescriptor("Ctrl+2", "切换到 Web 标签页"),
        new ShortcutDescriptor("Ctrl+Tab", "在 Bot / Web 标签页之间切换"),
        new ShortcutDescriptor("Alt+←", "Web 标签页后退（仅网页有历史时）"),
        new ShortcutDescriptor("Ctrl+,", "打开设置"),
        new ShortcutDescriptor("Ctrl+Shift+S", "打开设置（兼容快捷键）"),
        new ShortcutDescriptor("Ctrl+Shift+K", "打开命令面板（会话 / 动作 / 技能 / 全局搜索）"),
        new ShortcutDescriptor("Ctrl+Shift+T", "打开任务中心"),
        new ShortcutDescriptor("Ctrl+Shift+P", "切换窗口置顶"),
        new ShortcutDescriptor("F1", "打开本快捷键列表"),
        new ShortcutDescriptor("Ctrl+Enter", "发送消息（Enter 换行；输入框内）"),
        new ShortcutDescriptor("Ctrl+W", "关闭窗口（开启“关闭到托盘”时隐藏到托盘）"),
    };
}
