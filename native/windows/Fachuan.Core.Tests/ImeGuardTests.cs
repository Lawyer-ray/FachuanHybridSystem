using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ImeGuardTests
{
    [Fact]
    public void ProcessKeyAndComposition_AreIgnored()
    {
        var g = new ImeGuard();
        Assert.True(g.ShouldIgnoreKey(1000, ImeGuard.VkProcessKey, 13, true));
        Assert.True(g.ShouldIgnoreKey(1000, 13, ImeGuard.VkProcessKey, true));
        g.OnStarted();
        Assert.True(g.IsComposing);
        Assert.True(g.ShouldIgnoreKey(1000, 13, 13, true));
        Assert.True(g.ShouldIgnoreKey(1000, 13, 13, false));
    }

    [Fact]
    public void TrailingWindow_IgnoresOnlyImeSensitiveKeysFor80Ms()
    {
        var g = new ImeGuard();
        g.OnStarted();
        g.OnEnded(1000);
        // Keeping the confirming Enter within 80ms is swallowed...
        Assert.True(g.ShouldIgnoreKey(1050, 13, 13, imeSensitiveKey: true));
        // ...but a non-sensitive key (e.g. Ctrl+Enter chord's modifier) is not.
        Assert.False(g.ShouldIgnoreKey(1050, 17, 17, imeSensitiveKey: false));
        // After 80ms the guard lets keys through and clears the trailing state.
        Assert.False(g.ShouldIgnoreKey(1100, 13, 13, imeSensitiveKey: true));
        Assert.False(g.IsActive);
    }

    [Fact]
    public void IsActiveAt_ExpiresTrailingAndInterruptedWindows()
    {
        var g = new ImeGuard();
        Assert.False(g.IsActiveAt(1000));
        g.OnStarted();
        Assert.True(g.IsActiveAt(1000));
        g.OnEnded(1000);
        Assert.True(g.IsActiveAt(1000 + ImeGuard.TrailingMs));
        Assert.False(g.IsActiveAt(1000 + ImeGuard.TrailingMs + 1));
        g.OnStarted();
        g.OnLostFocus(2000);
        Assert.True(g.IsActiveAt(2000 + ImeGuard.InterruptedMs));
        Assert.False(g.IsActiveAt(2000 + ImeGuard.InterruptedMs + 1));
    }

    [Fact]
    public void LostFocus_ClearsTrailingWindowFromCompositionEnd()
    {
        var g = new ImeGuard();
        g.OnStarted();
        g.OnEnded(1000);
        Assert.True(g.ShouldIgnoreKey(1050, 13, 13, imeSensitiveKey: true));
        g.OnLostFocus(1060); // blur clears the trailing window
        Assert.False(g.ShouldIgnoreKey(1061, 13, 13, imeSensitiveKey: true));
    }

    [Fact]
    public void LostFocusMidComposition_MarksInterruptedWindow()
    {
        var g = new ImeGuard();
        g.OnStarted();
        g.OnLostFocus(2000);
        Assert.False(g.IsComposing);
        Assert.True(g.WasInterruptedRecently(2100));
        Assert.False(g.WasInterruptedRecently(2300));
        // Composing again clears the interrupted marker.
        g.OnStarted();
        Assert.False(g.WasInterruptedRecently(2100));
        g.Reset();
        Assert.False(g.IsActive);
    }
}
