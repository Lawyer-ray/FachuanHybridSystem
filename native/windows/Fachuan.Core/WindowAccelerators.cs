using System.Text.Json;

namespace Fachuan.Core;

/// <summary>Window-level shortcut actions that must keep working while the WebView2 has focus (F-01).</summary>
public enum WindowAccelerator
{
    None,
    NewChat,
    FocusSearch,
    DismissError,
    MessageSearch,
    Reload,
    TabBot,
    TabWeb,
    Settings,
    Back,
    NextTab,
    Help,
    CloseWindow,
    CommandPalette,
    TaskCenter,
    TogglePin,
}

/// <summary>
/// Pure mapping between a normalized shortcut gesture (e.g. "Ctrl+1", "Ctrl+Tab", "F1") and the
/// window action MainWindow performs. WinUI 3 hosts WebView2 via a composition controller and does
/// not expose <c>CoreWebView2Controller.AcceleratorKeyPressed</c>, so while web content has focus
/// the window's XAML KeyboardAccelerators never fire (R1 F-01). A document-start script in
/// <see cref="WebAcceleratorBridgeScript"/> posts recognized gestures through the existing
/// WebView2 message bridge; the host maps the gesture here and runs the same handler as the XAML
/// accelerator.
///
/// Gestures that belong to the browser / web page (Ctrl+F find-in-page, Ctrl+R / F5 reload,
/// Alt+Left history back) are deliberately NOT forwarded: WebView2 handles them natively and the
/// shell's own Web-tab behavior (reload / GoBack) is identical, so forwarding would only add a
/// duplicate trigger.
/// </summary>
public static class WindowAccelerators
{
    /// <summary>Bridge message type posted by <see cref="WebAcceleratorBridgeScript"/>.</summary>
    public const string BridgeMessageType = "accelerator";

    private static readonly (string Gesture, WindowAccelerator Action)[] Table =
    {
        ("Ctrl+N", WindowAccelerator.NewChat),
        ("Ctrl+K", WindowAccelerator.FocusSearch),
        ("Ctrl+F", WindowAccelerator.DismissError),
        ("Ctrl+Shift+F", WindowAccelerator.MessageSearch),
        ("Ctrl+R", WindowAccelerator.Reload),
        ("Ctrl+1", WindowAccelerator.TabBot),
        ("Ctrl+2", WindowAccelerator.TabWeb),
        ("Ctrl+Shift+S", WindowAccelerator.Settings),
        ("Ctrl+,", WindowAccelerator.Settings),
        ("Alt+ArrowLeft", WindowAccelerator.Back),
        ("Ctrl+Tab", WindowAccelerator.NextTab),
        ("Ctrl+Shift+Tab", WindowAccelerator.NextTab),
        ("F1", WindowAccelerator.Help),
        ("Ctrl+W", WindowAccelerator.CloseWindow),
        ("Ctrl+Shift+K", WindowAccelerator.CommandPalette),
        ("Ctrl+Shift+T", WindowAccelerator.TaskCenter),
        ("Ctrl+Shift+P", WindowAccelerator.TogglePin),
    };

    /// <summary>
    /// Gestures the WebView2 bridge forwards to the host (subset of <see cref="Table"/>). The
    /// palette/task-center/pin chords stay local to the native window: the web page keeps
    /// Ctrl+Shift+K / Ctrl+Shift+T / Ctrl+Shift+P for itself, so they are in the table but not here.
    /// </summary>
    private static readonly string[] ForwardedGestures =
    {
        "Ctrl+N",
        "Ctrl+K",
        "Ctrl+Shift+F",
        "Ctrl+1",
        "Ctrl+2",
        "Ctrl+Shift+S",
        "Ctrl+,",
        "Ctrl+Tab",
        "Ctrl+Shift+Tab",
        "F1",
        "Ctrl+W",
    };

    /// <summary>All window shortcut gestures (XAML accelerators + code-registered Ctrl+,).</summary>
    public static IReadOnlyList<string> AllGestures { get; } = Table.Select(e => e.Gesture).ToArray();

    /// <summary>Gestures forwarded from the WebView2 to the host while web content has focus.</summary>
    public static IReadOnlyList<string> WebForwarded { get; } = ForwardedGestures;

    /// <summary>Maps a normalized gesture to the window action; unknown gestures return None.</summary>
    public static WindowAccelerator Map(string? gesture)
    {
        if (string.IsNullOrEmpty(gesture)) return WindowAccelerator.None;
        foreach (var (g, action) in Table)
        {
            if (string.Equals(g, gesture, StringComparison.Ordinal)) return action;
        }
        return WindowAccelerator.None;
    }

    /// <summary>True when the gesture is forwarded from the WebView2 bridge (and mapped).</summary>
    public static bool IsForwardedGesture(string? gesture) =>
        !string.IsNullOrEmpty(gesture)
        && Array.IndexOf(ForwardedGestures, gesture) >= 0
        && Map(gesture) != WindowAccelerator.None;

