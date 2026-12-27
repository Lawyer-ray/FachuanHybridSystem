using System.Text.RegularExpressions;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Guards the CONTRACT.md hard rule that Fachuan.Core stays free of WinUI/Windows-only APIs
/// (cross-platform unit tests) and that the Shell does not introduce XAML Frame/Page navigation
/// without a deliberate decision (pattern borrowed from FluentHub ArchitectureBoundaryTests, MIT).
/// </summary>
public class ArchitectureBoundaryTests
{
    [Fact]
    public void Core_DoesNotReferenceWindowsUiAssemblies()
    {
        var bad = typeof(CopilotStore).Assembly.GetReferencedAssemblies()
            .Select(a => a.Name ?? "")
            .Where(n => n.StartsWith("Microsoft.UI", StringComparison.Ordinal)
                || n.StartsWith("Microsoft.Windows", StringComparison.Ordinal)
                || n.StartsWith("Windows.UI", StringComparison.Ordinal)
                || n.StartsWith("Windows.Foundation", StringComparison.Ordinal))
            .ToList();
        Assert.Empty(bad);
    }

    [Fact]
    public void Core_SourceHasNoWinUiNamespaces()
    {
        var core = Path.Combine(FindRepoRoot(), "native", "windows", "Fachuan.Core");
        Assert.True(Directory.Exists(core), $"Core directory not found: {core}");
        var rx = new Regex(@"\b(?:Microsoft\.UI|Windows\.UI|Windows\.Foundation|Microsoft\.Web\.WebView2)\b");
        var hits = new List<string>();
        foreach (var file in Directory.EnumerateFiles(core, "*.cs", SearchOption.AllDirectories))
        {
            var text = File.ReadAllText(file);
            // Strip line comments so doc comments mentioning the rule do not self-trigger.
            text = Regex.Replace(text, @"//[^\n]*", "");
            if (rx.IsMatch(text)) hits.Add(Path.GetRelativePath(core, file));
        }
        Assert.Empty(hits);
    }

    [Fact]
    public void Shell_HasNoFrameOrPageNavigation()
    {
        var shell = Path.Combine(FindRepoRoot(), "native", "windows", "Fachuan.Shell");
        Assert.True(Directory.Exists(shell), $"Shell directory not found: {shell}");
        var rx = new Regex(@"<\s*(?:Frame|Page)\b|:\s*Page\b|\bMicrosoft\.UI\.Xaml\.Navigation\b");
        var hits = new List<string>();
        foreach (var file in Directory.EnumerateFiles(shell, "*.*", SearchOption.AllDirectories))
        {
            if (!file.EndsWith(".cs", StringComparison.Ordinal) && !file.EndsWith(".xaml", StringComparison.Ordinal)) continue;
            var text = File.ReadAllText(file);
            if (file.EndsWith(".cs", StringComparison.Ordinal))
            {
                text = Regex.Replace(text, @"//[^\n]*", "");
            }
            if (rx.IsMatch(text)) hits.Add(Path.GetRelativePath(shell, file));
        }
        Assert.Empty(hits);
    }

    [Fact]
    public void Shell_DispatcherTickHandlersAreGuardedAndTimersKeptInFields()
    {
        // DispatcherQueueTimer.Tick exceptions bypass Application.UnhandledException and kill the
        // process; every tick handler must go through Ui.OnTick (which guards) and every timer must
        // be stored in a field (a locally scoped timer is collected and silently stops firing).
        var shell = Path.Combine(FindRepoRoot(), "native", "windows", "Fachuan.Shell");
        var hits = new List<string>();
        foreach (var file in Directory.EnumerateFiles(shell, "*.cs", SearchOption.AllDirectories))
        {
            // Ui.cs itself defines OnTick and wraps the raw Tick handler.
            if (Path.GetFileName(file) == "Ui.cs") continue;
            var raw = File.ReadAllText(file);
            var text = Regex.Replace(raw, @"//[^\n]*", "");
            if (Regex.IsMatch(text, @"\.Tick\s*\+=")) hits.Add(Path.GetRelativePath(shell, file) + ": raw .Tick +=");
            if (Regex.IsMatch(text, @"\b(?:var|[\w.]*DispatcherQueueTimer\??)\s+\w+\s*=\s*[^;]*CreateTimer\("))
            {
                hits.Add(Path.GetRelativePath(shell, file) + ": CreateTimer assigned to local var");
            }
        }
        Assert.Empty(hits);
    }

