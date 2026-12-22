namespace Fachuan.Core;

/// <summary>
/// Pure IME composition guard shared by the Shell's text inputs. Tracks whether an IME is composing
/// and keeps an 80ms trailing window after TextCompositionEnded, because some IMEs (e.g. Sogou /
/// QQ / Rime) deliver the confirming Enter/Escape key AFTER compositionend (same model as the web
/// frontend's use-ime-enter-guard). Also remembers a short "interrupted" window when focus left
/// mid-composition (LostFocus followed by clicking Send must not submit half-typed pinyin).
/// </summary>
public sealed class ImeGuard
{
    public const int TrailingMs = 80;
    public const int InterruptedMs = 150;
    public const int VkProcessKey = 229;

    private bool _composing;
    private long _endedAt = -1;
    private long _interruptedAt = -1;

    public bool IsComposing => _composing;

    /// <summary>True while a composition is active or a trailing/interrupted window is still open.</summary>
    public bool IsActive => IsActiveAt(Environment.TickCount64);

    public bool IsActiveAt(long nowMs) =>
        _composing
        || (_endedAt >= 0 && nowMs - _endedAt <= TrailingMs)
        || WasInterruptedRecently(nowMs);

    public bool WasInterruptedRecently(long nowMs) =>
        _interruptedAt >= 0 && nowMs - _interruptedAt <= InterruptedMs;

    public void OnStarted()
    {
        _composing = true;
        _endedAt = -1;
        _interruptedAt = -1;
    }

    public void OnEnded(long nowMs)
    {
        _composing = false;
        _endedAt = nowMs;
    }

    /// <summary>Losing focus mid-composition: Ended may never arrive, so clear the flag and mark a
    /// short interrupted window so an immediate click on Send is rejected.</summary>
    public void OnLostFocus(long nowMs)
    {
        // Focus left the control: a trailing window from a composition that ended just before the
        // blur no longer applies once the user comes back to the input.
        _endedAt = -1;
        if (_composing)
        {
            _composing = false;
            _interruptedAt = nowMs;
        }
        else if (_interruptedAt >= 0 && nowMs - _interruptedAt > InterruptedMs)
        {
            _interruptedAt = -1;
        }
    }

    public void Reset()
    {
        _composing = false;
        _endedAt = -1;
        _interruptedAt = -1;
    }

    /// <summary>True when a key event must be ignored as IME input: VK_PROCESSKEY(229), an active
    /// composition, or an IME-sensitive key within the trailing window after composition ended.</summary>
    public bool ShouldIgnoreKey(long nowMs, int key, int originalKey, bool imeSensitiveKey)
    {
        if (key == VkProcessKey || originalKey == VkProcessKey) return true;
        if (_composing) return true;
        if (_endedAt >= 0)
        {
            if (nowMs - _endedAt > TrailingMs)
            {
                _endedAt = -1;
                return false;
            }
            return imeSensitiveKey;
        }
        return false;
    }
}
