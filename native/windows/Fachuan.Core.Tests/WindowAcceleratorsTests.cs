using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// R1 F-01 (W-23): while WebView2 holds focus the window's XAML KeyboardAccelerators never fire.
/// The web page posts the recognized gesture over the existing bridge; these tests pin the pure
/// gesture → action mapping, the bridge parser and the document-start script contract so the
/// shell wiring and the JS stay in sync.
/// </summary>
public class WindowAcceleratorsTests
{
    [Theory]
    [InlineData("Ctrl+1", WindowAccelerator.TabBot)]
    [InlineData("Ctrl+2", WindowAccelerator.TabWeb)]
    [InlineData("Ctrl+Tab", WindowAccelerator.NextTab)]
    [InlineData("Ctrl+Shift+Tab", WindowAccelerator.NextTab)]
    [InlineData("Ctrl+,", WindowAccelerator.Settings)]
    [InlineData("Ctrl+Shift+S", WindowAccelerator.Settings)]
    [InlineData("F1", WindowAccelerator.Help)]
    [InlineData("Ctrl+N", WindowAccelerator.NewChat)]
    [InlineData("Ctrl+K", WindowAccelerator.FocusSearch)]
    [InlineData("Ctrl+Shift+F", WindowAccelerator.MessageSearch)]
    [InlineData("Ctrl+F", WindowAccelerator.DismissError)]
    [InlineData("Ctrl+R", WindowAccelerator.Reload)]
    [InlineData("Ctrl+W", WindowAccelerator.CloseWindow)]
    [InlineData("Alt+ArrowLeft", WindowAccelerator.Back)]
    [InlineData("Ctrl+Shift+K", WindowAccelerator.CommandPalette)]
    [InlineData("Ctrl+Shift+T", WindowAccelerator.TaskCenter)]
    [InlineData("Ctrl+Shift+P", WindowAccelerator.TogglePin)]
    public void Map_RecognizesEveryWindowShortcut(string gesture, WindowAccelerator expected)
    {
        Assert.Equal(expected, WindowAccelerators.Map(gesture));
    }

    [Fact]
    public void PaletteTaskCenterAndPinGesturesAreWindowLocalOnly()
    {
        // They live in the XAML accelerator table (and the F1 shortcut catalog) but are never
        // forwarded from the web page: the page keeps those chords for itself.
        foreach (var gesture in new[] { "Ctrl+Shift+K", "Ctrl+Shift+T", "Ctrl+Shift+P" })
        {
            Assert.Contains(gesture, WindowAccelerators.AllGestures);
            Assert.DoesNotContain(gesture, WindowAccelerators.WebForwarded);
            Assert.False(WindowAccelerators.IsForwardedGesture(gesture));
        }
        Assert.Equal(WindowAccelerators.AllGestures.Count, WindowAccelerators.AllGestures.Distinct().Count());
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("Ctrl+3")]
    [InlineData("ctrl+1")]
    [InlineData("Ctrl+1 ")]
    [InlineData("Control+1")]
    [InlineData("Ctrl+Shift+1")]
    [InlineData("Ctrl+F5")]
    public void Map_UnknownOrNonCanonicalGesturesReturnNone(string? gesture)
    {
        Assert.Equal(WindowAccelerator.None, WindowAccelerators.Map(gesture));
        Assert.False(WindowAccelerators.IsForwardedGesture(gesture));
    }

    [Fact]
    public void Forwarded_SetCoversRequiredR1GesturesAndSkipsBrowserOwnedOnes()
    {
        // R1 F-01 explicitly requires Ctrl+1 / Ctrl+2 / Ctrl+Tab / Ctrl+, / F1 to work from Web.
        foreach (var required in new[] { "Ctrl+1", "Ctrl+2", "Ctrl+Tab", "Ctrl+,", "F1" })
        {
            Assert.True(WindowAccelerators.IsForwardedGesture(required), $"{required} must be forwarded from WebView2");
        }
        // Every forwarded gesture must map to a real action.
        foreach (var g in WindowAccelerators.WebForwarded)
        {
            Assert.NotEqual(WindowAccelerator.None, WindowAccelerators.Map(g));
        }
        // Browser/web-owned keys stay with the page: Ctrl+F (find), Ctrl+R (reload), Alt+Left (history).
        Assert.DoesNotContain("Ctrl+F", WindowAccelerators.WebForwarded);
        Assert.DoesNotContain("Ctrl+R", WindowAccelerators.WebForwarded);
        Assert.DoesNotContain("Alt+ArrowLeft", WindowAccelerators.WebForwarded);
        // The full table is a superset of the forwarded subset (no drift).
        foreach (var g in WindowAccelerators.WebForwarded)
        {
            Assert.Contains(g, WindowAccelerators.AllGestures);
        }
    }

