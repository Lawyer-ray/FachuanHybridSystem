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
}