    [Fact]
    public void ShortcutCatalog_MatchesMainWindowAccelerators()
    {
        // F1 table (ShortcutCatalog) and real accelerators (MainWindow.xaml + code-registered Ctrl+,)
        // must not drift apart silently. Ctrl+Shift+Tab shares the Ctrl+Tab handler, and Ctrl+Enter
        // is scoped to the composer (BotChatView) instead of a window accelerator.
        var root = FindRepoRoot();
        var xamlPath = Path.Combine(root, "native", "windows", "Fachuan.Shell", "MainWindow.xaml");
        var catalogPath = Path.Combine(root, "native", "windows", "Fachuan.Shell", "Services", "ShortcutCatalog.cs");
        var mainCsPath = Path.Combine(root, "native", "windows", "Fachuan.Shell", "MainWindow.xaml.cs");
        var xaml = File.ReadAllText(xamlPath);
        var catalogSrc = File.ReadAllText(catalogPath);
        var mainCs = File.ReadAllText(mainCsPath);

        // Match both self-closing and paired KeyboardAccelerator elements; modifiers are compared
        // as a set in a fixed Ctrl,Alt,Shift order so XAML attribute order never causes false drift.
        var gestures = new HashSet<string>(StringComparer.Ordinal);
        foreach (Match m in Regex.Matches(xaml, @"<KeyboardAccelerator\b([^>]*?)(?:/>|>\s*</KeyboardAccelerator>)"))
        {
            var attrs = m.Groups[1].Value;
            var keyMatch = Regex.Match(attrs, @"Key=""([^""]+)""");
            if (!keyMatch.Success) continue;
            var modMatch = Regex.Match(attrs, @"Modifiers=""([^""]+)""");
            var mods = modMatch.Success ? modMatch.Groups[1].Value : "";
            var key = NormalizeKey(keyMatch.Groups[1].Value);
            var set = new HashSet<string>(StringComparer.Ordinal);
            foreach (var raw in mods.Split(',', StringSplitOptions.RemoveEmptyEntries))
            {
                switch (raw.Trim())
                {
                    case "Control": set.Add("Ctrl"); break;
                    case "Menu": set.Add("Alt"); break;
                    case "Shift": set.Add("Shift"); break;
                    case "None": break;
                    case var other when other.Length > 0: set.Add(other); break;
                }
            }
            var modPrefix = string.Join("+", new[] { "Ctrl", "Alt", "Shift" }.Where(set.Contains));
            var gesture = modPrefix.Length > 0 ? $"{modPrefix}+{key}" : key;
            if (gesture == "Ctrl+Shift+Tab") continue; // same handler as Ctrl+Tab
            gestures.Add(gesture);
        }

        var catalog = new HashSet<string>(StringComparer.Ordinal);
        foreach (Match m in Regex.Matches(catalogSrc, @"new ShortcutDescriptor\(""([^""]+)"""))
        {
            catalog.Add(m.Groups[1].Value);
        }

        Assert.NotEmpty(gestures);
        foreach (var g in gestures)
        {
            Assert.True(catalog.Contains(g), $"MainWindow accelerator '{g}' is missing from ShortcutCatalog (F1 table)");
        }
        // Reverse check: an F1 entry with no real accelerator is stale documentation. Ctrl+Enter is
        // scoped to the composer and Ctrl+, is registered in code (VirtualKey 0xBC; XAML has no
        // OemComma) — both are expected exceptions.
        var codeRegistered = new HashSet<string>(StringComparer.Ordinal) { "Ctrl+,", "Ctrl+Enter" };
        foreach (var g in catalog)
        {
            Assert.True(gestures.Contains(g) || codeRegistered.Contains(g),
                $"ShortcutCatalog entry '{g}' has no matching accelerator in MainWindow.xaml/.cs");
        }
        Assert.Matches(@"\(Windows\.System\.VirtualKey\)0xBC", mainCs);
        Assert.Contains("Ctrl+,", catalog);
        Assert.Contains("Ctrl+Enter", catalog);
    }

