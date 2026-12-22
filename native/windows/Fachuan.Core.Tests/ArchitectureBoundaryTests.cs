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
            if (Regex.IsMatch(text, @"\b(?:var|[\w.]*DispatcherQueueTimer)\s+\w+\s*=\s*[^;]*CreateTimer\("))
            {
                hits.Add(Path.GetRelativePath(shell, file) + ": CreateTimer assigned to local var");
            }
        }
        Assert.Empty(hits);
    }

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
