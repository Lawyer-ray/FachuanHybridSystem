using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ToastIdentityTests
{
    [Fact]
    public void Tags_AreShortDeterministicAndDistinctPerId()
    {
        var a = ToastIdentity.ChatTag("sess-1");
        var b = ToastIdentity.ChatTag("sess-2");
        Assert.Equal(a, ToastIdentity.ChatTag("sess-1"));
        Assert.NotEqual(a, b);
        Assert.True(a.Length <= ToastIdentity.MaxTagLength);
        Assert.StartsWith("c-", a);
        var ap = ToastIdentity.ApprovalTag("appr-1");
        Assert.StartsWith("a-", ap);
        Assert.NotEqual(ap, ToastIdentity.ApprovalTag("appr-2"));
        Assert.True(ap.Length <= ToastIdentity.MaxTagLength);
    }

    [Fact]
    public void EmptyIds_UseLegacyFixedTags()
    {
        Assert.Equal("chat-done", ToastIdentity.ChatTag(null));
        Assert.Equal("chat-done", ToastIdentity.ChatTag("   "));
        Assert.Equal("approval", ToastIdentity.ApprovalTag(""));
        Assert.Equal("chat", ToastIdentity.ChatGroup);
        Assert.Equal("approvals", ToastIdentity.ApprovalGroup);
    }
    [Fact]
    public void NotificationCopy_IsFixedGenericText_WithoutMetadataPlaceholders()
    {
        foreach (var text in new[]
                 {
                     ToastCopy.ApprovalTitle, ToastCopy.ApprovalBody, ToastCopy.ChatTitle,
                     ToastCopy.ChatCompletedBody, ToastCopy.ChatFailedBody, ToastCopy.ChatInterruptedBody,
                 })
        {
            Assert.False(string.IsNullOrWhiteSpace(text));
            Assert.DoesNotContain("{", text);
            Assert.DoesNotContain("}", text);
        }
        Assert.Equal("需要你的审批", ToastCopy.ApprovalTitle);
        Assert.Contains("操作", ToastCopy.ApprovalBody);
        Assert.DoesNotContain("工具", ToastCopy.ApprovalBody);

        // Shell source guard (C-24): approval toast must not interpolate the tool name into the body.
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        string? root = null;
        while (dir != null && !File.Exists(Path.Combine(dir.FullName, "native", "windows", "Fachuan.sln")))
        {
            dir = dir.Parent;
        }
        root = dir?.FullName;
        if (root == null) return; // source scan only when repo layout is present (CI/local repo)
        var mainWindow = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "MainWindow.xaml.cs"));
        Assert.Contains("ToastCopy.ApprovalBody", mainWindow);
        Assert.DoesNotContain("first.ToolName", mainWindow);
        Assert.DoesNotContain("$\"工具 {first.ToolName}", mainWindow);
    }

}