    [Fact]
    public void CtrlW_Handler_UsesWmClose_NotWindowClose()
    {
        var path = Path.Combine(FindRepoRoot(), "native", "windows", "Fachuan.Shell", "MainWindow.xaml.cs");
        var src = File.ReadAllText(path);
        // The shortcut body lives in CloseWindowViaWmClose (shared by the XAML accelerator and the
        // WebView2 bridge, R1 F-01); AccelCloseWindow_Invoked must still delegate to it.
        var handlerIdx = src.IndexOf("private void AccelCloseWindow_Invoked", StringComparison.Ordinal);
        Assert.True(handlerIdx >= 0, "AccelCloseWindow_Invoked handler missing (Ctrl+W accelerator without handler)");
        var handlerEnd = src.IndexOf("\n    private ", handlerIdx + 10, StringComparison.Ordinal);
        var handlerBody = handlerEnd > handlerIdx ? src[handlerIdx..handlerEnd] : src[handlerIdx..];
        Assert.Contains("WindowAccelerator.CloseWindow", handlerBody);
        var idx = src.IndexOf("private void CloseWindowViaWmClose", StringComparison.Ordinal);
        Assert.True(idx >= 0, "CloseWindowViaWmClose helper missing (Ctrl+W accelerator without WM_CLOSE body)");
        var end = src.IndexOf("\n    private void ", idx + 10, StringComparison.Ordinal);
        var body = end > idx ? src[idx..end] : src[idx..];
        // Strip line comments so the explanatory comment mentioning Window.Close() does not trip it.
        body = Regex.Replace(body, @"//[^\n]*", "");
        Assert.Contains("PostMessageW", body);
        Assert.Contains("WmClose", body);
        // Window.Close() would bypass AppWindow.Closing (CloseToTray) — never call it here.
        Assert.DoesNotContain(".Close()", body.Replace("\r", ""));
    }

    private static string NormalizeKey(string key)
    {
        // Special display forms for the catalog's arrow/number labels, otherwise normalize through
        // the real Windows.System.VirtualKey enum so e.g. "Tab" vs "TAB" can't silently diverge.
        switch (key)
        {
            case "Number1": return "1";
            case "Number2": return "2";
            case "Number3": return "3";
            case "Number4": return "4";
            case "Number5": return "5";
            case "Number6": return "6";
            case "Number7": return "7";
            case "Number8": return "8";
            case "Number9": return "9";
            case "Left": return "←";
            case "Right": return "→";
        }
        // Fachuan.Core.Tests targets net8.0 (no Windows SDK ref), so canonicalize common key
        // spellings locally; unknown keys pass through unchanged (safer than guessing).
        foreach (var known in KnownKeys)
        {
            if (string.Equals(known, key, StringComparison.OrdinalIgnoreCase)) return known;
        }
        return key;
    }

    private static readonly string[] KnownKeys =
    {
        "Tab", "Enter", "Escape", "Space", "Back", "Delete", "Up", "Down", "Left", "Right",
        "Home", "End", "PageUp", "PageDown", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
        "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z",
        "Number0", "Number1", "Number2", "Number3", "Number4", "Number5", "Number6", "Number7", "Number8", "Number9",
    };

    private static string FindRepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "native", "windows", "Fachuan.sln")))
            {
                return dir.FullName;
            }
            dir = dir.Parent;
        }
        // Fall back to the well-known checkout path so the test still fails loudly (not skipped).
        return "/home/huangsong/Downloads/Coding/AI/FachuanHybridSystem";
    }
}