    /// <summary>
    /// Normalizes a key event to the canonical gesture spelling used by <see cref="Map"/>
    /// (modifier order Ctrl, Alt, Shift, then key; single characters upper-cased). Returns null
    /// for modifier-only keys, Meta (Win) combinations and composing input.
    /// </summary>
    public static string? GestureOf(bool ctrl, bool alt, bool shift, bool meta, string? key)
    {
        if (meta || string.IsNullOrEmpty(key)) return null;
        if (key is "Control" or "Alt" or "Shift" or "Meta" or "OS" or "AltGraph" or "Dead" or "Unidentified") return null;
        var k = key;
        if (k == " ") k = "Space";
        else if (k.Length == 1) k = k.ToUpperInvariant();
        var parts = new List<string>(4);
        if (ctrl) parts.Add("Ctrl");
        if (alt) parts.Add("Alt");
        if (shift) parts.Add("Shift");
        parts.Add(k);
        return string.Join("+", parts);
    }

    /// <summary>
    /// Parses a WebView2 bridge message posted by <see cref="WebAcceleratorBridgeScript"/>:
    /// <c>{"type":"accelerator","gesture":"Ctrl+1"}</c>. Any other shape, unknown type or a
    /// gesture that is not forwarded returns false (the caller keeps its existing auth-bridge
    /// parsing for everything else). Never throws on malformed input.
    /// </summary>
    public static bool TryParseBridgeMessage(string? rawJson, out string gesture)
    {
        gesture = "";
        if (string.IsNullOrEmpty(rawJson) || rawJson.Length > 512) return false;
        try
        {
            using var doc = JsonDocument.Parse(rawJson);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return false;
            if (!root.TryGetProperty("type", out var type) || type.ValueKind != JsonValueKind.String
                || !string.Equals(type.GetString(), BridgeMessageType, StringComparison.Ordinal)) return false;
            if (!root.TryGetProperty("gesture", out var g) || g.ValueKind != JsonValueKind.String) return false;
            var value = g.GetString();
            if (value == null || !IsForwardedGesture(value)) return false;
            gesture = value;
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
        catch (ArgumentException)
        {
            return false;
        }
        catch (InvalidOperationException)
        {
            // Lone surrogate in the payload: JsonDocument parses but GetString throws.
            return false;
        }
    }

    /// <summary>
    /// Document-start script that listens for keydown in the web page and posts recognized
    /// window shortcuts to the host over the existing WebView2 message bridge. Uses capture phase,
    /// ignores IME composition and key auto-repeat, and stops the browser from also acting on the
    /// gesture (preventDefault + stopPropagation). Only the top-level document installs it.
    /// </summary>
    public static string WebAcceleratorBridgeScript() => Template.Replace("__GESTURES__", GesturesLiteral());

    // UnsafeRelaxedJsonEscaping keeps "Ctrl+1" readable in the emitted script (the default
    // encoder escapes '+' as \u002B). The list is a compile-time constant of ASCII gesture names.
    private static string GesturesLiteral() =>
        JsonSerializer.Serialize(ForwardedGestures,
            new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping });

    private const string Template = """
    (function () {
      // Only the top-level document installs the shortcut bridge (never inside iframes).
      try { if (window.top !== window) { return; } } catch (e) { return; }
      if (window.__fachuanAccelBridge) return;
      window.__fachuanAccelBridge = true;
      var GESTURES = __GESTURES__;
      var ALLOWED = {};
      for (var i = 0; i < GESTURES.length; i++) ALLOWED[GESTURES[i]] = true;
      function gestureOf(e) {
        if (e.metaKey || e.isComposing) return null;
        var key = e.key;
        if (!key) return null;
        if (key === ' ' || key === 'Spacebar') key = 'Space';
        else if (key.length === 1) key = key.toUpperCase();
        else if (key === 'Control' || key === 'Alt' || key === 'Shift' || key === 'Meta' || key === 'OS' || key === 'AltGraph' || key === 'Dead' || key === 'Unidentified') return null;
        var parts = [];
        if (e.ctrlKey) parts.push('Ctrl');
        if (e.altKey) parts.push('Alt');
        if (e.shiftKey) parts.push('Shift');
        parts.push(key);
        return parts.join('+');
      }
      window.addEventListener('keydown', function (e) {
        var gesture = gestureOf(e);
        if (!gesture || !Object.prototype.hasOwnProperty.call(ALLOWED, gesture)) return;
        // Always keep the browser/web page from also acting on a forwarded window shortcut.
        e.preventDefault();
        e.stopPropagation();
        if (e.repeat) return;
        try { window.chrome.webview.postMessage({ type: 'accelerator', gesture: gesture }); } catch (err) {}
      }, { capture: true });
    })();
    """;
}
