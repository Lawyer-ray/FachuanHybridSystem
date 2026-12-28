using System.Text.RegularExpressions;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Guards native/windows/CONTRACT.md against drifting away from the implementation again
/// (audit R1 §2.5): ToolState enum names, window defaults/minimums, the Core file inventory,
/// every FACHUAN_* environment variable and every REST endpoint the Core actually calls.
/// Pattern borrowed from <see cref="ArchitectureBoundaryTests"/> (read source + assert text).
/// </summary>
public class ContractDriftTests
{
    [Fact]
    public void WindowPlacementConstants_MatchContract()
    {
        Assert.Equal(900, WindowPlacementEngine.MinWidthDip);
        Assert.Equal(620, WindowPlacementEngine.MinHeightDip);
        Assert.Equal(1320, WindowPlacementEngine.DefaultWidthDip);
        Assert.Equal(880, WindowPlacementEngine.DefaultHeightDip);

        var contract = File.ReadAllText(ContractPath());
        Assert.Contains("1320×880", contract);
        Assert.Contains("最小 900×620", contract);
        // The stale values called out by the audit must not come back.
        Assert.DoesNotContain("1440×900", contract);
        Assert.DoesNotContain("960×640", contract);
    }

    [Fact]
    public void ToolStateEnum_MatchesContract()
    {
        Assert.Equal(
            new[] { "Preparing", "Running", "Paused", "Ok", "Error", "Stopped" },
            Enum.GetNames<ToolState>());

        var contract = File.ReadAllText(ContractPath());
        Assert.Contains("ToolState { Preparing, Running, Paused, Ok, Error, Stopped }", contract);
        Assert.DoesNotContain("Running, Done, Cancelled, Failed", contract);
        // tool_result maps to Ok/Error (not Done/Failed) and tool_cancelled to Stopped.
        Assert.Contains("置 `Ok`/`Error`", contract);
        Assert.Contains("标记 `Stopped`", contract);
    }

    [Fact]
    public void Contract_ListsEveryCoreSourceFile()
    {
        var core = Path.Combine(RepoRoot(), "native", "windows", "Fachuan.Core");
        Assert.True(Directory.Exists(core), $"Core directory not found: {core}");
        var contract = File.ReadAllText(ContractPath());
        var missing = Directory.EnumerateFiles(core, "*.cs")
            .Select(f => Path.GetFileName(f))
            .Where(name => !contract.Contains(name, StringComparison.Ordinal))
            .OrderBy(name => name, StringComparer.Ordinal)
            .ToList();
        Assert.True(missing.Count == 0, "CONTRACT.md 目录树缺少 Core 文件：" + string.Join(", ", missing));
    }

    [Fact]
    public void Contract_ListsEveryEnvironmentVariableReadByTheWindowsClient()
    {
        var root = RepoRoot();
        var contract = File.ReadAllText(ContractPath());
        var used = new HashSet<string>(StringComparer.Ordinal);
        foreach (var dir in new[] { "Fachuan.Core", "Fachuan.Shell" })
        {
            foreach (var file in Directory.EnumerateFiles(Path.Combine(root, "native", "windows", dir), "*.cs", SearchOption.AllDirectories))
            {
                var src = Regex.Replace(File.ReadAllText(file), @"//[^\n]*", "");
                foreach (Match m in Regex.Matches(src, @"FACHUAN_[A-Z0-9_]+")) used.Add(m.Value);
            }
        }
        Assert.Contains(AppPaths.DataDirVariable, used);
        var missing = used.Where(v => !contract.Contains(v, StringComparison.Ordinal))
            .OrderBy(v => v, StringComparer.Ordinal).ToList();
        Assert.True(missing.Count == 0, "CONTRACT.md §5 环境变量清单缺少：" + string.Join(", ", missing));
    }

    [Fact]
    public void Contract_CoversEveryBackendEndpointCalledByCore()
    {
        var root = RepoRoot();
        var contractPaths = ExtractPaths(File.ReadAllText(ContractPath()), @"/(?:agent|token|organization|contracts|cases)/[A-Za-z0-9_/{}\-]+");
        var sourcePaths = new HashSet<string>(StringComparer.Ordinal);
        foreach (var file in Directory.EnumerateFiles(Path.Combine(root, "native", "windows", "Fachuan.Core"), "*.cs"))
        {
            var src = Regex.Replace(File.ReadAllText(file), @"//[^\n]*", "");
            foreach (var path in ExtractPaths(src, @"/?(?:agent|token|organization|contracts|cases)/[A-Za-z0-9_/{}\-]+"))
            {
                sourcePaths.Add(path);
            }
        }
        Assert.NotEmpty(sourcePaths);
        var missing = sourcePaths.Where(p => !contractPaths.Contains(p))
            .OrderBy(p => p, StringComparer.Ordinal).ToList();
        Assert.True(missing.Count == 0, "CONTRACT.md §2 端点表缺少：" + string.Join(", ", missing));
        // The previously missing endpoints must be documented explicitly.
        foreach (var required in new[]
                 {
                     "agent/sessions/{}/regenerate", "agent/sessions/{}/steer", "agent/sessions/{}/compact",
                     "contracts/contracts", "cases/cases",
                 })
        {
            Assert.Contains(required, contractPaths);
        }
    }

    [Fact]
    public void Contract_NoLongerListsImplementedFeaturesAsNotPlanned()
    {
        var contract = File.ReadAllText(ContractPath());
        // Audit R1 §2.5 + Mac parity: attachment UI, model/thinking pickers, draft persistence,
        // regenerate/continue, steer/follow-up, multi-column answers, the skill drawer and a
        // background task center are all implemented now; the remaining unimplemented list only
        // holds macOS-only platform integrations and later-stage items.
        Assert.DoesNotContain("首版不做（与 linux 首版一致）：附件上传 UI", contract);
        Assert.Contains("已实现（原「首版不做」清单中已落地）", contract);
        Assert.DoesNotContain("仍未做：多栏回答、技能抽屉、后台任务中心", contract);
        Assert.Contains("仍未做（macOS 平台专属或后续分期）", contract);
        foreach (var feature in new[]
                 {
                     "附件上传 UI", "模型/思考强度选择器", "草稿持久化", "重生成/续写", "steer/follow-up",
                     "多栏回答", "技能抽屉", "MCP 管理", "全局审批模式", "后台任务中心", "命令面板",
                     "屏幕共享隐身", "锁屏护盾", "WebBridge v2", "fachuan://", "假名化", "轮次大纲",
                 })
        {
            Assert.Contains(feature, contract);
        }
    }

    private static HashSet<string> ExtractPaths(string text, string pattern)
    {
        var set = new HashSet<string>(StringComparer.Ordinal);
        foreach (Match m in Regex.Matches(text, pattern))
        {
            var raw = m.Value.TrimStart('/');
            // Normalize placeholder names ({sessionId} / {id} / {approvalId} …) to {}.
            var normalized = Regex.Replace(raw, @"\{[^}]*\}", "{}").TrimEnd('/');
            set.Add(normalized);
        }
        return set;
    }

    private static string ContractPath() =>
        Path.Combine(RepoRoot(), "native", "windows", "CONTRACT.md");

    private static string RepoRoot()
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