    [Fact]
    public void GestureOf_NormalizesModifiersKeyCaseAndRejectsModifierOnlyOrMeta()
    {
        Assert.Equal("Ctrl+1", WindowAccelerators.GestureOf(ctrl: true, alt: false, shift: false, meta: false, "1"));
        Assert.Equal("Ctrl+Tab", WindowAccelerators.GestureOf(true, false, false, false, "Tab"));
        Assert.Equal("Ctrl+Shift+Tab", WindowAccelerators.GestureOf(true, false, true, false, "Tab"));
        Assert.Equal("Ctrl+,", WindowAccelerators.GestureOf(true, false, false, false, ","));
        Assert.Equal("F1", WindowAccelerators.GestureOf(false, false, false, false, "F1"));
        Assert.Equal("Ctrl+K", WindowAccelerators.GestureOf(true, false, false, false, "k"));
        Assert.Equal("Ctrl+Shift+S", WindowAccelerators.GestureOf(true, false, true, false, "S"));
        Assert.Equal("Alt+ArrowLeft", WindowAccelerators.GestureOf(false, true, false, false, "ArrowLeft"));
        Assert.Equal("Ctrl+Space", WindowAccelerators.GestureOf(true, false, false, false, " "));
        // Modifier-only keys, Meta combos and empty/unknown keys never form a gesture.
        Assert.Null(WindowAccelerators.GestureOf(true, false, false, false, "Control"));
        Assert.Null(WindowAccelerators.GestureOf(false, false, true, false, "Shift"));
        Assert.Null(WindowAccelerators.GestureOf(true, false, false, true, "1"));
        Assert.Null(WindowAccelerators.GestureOf(false, false, false, false, "Meta"));
        Assert.Null(WindowAccelerators.GestureOf(true, false, false, false, null));
        Assert.Null(WindowAccelerators.GestureOf(true, false, false, false, ""));
        Assert.Null(WindowAccelerators.GestureOf(false, false, false, false, "Unidentified"));
    }

    [Fact]
    public void GestureOf_ResultFeedsMapForEveryForwardedGesture()
    {
        foreach (var expected in WindowAccelerators.WebForwarded)
        {
            var parts = expected.Split('+');
            var key = parts[^1];
            var ctrl = parts.Contains("Ctrl");
            var alt = parts.Contains("Alt");
            var shift = parts.Contains("Shift");
            var gesture = WindowAccelerators.GestureOf(ctrl, alt, shift, false, key);
            Assert.Equal(expected, gesture);
            Assert.Equal(WindowAccelerators.Map(expected), WindowAccelerators.Map(gesture));
        }
    }

    [Fact]
    public void TryParseBridgeMessage_AcceptsOnlyForwardedAcceleratorMessages()
    {
        Assert.True(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"Ctrl+1\"}", out var g));
        Assert.Equal("Ctrl+1", g);
        foreach (var gesture in WindowAccelerators.WebForwarded)
        {
            Assert.True(WindowAccelerators.TryParseBridgeMessage($"{{\"type\":\"accelerator\",\"gesture\":\"{gesture}\"}}", out var parsed));
            Assert.Equal(gesture, parsed);
        }
        // Unknown / non-forwarded gestures are rejected (the page cannot smuggle other keys).
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"Ctrl+3\"}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"Ctrl+R\"}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"Ctrl+F\"}", out _));
        // Wrong type / shape / malformed / oversized payloads never throw.
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"refresh\",\"id\":1}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\"}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":3}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":null}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("[]", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("not json", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage(null, out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"" + new string('x', 600) + "\"}", out _));
        Assert.False(WindowAccelerators.TryParseBridgeMessage("{\"type\":\"accelerator\",\"gesture\":\"\\ud800\"}", out var rejected));
        Assert.Equal("", rejected); // out param is reset on failure, never stale
    }

    [Fact]
    public void WebAcceleratorBridgeScript_EmbedsForwardedGesturesAndGuards()
    {
        var script = WindowAccelerators.WebAcceleratorBridgeScript();
        Assert.DoesNotContain("__GESTURES__", script);
        foreach (var gesture in WindowAccelerators.WebForwarded)
        {
            Assert.Contains($"\"{gesture}\"", script);
        }
        // Browser-owned keys must not be embedded: the page keeps Ctrl+F / Ctrl+R / Alt+Back.
        Assert.DoesNotContain("\"Ctrl+F\"", script);
        Assert.DoesNotContain("\"Ctrl+R\"", script);
        Assert.DoesNotContain("\"Alt+ArrowLeft\"", script);
        // Wiring contract with WebTabView / WebBridgeProtocol.
        Assert.Contains("window.top !== window", script);
        Assert.Contains("__fachuanAccelBridge", script);
        Assert.Contains("addEventListener('keydown'", script);
        Assert.Contains("preventDefault", script);
        Assert.Contains("stopPropagation", script);
        Assert.Contains("e.isComposing", script);
        Assert.Contains("e.repeat", script);
        Assert.Contains("e.metaKey", script);
        Assert.Contains("window.chrome.webview.postMessage", script);
        Assert.Contains("type: 'accelerator'", script);
        Assert.Contains("gesture: gesture", script);
        Assert.Contains("capture: true", script);
        // Idempotent across calls (document-start script re-registered after API change).
        Assert.Equal(script, WindowAccelerators.WebAcceleratorBridgeScript());
    }

    [Fact]
    public void BridgeMessageType_DoesNotCollideWithAuthBridgeTypes()
    {
        Assert.Equal("accelerator", WindowAccelerators.BridgeMessageType);
        Assert.NotEqual("refresh", WindowAccelerators.BridgeMessageType);
        Assert.NotEqual("tokenUpdate", WindowAccelerators.BridgeMessageType);
        Assert.NotEqual("logout", WindowAccelerators.BridgeMessageType);
        // The auth protocol must keep treating it as invalid, so it can never reach the auth switch.
        Assert.Equal(WebBridgeMessageKind.Invalid,
            WebBridgeProtocol.Parse("{\"type\":\"accelerator\",\"gesture\":\"Ctrl+1\"}").Kind);
    }
}
