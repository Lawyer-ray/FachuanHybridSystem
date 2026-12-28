using System.Diagnostics;
using System.Runtime.InteropServices.WindowsRuntime;
using Fachuan.Core;
using Fachuan.Shell.Rendering;
using Fachuan.Shell.Services;
using Microsoft.UI;
using Microsoft.UI.Input;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Hosting;
using Microsoft.UI.Xaml.Media;
using Windows.ApplicationModel.DataTransfer;
using Windows.Graphics.Imaging;
using Windows.Storage;
using Windows.Storage.Pickers;
using Windows.Storage.Streams;
using Windows.System;
using Windows.UI.Core;

namespace Fachuan.Shell.Views;

public sealed partial class BotChatView : UserControl
{
    // Matches the backend attachment limit (20 MiB) so oversized files fail fast locally.
    private const long MaxUploadBytes = UploadLimits.MaxAttachmentBytes;

    private CopilotStore? _store;
    private Window? _hostWindow;
    private ThemeService? _theme;
    private DialogService? _dialogs;
    private MarkdownRenderer? _markdown;
    private MessageRowFactory? _rows;
    private Func<string>? _getUserInitial;

    private readonly Dictionary<string, StreamingBubbleHandles> _streamingHandles = new();
    private readonly List<RowEntry> _rowEntries = new();
    private string? _lastStreamingId;
    private StreamingBubbleHandles? _lastStreamingHandles;
    private string? _renderedSessionId;
    private int _rowsBuilt;
    private bool _forceFullRender = true;
    private string? _lastSyncedSessionId;
    private const double FollowThreshold = 8;
    private const double TopLoadThreshold = 8;
    private bool _suppressDraftSync;
    private bool _hiddenForTray;
    private readonly ImeGuard _composerIme = new();
    private readonly ImeGuard _messageSearchIme = new();
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _messageSearchDebounce;
    private MessageSearchResult _messageSearchResult = MessageSearchResult.Empty;
    // Per-message normalized search text; entries self-invalidate when Content's reference or
    // Role changes, and are dropped on session switch/close/store switch.
    private readonly Dictionary<string, MessageSearchTextCacheEntry> _messageSearchTextCache = new(StringComparer.Ordinal);
    private int _messageSearchIndex = -1;
    private bool _messageSearchActive;
    private int _anchorRestoreCount;
    private bool _messageSearchDirty;
    private bool _messageSearchStickBefore = true;
    private bool _messageSearchUserScrolled;
    private RowEntry? _highlightedSearchEntry;
    private bool _stickToBottom = true;
    private bool _isProgrammaticScroll;
    private bool _userScrollInFlight;
    private double _lastSettledOffset;
    private int _programmaticScrollGeneration;
    private bool _suppressTopLoad;
    private bool _loadingOlder;
    private bool _approvalDialogOpen;
    private bool _questionDialogOpen;
    // Deferred ("稍后处理") dialog ids: a single id made two pending items reopen each other in a
    // loop; a set lets the user defer any number independently.
    private readonly HashSet<string> _approvalDismissed = new(StringComparer.Ordinal);
    private readonly HashSet<string> _questionDismissed = new(StringComparer.Ordinal);
    private string _transientStatus = "";
    private string _lastAnnouncedError = "";
    private int _lastScrolledLength = -1;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _smoothTimer;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _draftTimer;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _transientTimer;
    private string _transientTimerMessage = "";
    // Turn count of the rendered transcript, drives the outline overlay visibility (Core predicate).
    private int _turnCount;
    // Device tool call currently shown in the confirmation bar (null = bar closed).
    private string? _pendingDeviceToolCallId;

    public event Action<string>? SessionTitleChanged;
    public event Action? SettingsRequested;

    /// <summary>
    /// Clipboard sink the host injects (<c>ClipboardGuard.CopyText</c>): text + sensitivity →
    /// success. Unset falls back to the plain Windows clipboard, so a view without a host keeps
    /// working; leaving it null also means no clipboard protection (capture-shield stays off).
    /// </summary>
    public Func<string, bool, bool>? CopyTextProvider { get; set; }

    public BotChatView()
    {
        InitializeComponent();
        // In-conversation search is pure in-memory over the loaded window; debounce keystrokes so
        // long legal transcripts do not rescan on every IME/TextChanged tick.
        _messageSearchDebounce = DispatcherQueue.CreateTimer();
        _messageSearchDebounce.Interval = TimeSpan.FromMilliseconds(120);
        _messageSearchDebounce.IsRepeating = false;
        _messageSearchDebounce.OnTick(_ =>
        {
            if (_messageSearchActive) FlushMessageSearchPending();
        });
        ComposerActionsGrid.SizeChanged += (_, _) => UpdateComposerDensity();
        AttachFadeIn(ScrollToBottomButton);
        AttachFadeIn(DropOverlay);
        // Track user scrolling so only real user intent may clear _stickToBottom or trigger history loading.
        MessageScroller.AddHandler(UIElement.PointerWheelChangedEvent,
            new PointerEventHandler((_, e) =>
            {
                // Only count wheel input that can actually move the viewport; a no-op wheel at an
                // end must not leave a stale user-intent flag for the next programmatic scroll.
                var delta = e.GetCurrentPoint(MessageScroller).Properties.MouseWheelDelta;
                if (delta > 0 && MessageScroller.VerticalOffset > TopLoadThreshold) _userScrollInFlight = true;
                else if (delta < 0 && MessageScroller.ScrollableHeight - MessageScroller.VerticalOffset > FollowThreshold) _userScrollInFlight = true;
            }), handledEventsToo: true);
        MessageScroller.DirectManipulationStarted += (_, _) => _userScrollInFlight = true;
        MessageScroller.KeyDown += (_, e) =>
        {
            if (e.Key is VirtualKey.Up or VirtualKey.PageUp or VirtualKey.Home) _userScrollInFlight = true;
        };
    }

    /// <summary>
    /// Adds a short implicit show animation (opacity + 4px rise) to transient overlays. Static
    /// Opacity/Translation stay 1/0; WinUI skips it when system animations are disabled.
    /// </summary>
    private static void AttachFadeIn(UIElement element, double ms = 120, float offsetY = 4)
    {
        try
        {
            // Composition implicit animations are not gated by the framework's reduced-motion
            // handling (unlike OpacityTransition); respect Settings > Accessibility > Animations.
            try
            {
                if (!Services.SystemUi.UiSettings.AnimationsEnabled) return;
            }
            catch (Exception)
            {
                // Assume animations enabled when UISettings is unavailable.
            }
            var compositor = CompositionTarget.GetCompositorForCurrentThread();
            var opacity = compositor.CreateScalarKeyFrameAnimation();
            opacity.InsertKeyFrame(0f, 0f);
            opacity.InsertKeyFrame(1f, 1f);
            opacity.Duration = TimeSpan.FromMilliseconds(ms);

            var slide = compositor.CreateVector3KeyFrameAnimation();
            slide.InsertKeyFrame(0f, new System.Numerics.Vector3(0, offsetY, 0));
            slide.InsertKeyFrame(1f, System.Numerics.Vector3.Zero);
            slide.Duration = TimeSpan.FromMilliseconds(ms);

            // CompositionAnimationGroup children must set Target before being added to the group;
            // the Translation property also needs to be enabled on the element for the 4px rise.
            opacity.Target = "Opacity";
            slide.Target = "Translation";
            ElementCompositionPreview.SetIsTranslationEnabled(element, true);
            var group = compositor.CreateAnimationGroup();
            group.Add(opacity);
            group.Add(slide);
            ElementCompositionPreview.SetImplicitShowAnimation(element, group);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("ui", $"Implicit show animation skipped: {ex.GetType().Name}");
        }
    }

    public void Initialize(
        Window hostWindow,
        ThemeService theme,
        DialogService dialogs,
        Func<string> getUserInitial)
    {
        _hostWindow = hostWindow;
        _theme = theme;
        _dialogs = dialogs;
        _getUserInitial = getUserInitial;
        _markdown = new MarkdownRenderer(theme);
        _rows = new MessageRowFactory(theme, _markdown, new MessageRowCallbacks
        {
            GetUserInitial = getUserInitial,
            OnQuickPrompt = prompt =>
            {
                _composerIme.Reset();
                ComposerBox.Text = prompt;
                ComposerBox.Focus(FocusState.Programmatic);
            },
            OnNewChat = () =>
            {
                if (_store != null) AppLogger.RunSafe(() => _store.CreateSessionAsync("", null, SessionScope.Chat()), "bot");
            },
            OnOpenCitation = citation => AppLogger.RunSafe(() => ShowCitationDialogAsync(citation), "bot"),
            OnRegenerate = (sid, mode) =>
            {
                if (_store != null) AppLogger.RunSafe(() => _store.RegenerateAsync(sid, mode), "bot");
            },
            OnRate = (sid, rating) =>
            {
                if (_store != null) AppLogger.RunSafe(() => _store.RateAsync(sid, rating), "bot");
            },
            OnRetry = id =>
            {
                if (_store != null) AppLogger.RunSafe(() => _store.RetryFailedAsync(id), "bot");
            },
            // Read at menu-open time so the planner sees the live streaming state.
            ContextCapabilities = () => new ContextMenuCapabilities
            {
                IsLoggedIn = _store != null,
                IsStreaming = _store?.IsStreaming == true,
                IsPrivacyShielded = false,
            },
            OnCopyText = CopyTextToClipboard,
            OnRetrieveDraft = RetrieveDraftIntoComposer,
        });
    }

    public void BindStore(CopilotStore store)
    {
        _store = store;
        _lastSyncedSessionId = null;
        _renderedSessionId = null;
        _rowEntries.Clear();
        _forceFullRender = true;
        // New store = new login/server: don't let a previous account's deferred-dialog id suppress
        // its approvals, and don't let the dedup of the last error message hide a new identical error.
        _approvalDismissed.Clear();
        _questionDismissed.Clear();
        _lastAnnouncedError = "";
        // A new store is a new login/account: never leave the previous account's search query
        // (may contain a client name) visible in the in-chat search bar, nor its hits cached.
        _messageSearchDebounce?.Stop();
        _messageSearchDirty = false;
        _messageSearchActive = false;
        _messageSearchIndex = -1;
        _messageSearchUserScrolled = false;
        _messageSearchStickBefore = true;
        _messageSearchResult = MessageSearchResult.Empty;
        _messageSearchTextCache.Clear();
        ApplyMessageSearchHighlight(null);
        if (MessageSearchBar.Visibility == Visibility.Visible) MessageSearchBar.Visibility = Visibility.Collapsed;
        if (MessageSearchBox.Text.Length > 0) MessageSearchBox.Text = "";
        // New store = new login/account: never leave the previous account's composer text on
        // screen when the new store starts with no active session (SyncSessionTitleAndDraft skips
        // its draft sync while activeId is null).
        _suppressDraftSync = true;
        try { ComposerBox.Text = store.DraftText; }
        finally { _suppressDraftSync = false; }
        RefreshAll();
    }

    public void StopTimers()
    {
        _smoothTimer?.Stop();
        _draftTimer?.Stop();
        _transientTimer?.Stop();
        FlushDraft();
    }

    /// <summary>
    /// Stops per-frame streaming rendering while the window is hidden in the tray. The store keeps
    /// receiving frames and tokens; Resuming rebuilds the visible rows from the store snapshot.
    /// </summary>
    public void SuspendForTray()
    {
        _hiddenForTray = true;
        _transientStatus = "";
        _smoothTimer?.Stop();
        _transientTimer?.Stop();
        FlushDraft();
    }

    /// <summary>Resumes rendering after the window is shown again (reconciles rows from the store).</summary>
    public void ResumeFromTray()
    {
        if (!_hiddenForTray) return;
        _hiddenForTray = false;
        RefreshAll();
        EnsureTailVisible();
        // Approvals/Questions events raised while hidden were skipped: reconcile them now so a
        // pending approval dialog still opens when the window comes back from the tray.
        RenderApprovals();
        RenderQuestions();
        RenderDeviceTools();
    }

    /// <summary>
    /// Re-applies the pinned-to-bottom scroll after the panel becomes visible again (a Collapsed
    /// ScrollViewer has ScrollableHeight 0, so a previous ProgrammaticScrollTo was a no-op).
    /// </summary>
    public void EnsureTailVisible()
    {
        if (!IsLoaded || !IsEffectivelyVisible()) return;
        MessageScroller.UpdateLayout();
        // RenderMessages skips the search recompute while the panel is collapsed (Web tab), so
        // refresh the hits once the panel is back on screen. A pending debounce would otherwise
        // fire later with resetIndex:true and jump back to the first hit, so consume it here.
        if (_messageSearchActive)
        {
            _messageSearchDebounce?.Stop();
            _messageSearchDirty = false;
            RunMessageSearch(resetIndex: false, navigate: false);
        }
        if (!_stickToBottom)
        {
            UpdateScrollChrome();
            return;
        }
        ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
    }

    /// <summary>Persists the pending composer draft (debounced typing, window deactivate/close).</summary>
    public void FlushDraft()
    {
        _draftTimer?.Stop();
        _store?.FlushDraft();
    }

    public void RefreshAll()
    {
        if (_store == null) return;
        SyncSessionTitleAndDraft();
        // Theme/high-contrast/text-scale refreshes rebuild every row so code-built brushes re-resolve.
        _forceFullRender = true;
        RenderMessages();
        RenderBackends();
        RenderAttachments();
        RenderDeviceTools();
        RenderStatus();
    }

    public void OnStoreEvent(StoreEvent evt)
    {
        if (_store == null) return;
        if (_hiddenForTray)
        {
            // Hidden in tray: skip all per-frame rendering work; ResumeFromTray reconciles rows
            // from the store snapshot when the window is shown again.
            return;
        }
        switch (evt)
        {
            case StoreEvent.Sessions:
                SyncSessionTitleAndDraft();
                break;
            case StoreEvent.Backends:
                RenderBackends();
                break;
            case StoreEvent.Attachments:
                RenderAttachments();
                break;
            case StoreEvent.StreamFinished:
                _smoothTimer?.Stop();
                // done already rebuilt the row via Messages and cleared _streamingHandles;
                // only cancel/error paths (no done frame) still need a fallback rebuild.
                if (_streamingHandles.Count > 0) RenderMessages();
                break;
            case StoreEvent.Messages:
                SyncSessionTitleAndDraft();
                RenderMessages();
                break;
            case StoreEvent.StreamStarted:
                // SendAsync/Regenerate raise Messages before StreamStarted (FIFO); only fill in
                // the title here, and rebuild only when no streaming row was registered.
                SyncSessionTitleAndDraft();
                if (_lastStreamingId == null) RenderMessages();
                break;
            case StoreEvent.StreamTick:
                // Single 33ms driver: while the smooth timer runs it advances pacing itself;
                // otherwise wake it from this store tick.
                if (_smoothTimer is not { IsRunning: true }) PatchStreamingBubble();
                break;
            case StoreEvent.Approvals:
                RenderApprovals();
                break;
            case StoreEvent.Questions:
                RenderQuestions();
                break;
            case StoreEvent.DeviceTools:
                RenderDeviceTools();
                break;
            case StoreEvent.Status:
            case StoreEvent.Error:
                break;
        }
        // StreamTick fires ~30x/s; skip the status/button refresh for those ticks.
        if (evt is not StoreEvent.StreamTick) RenderStatus();
    }

    public void DismissError()
    {
        _store?.DismissError();
        RenderStatus();
    }

    public void FocusComposer() => ComposerBox.Focus(FocusState.Programmatic);

    /// <summary>
    /// Prefills the composer from outside the view (<c>new-chat?q=</c> deep links, command palette
    /// prompts). Writes through to the store draft as well so the text survives a session switch,
    /// and leaves the caret at the end so the user can keep typing.
    /// </summary>
    public void SetComposerText(string text)
    {
        var value = text ?? "";
        _suppressDraftSync = true;
        try
        {
            ComposerBox.Text = value;
            ComposerBox.SelectionStart = value.Length;
        }
        finally
        {
            _suppressDraftSync = false;
        }
        _store?.SetDraftText(value);
        if (IsLoaded && IsEffectivelyVisible()) ComposerBox.Focus(FocusState.Programmatic);
    }

    private void SyncSessionTitleAndDraft()
    {
        if (_store == null) return;
        var sessions = _store.GetSessionsSnapshot();
        var activeId = _store.ActiveSessionId;
        var current = sessions.FirstOrDefault(s => s.SessionId == activeId);
        var title = current == null
            ? "新会话"
            : (string.IsNullOrEmpty(current.Title) ? "新会话" : current.Title);
        SessionTitle.Text = title;
        SessionTitleChanged?.Invoke(title);

        if (_lastSyncedSessionId != activeId)
        {
            _lastSyncedSessionId = activeId;
            // A different session always opens at its tail, regardless of where the previous one was.
            _stickToBottom = true;
            _lastScrolledLength = -1;
            _userScrollInFlight = false;
            _lastSettledOffset = 0;
            _suppressTopLoad = false;
            // Switching sessions re-arms deferred approvals/questions for the new session.
            _approvalDismissed.Clear();
            _questionDismissed.Clear();
            if (_messageSearchActive)
            {
                // The search bar searches the loaded window: a new session's hits are unrelated, so
                // reset the index and forget the old session's follow-tail intent.
                _messageSearchIndex = -1;
                _messageSearchUserScrolled = false;
                _messageSearchStickBefore = true;
                _messageSearchTextCache.Clear();
            }
            UpdateScrollChrome();
            _suppressDraftSync = true;
            try
            {
                var draft = _store.DraftText;
                if (ComposerBox.Text != draft && !_composerIme.IsComposing) ComposerBox.Text = draft;
            }
            finally
            {
                _suppressDraftSync = false;
            }
        }
        else if (ComposerBox.Text.Length == 0)
        {
            // The store can gain a draft without a session switch (deep-link prefill written by
            // the host): show it, but only into an empty composer so live typing is never replaced.
            var draft = _store.DraftText;
            if (draft.Length > 0 && !_composerIme.IsComposing)
            {
                _suppressDraftSync = true;
                try { ComposerBox.Text = draft; }
                finally { _suppressDraftSync = false; }
            }
        }
    }

    // MARK: - Messages & Incremental Streaming

    public void RenderMessages()
    {
        if (_store == null || _rows == null) return;
        var renderStart = AppDiagnostics.Enabled ? Stopwatch.GetTimestamp() : 0;
        _rowsBuilt = 0;
        var messages = _store.GetMessagesSnapshot();
        // Turn count drives the outline overlay's visibility (TurnOutlineVisibility.ShouldShow):
        // computed once per render (Messages events), never on the 30Hz streaming tick.
        _turnCount = messages.Count == 0 ? 0 : TurnOutline.Build(messages).Count;
        // Lane headers only make sense for a live multi-lane turn: ActiveLaneAgents holds this
        // turn's backend kinds (retained after the lanes settle, cleared on session switch).
        var multiLaneTurn = _store.ActiveLaneAgents.Count >= MultiLaneSelection.ExplicitMultiMinLanes;
        // Same-session reload (Ctrl+R / sidebar re-click / error-bar reload): Messages briefly go
        // non-empty -> empty; treat it like an explicit reload so we land back at the tail.
        if (_renderedSessionId == _store.ActiveSessionId && _rowEntries.Count > 0 && messages.Count == 0)
        {
            _stickToBottom = true;
            _lastScrolledLength = -1;
            _lastSettledOffset = 0;
            _userScrollInFlight = false;
            _suppressTopLoad = false;
        }
        // Reading anchor: only when the user is not following the tail. Capture before either
        // FullRebuild or TryReconcile mutates rows, measure after a synchronous layout so
        // TransformToVisual sees current geometry, and restore by row key after the post-rebuild
        // layout. The streaming tick path (PatchStreamingBubble) never rebuilds and is untouched.
        var oldOffset = MessageScroller.VerticalOffset;
        ScrollAnchor? anchor = null;
        if (ShouldPreserveReadingAnchor())
        {
            MessageScroller.UpdateLayout();
            anchor = ScrollAnchorMath.Capture(MeasureRows(), oldOffset);
        }
        var specs = BuildRowSpecs(messages, multiLaneTurn);
        var full = _forceFullRender
            || _renderedSessionId != _store.ActiveSessionId
            || _rowEntries.Count == 0
            || !TryReconcile(specs);
        if (full)
        {
            FullRebuild(specs);
        }
        _renderedSessionId = _store.ActiveSessionId;
        _forceFullRender = false;

        var layoutStart = AppDiagnostics.Enabled ? Stopwatch.GetTimestamp() : 0;
        MessageScroller.UpdateLayout();
        // Search results are derived from the loaded window: recompute after any row rebuild/trim
        // and re-apply the frame highlight without touching rows or scroll intent.
        if (_messageSearchActive && IsEffectivelyVisible()) RunMessageSearch(resetIndex: false, navigate: false, messages);
        var layoutMs = AppDiagnostics.Enabled ? Stopwatch.GetElapsedTime(layoutStart).TotalMilliseconds : 0;
        if (messages.Count == 0)
        {
            UpdateScrollChrome();
            if (AppDiagnostics.Enabled)
            {
                AppDiagnostics.Perf("chat.render", renderStart, 16,
                    $"mode={(full ? "full" : "inplace")} messages=0 rows_built=0 rows_total=0 layout_ms={layoutMs:0.0}");
            }
            return;
        }
        if (_stickToBottom)
        {
            ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
        }
        else
        {
            RestoreReadingAnchor(anchor, oldOffset);
            UpdateScrollChrome();
        }
        if (AppDiagnostics.Enabled)
        {
            AppDiagnostics.Perf("chat.render", renderStart, full ? 50 : 16,
                $"mode={(full ? "full" : "inplace")} messages={messages.Count} rows_built={_rowsBuilt} rows_total={_rowEntries.Count} layout_ms={layoutMs:0.0}");
        }
    }

    private bool ShouldPreserveReadingAnchor()
    {
        if (_stickToBottom || _hiddenForTray || _store == null) return false;
        if (_renderedSessionId != _store.ActiveSessionId || _rowEntries.Count == 0) return false;
        if (!MessageScroller.IsLoaded || MessageScroller.ActualHeight <= 0) return false;
        return IsEffectivelyVisible();
    }

    // Visibility is a local property in WinUI, so BotChatView.Visibility stays Visible even when
    // the ancestor BotPanel is Collapsed (Web tab active): walk the visual tree to the root.
    private bool IsEffectivelyVisible()
    {
        for (DependencyObject? cur = this; cur != null; cur = VisualTreeHelper.GetParent(cur))
        {
            if (cur is UIElement { Visibility: not Visibility.Visible }) return false;
        }
        return true;
    }

    // Measure rows relative to MessagePanel (content coordinates) and delegate the pure geometry
    // (capture first visible row + delta, resolve after rebuild) to Core. The iterator stops as
    // soon as Capture finds the first visible row, so long sessions do not measure every row.
    private IEnumerable<AnchorRow> MeasureRows()
    {
        foreach (var entry in _rowEntries)
        {
            if (!TryGetRowTop(entry.Frame, out var top)) yield break;
            yield return new AnchorRow(entry.Key, top, entry.Frame.ActualHeight);
        }
    }

    private bool TryGetRowTop(FrameworkElement frame, out double top)
    {
        try
        {
            top = frame.TransformToVisual(MessagePanel).TransformPoint(default).Y;
            return true;
        }
        catch (Exception)
        {
            top = 0;
            return false;
        }
    }

    private void RestoreReadingAnchor(ScrollAnchor? anchor, double oldOffset)
    {
        if (anchor is not { } a) return;
        var target = ScrollAnchorMath.Resolve(a, MeasureRows(), MessageScroller.ScrollableHeight)
            ?? Math.Min(oldOffset, MessageScroller.ScrollableHeight);
        // No-op guards (tool-event appends below the viewport resolve to the same offset): avoid
        // churning ChangeView / _isProgrammaticScroll and clearing a just-arrived user scroll.
        if (Math.Abs(target - MessageScroller.VerticalOffset) > 0.5)
        {
            ProgrammaticScrollTo(target);
            _anchorRestoreCount++;
        }
    }

    /// <summary>One row of the message panel: empty state, a single message, or a consecutive tool run.</summary>
    private sealed class RowSpec
    {
        public required string Key;
        public bool IsEmpty;
        public CopilotMessage? Message;
        public List<CopilotMessage>? Run;
        public bool CanRegenerate;
        public bool CanContinue;
        public bool CanRetry;
        public bool ShowLaneHeader;
    }

    private sealed class ToolSnap
    {
        public string Id = "";
        public ToolState State;
        public string? ToolName;
        public string ArgsRaw = "";
        public object? ContentRef;
        public DateTime? StartedAt;
        public DateTime? EndedAt;

        public static ToolSnap From(CopilotMessage m) => new()
        {
            Id = m.Id,
            State = ToolView.StateOf(m),
            ToolName = m.ToolName,
            ArgsRaw = ToolArgsRaw(m),
            ContentRef = m.Content,
            StartedAt = m.ToolStartedAt,
            EndedAt = m.ToolEndedAt,
        };

        public bool Matches(CopilotMessage m) =>
            Id == m.Id
            && State == ToolView.StateOf(m)
            && ToolName == m.ToolName
            && ArgsRaw == ToolArgsRaw(m)
            && ReferenceEquals(ContentRef, m.Content)
            && StartedAt == m.ToolStartedAt
            && EndedAt == m.ToolEndedAt;
    }

    private sealed class RowEntry
    {
        public required string Key;
        public required FrameworkElement Row;
        /// <summary>Constant 2px wrapper in MessagePanel: highlighting only swaps its BorderBrush.</summary>
        public Border Frame = null!;
        public StreamingBubbleHandles? Handles;
        public string? StreamingId;
        public bool IsEmpty;
        public bool IsGroup;
        public CopilotMessage? Message;
        public bool Streaming, Failed, Truncated, ThinkingDone;
        public string? FinishReason, Rating, Model, AgentKind;
        public long? ServerId;
        public DateTime? CreatedAt;
        public object? ContentRef, ThinkingRef, CitationsRef;
        public int CitationCount;
        public bool CanRegenerate, CanContinue, CanRetry, ShowLaneHeader;
        public List<ToolSnap>? RunSnaps;

        public bool Matches(RowSpec spec)
        {
            if (spec.IsEmpty) return IsEmpty;
            if (IsEmpty) return false;
            if (spec.Run != null)
            {
                if (RunSnaps == null || RunSnaps.Count != spec.Run.Count) return false;
                if (IsGroup != (spec.Run.Count >= 2)) return false;
                for (var i = 0; i < spec.Run.Count; i++)
                {
                    if (!RunSnaps[i].Matches(spec.Run[i])) return false;
                }
                return true;
            }
            if (IsGroup || spec.Message is not { } m) return false;
            if (m.Role == MessageRole.User)
            {
                return Message == m && ReferenceEquals(ContentRef, m.Content);
            }
            if (m.Role != MessageRole.Assistant || Message == null || Message.Role != MessageRole.Assistant) return false;
            if (CanRegenerate != spec.CanRegenerate || CanContinue != spec.CanContinue || CanRetry != spec.CanRetry
                || ShowLaneHeader != spec.ShowLaneHeader)
            {
                return false;
            }
            if (Streaming != m.Streaming || Failed != m.Failed || Truncated != m.Truncated
                || FinishReason != m.FinishReason
                || Rating != m.Rating || Model != m.Model || ServerId != m.ServerId
                || CreatedAt != m.CreatedAt)
            {
                return false;
            }
            // Streaming rows are patched in place by PatchStreamingBubble (33ms smooth pacing): their
            // content/thinking/citations AND ThinkingDone (delta flips it true, thinking false) must
            // not trigger a rebuild, or tool events would jump the visible text to the full answer.
            if (m.Streaming) return true;
            if (ThinkingDone != m.ThinkingDone || AgentKind != m.AgentKind) return false;
            return ReferenceEquals(ContentRef, m.Content)
                && ReferenceEquals(ThinkingRef, m.Thinking)
                && ReferenceEquals(CitationsRef, m.Citations)
                && CitationCount == m.Citations.Count;
        }
    }

    private static string ToolArgsRaw(CopilotMessage m)
    {
        try
        {
            if (m.ToolArgs is { } args
                && args.ValueKind != System.Text.Json.JsonValueKind.Undefined
                && args.ValueKind != System.Text.Json.JsonValueKind.Null)
            {
                return args.GetRawText();
            }
        }
        catch (Exception)
        {
        }
        return "";
    }

    private static List<RowSpec> BuildRowSpecs(IReadOnlyList<CopilotMessage> messages, bool multiLaneTurn)
    {
        var specs = new List<RowSpec>();
        if (messages.Count == 0)
        {
            specs.Add(new RowSpec { Key = "empty", IsEmpty = true });
            return specs;
        }
        var keys = new HashSet<string>(StringComparer.Ordinal);
        string Unique(string key)
        {
            while (!keys.Add(key)) key += "'";
            return key;
        }
        var i = 0;
        while (i < messages.Count)
        {
            var m = messages[i];
            if (m.Role == MessageRole.Tool)
            {
                var run = new List<CopilotMessage>();
                while (i < messages.Count && messages[i].Role == MessageRole.Tool)
                {
                    run.Add(messages[i]);
                    i++;
                }
                // One key per consecutive run: a single tool row growing into a group replaces in place.
                specs.Add(new RowSpec { Key = Unique("t:" + run[0].Id), Run = run });
                continue;
            }
            var index = i;
            specs.Add(new RowSpec
            {
                Key = Unique("m:" + m.Id),
                Message = m,
                // CanStartLane is the gate the store replays through (it truncates only the target
                // lane and sends that lane on the wire), so the buttons match what a click will
                // actually do: one lane of the final turn is replayable, while older turns,
                // synthesis rows and lanes that cannot be told apart stay hidden.
                CanRegenerate = m.Role == MessageRole.Assistant
                    && MessageReplay.CanStartLane(messages, index, ReplayMode.Regenerate, out _),
                CanContinue = m.Role == MessageRole.Assistant
                    && MessageReplay.CanStartLane(messages, index, ReplayMode.Continue, out _),
                // R1 F-05: a failed bubble can be retried only when its prompting user text is known.
                CanRetry = MessageActions.RetryPrompt(messages, index) != null,
                ShowLaneHeader = multiLaneTurn && m.Role == MessageRole.Assistant
                    && !string.IsNullOrEmpty(m.AgentKind),
            });
            i++;
        }
        return specs;
    }

    private RowEntry BuildEntry(RowSpec spec)
    {
        var entry = BuildEntryCore(spec);
        // A constant 2px transparent frame reserves space so search highlighting never reflows the
        // list; only BorderBrush changes (no row rebuild, no inline/highlighter churn).
        entry.Frame = new Border
        {
            Child = entry.Row,
            BorderThickness = new Thickness(2),
            CornerRadius = new CornerRadius(10),
            BorderBrush = new SolidColorBrush(Colors.Transparent),
        };
        return entry;
    }

    private RowEntry BuildEntryCore(RowSpec spec)
    {
        _rowsBuilt++;
        var entry = new RowEntry { Key = spec.Key, Row = null! };
        if (spec.IsEmpty)
        {
            entry.IsEmpty = true;
            entry.Row = _rows!.BuildEmptyState();
            return entry;
        }
        if (spec.Run != null)
        {
            var run = spec.Run;
            entry.IsGroup = run.Count >= 2;
            entry.Row = entry.IsGroup ? _rows!.BuildToolGroup(run) : _rows!.BuildToolRow(run[0]);
            entry.RunSnaps = run.Select(ToolSnap.From).ToList();
            return entry;
        }
        var m = spec.Message!;
        if (m.Role == MessageRole.User)
        {
            entry.Row = _rows!.BuildUserRow(m);
            entry.Message = m;
            entry.ContentRef = m.Content;
            return entry;
        }
        var (row, handles) = _rows!.BuildAssistantRow(
            m, spec.CanRegenerate, spec.CanContinue, spec.CanRetry, spec.ShowLaneHeader);
        entry.Row = row;
        entry.Handles = handles;
        entry.Message = m;
        entry.CanRegenerate = spec.CanRegenerate;
        entry.CanContinue = spec.CanContinue;
        entry.CanRetry = spec.CanRetry;
        entry.ShowLaneHeader = spec.ShowLaneHeader;
        entry.Streaming = m.Streaming;
        entry.Failed = m.Failed;
        entry.Truncated = m.Truncated;
        entry.ThinkingDone = m.ThinkingDone;
        entry.FinishReason = m.FinishReason;
        entry.Rating = m.Rating;
        entry.Model = m.Model;
        entry.AgentKind = m.AgentKind;
        entry.ServerId = m.ServerId;
        entry.CreatedAt = m.CreatedAt;
        entry.ContentRef = m.Content;
        entry.ThinkingRef = m.Thinking;
        entry.CitationsRef = m.Citations;
        entry.CitationCount = m.Citations.Count;
        if (handles != null) entry.StreamingId = m.Id;
        return entry;
    }

    private void FullRebuild(List<RowSpec> specs)
    {
        var rebuildStart = AppDiagnostics.Enabled ? Stopwatch.GetTimestamp() : 0;
        MessagePanel.Children.Clear();
        _rowEntries.Clear();
        _highlightedSearchEntry = null;
        _streamingHandles.Clear();
        _lastStreamingId = null;
        _lastScrolledLength = -1;
        foreach (var spec in specs)
        {
            var entry = BuildEntry(spec);
            _rowEntries.Add(entry);
            MessagePanel.Children.Add(entry.Frame);
        }
        RegisterStreamingHandles(resetThrottle: true);
        if (AppDiagnostics.Enabled)
        {
            // Distinct from Perf("chat.render"): this line measures rebuild-only (row construction),
            // while chat.render covers rebuild + layout + scroll; both appear in perf logs by design.
            AppDiagnostics.SlowOp("chat.full_rebuild", rebuildStart, 50, $"rows={specs.Count}");
            AppDiagnostics.Memory("chat", "full_rebuild", specs.Count);
        }
    }

    private bool TryReconcile(List<RowSpec> specs)
    {
        var oldCount = _rowEntries.Count;
        var newCount = specs.Count;
        // Same keys, or old keys are a prefix of new keys (append / in-place replace).
        if (newCount >= oldCount && PrefixMatches(specs, 0, oldCount))
        {
            for (var i = 0; i < oldCount; i++) ReconcileAt(i, specs[i]);
            for (var i = oldCount; i < newCount; i++) InsertRowAt(i, specs[i]);
            RegisterStreamingHandles(resetThrottle: false);
            return true;
        }
        // Old keys are a suffix of new keys (history prepend).
        if (newCount > oldCount && oldCount > 0)
        {
            var add = newCount - oldCount;
            var suffix = true;
            for (var i = 0; i < oldCount; i++)
            {
                if (_rowEntries[i].Key != specs[add + i].Key)
                {
                    suffix = false;
                    break;
                }
            }
            if (suffix)
            {
                for (var i = 0; i < add; i++) InsertRowAt(i, specs[i]);
                for (var i = 0; i < oldCount; i++) ReconcileAt(add + i, specs[add + i]);
                RegisterStreamingHandles(resetThrottle: false);
                return true;
            }
        }
        return false;
    }

    private bool PrefixMatches(List<RowSpec> specs, int offset, int count)
    {
        for (var i = 0; i < count; i++)
        {
            if (_rowEntries[i].Key != specs[offset + i].Key) return false;
        }
        return true;
    }

    private void ReconcileAt(int index, RowSpec spec)
    {
        if (_rowEntries[index].Matches(spec)) return;
        var oldRow = _rowEntries[index].Row;
        var focused = XamlRoot is { } xr ? FocusManager.GetFocusedElement(xr) : null;
        var hadFocus = focused != null && IsFocusWithin(focused, oldRow);
        var replacement = BuildEntry(spec);
        _rowEntries[index] = replacement;
        MessagePanel.Children[index] = replacement.Frame;
        if (hadFocus)
        {
            MessageScroller.Focus(FocusState.Programmatic);
        }
    }

    private static bool IsFocusWithin(object? focused, DependencyObject ancestor)
    {
        for (var cur = focused as DependencyObject; cur != null; cur = VisualTreeHelper.GetParent(cur))
        {
            if (ReferenceEquals(cur, ancestor)) return true;
        }
        return false;
    }

    private void InsertRowAt(int index, RowSpec spec)
    {
        var entry = BuildEntry(spec);
        _rowEntries.Insert(index, entry);
        MessagePanel.Children.Insert(index, entry.Frame);
    }

    private void RegisterStreamingHandles(bool resetThrottle)
    {
        var prevLast = _lastStreamingId;
        _streamingHandles.Clear();
        _lastStreamingId = null;
        foreach (var entry in _rowEntries)
        {
            if (entry.Handles != null && entry.StreamingId != null)
            {
                _streamingHandles[entry.StreamingId] = entry.Handles;
                _lastStreamingId = entry.StreamingId;
            }
        }
        var newHandles = _lastStreamingId != null && _streamingHandles.TryGetValue(_lastStreamingId, out var h)
            ? h
            : null;
        if (resetThrottle || _lastStreamingId != prevLast || !ReferenceEquals(_lastStreamingHandles, newHandles))
        {
            _lastScrolledLength = -1;
        }
        _lastStreamingHandles = newHandles;
    }

    private void PatchStreamingBubble()
    {
        if (_store == null || _markdown is not { } markdown) return;
        var patchStart = AppDiagnostics.Enabled ? Stopwatch.GetTimestamp() : 0;
        var messages = _store.GetMessagesSnapshot();
        // A multi-lane turn streams one assistant bubble per lane, so every streaming bubble is
        // patched in place (handles are keyed by bubble id). A streaming bubble without handles is
        // one the panel has not built yet (a new lane): rebuild so it gets a bubble, then resume
        // the 33ms path.
        var tail = default(CopilotMessage);
        StreamingBubbleHandles? tailHandles = null;
        var needsMore = false;
        for (var i = 0; i < messages.Count; i++)
        {
            var m = messages[i];
            if (m.Role != MessageRole.Assistant || !m.Streaming) continue;
            if (!_streamingHandles.TryGetValue(m.Id, out var handles))
            {
                tail = null;
                break;
            }
            PatchStreamingContent(m, handles, markdown);
            if (handles.VisibleContent.Length < m.ContentLength) needsMore = true;
            tail = m;
            tailHandles = handles;
        }
        if (tail == null || tailHandles == null)
        {
            // Either no bubble streams any more (the turn ended without a rebuild) or one appeared
            // that has no handles yet; both are resolved by reconciling rows from the snapshot.
            if (_lastStreamingId != null || HasStreamingAssistant(messages)) RenderMessages();
            return;
        }

        RenderTurnStats();
        EnsureSmoothTimer(needsMore);

        // The scroll throttle keeps a single node: it follows the trailing lane's visible length,
        // so one lane finishing early never shorts the pacing of the others.
        var visible = tailHandles.VisibleContent;
        if (_stickToBottom)
        {
            // Throttle streaming scroll calls: at most one per ~24 visible chars (or when caught up,
            // or when rendered content grew taller than the throttle would notice, e.g. line wraps).
            var delta = visible.Length - _lastScrolledLength;
            var behind = MessageScroller.ScrollableHeight - MessageScroller.VerticalOffset > FollowThreshold;
            if (visible.Length >= tail.ContentLength || delta < 0 || delta >= 24 || behind)
            {
                _lastScrolledLength = visible.Length;
                ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
            }
        }
        else
        {
            UpdateScrollChrome();
        }
        if (AppDiagnostics.Enabled)
        {
            AppDiagnostics.Perf("stream.patch", patchStart, 16, $"chars={visible.Length}");
        }
    }

    private static bool HasStreamingAssistant(IReadOnlyList<CopilotMessage> messages)
    {
        for (var i = 0; i < messages.Count; i++)
        {
            if (messages[i].Role == MessageRole.Assistant && messages[i].Streaming) return true;
        }
        return false;
    }

    /// <summary>Patches one streaming bubble in place (33ms smooth pacing, per-bubble markdown state).</summary>
    private void PatchStreamingContent(
        CopilotMessage streaming, StreamingBubbleHandles handles, MarkdownRenderer markdown)
    {
        if (handles.ThinkingText != null && handles.ThinkingText.Text != streaming.Thinking)
        {
            handles.ThinkingText.Text = streaming.Thinking;
        }
        if (handles.ThinkingHeader != null)
        {
            var header = streaming.ThinkingDone ? "思考过程" : "正在思考…";
            if (handles.ThinkingHeader.Text != header) handles.ThinkingHeader.Text = header;
        }

        // Message-aware pacing (audit R1 T4): read the O(1) length and the live buffer directly
        // instead of materializing the whole answer via streaming.Content every tick; a broken
        // prefix invariant (rewrite/shrink) is detected inside NextVisible via ContentStartsWith.
        var shown = handles.VisibleContent;
        var visible = SmoothStream.NextVisible(streaming, shown);
        handles.VisibleContent = visible;

        if (handles.RenderedContent != visible || handles.CitationCount != streaming.Citations.Count)
        {
            if (!string.IsNullOrEmpty(visible))
            {
                if (handles.LeadRing != null && handles.LeadRing.Visibility == Visibility.Visible)
                {
                    handles.LeadRing.Visibility = Visibility.Collapsed;
                    handles.BodyPanel.Children.Remove(handles.LeadRing);
                }

                var citationsSnapshot = streaming.Citations.ToList();
                var bubbleId = streaming.Id;
                void OnCite(int citeNo)
                {
                    // Kept prefix blocks still bind this closure; look up the live message on click
                    // so newly arrived or updated citation metadata is shown (not the old snapshot).
                    var live = _store?.GetMessagesSnapshot().FirstOrDefault(x => x.Id == bubbleId) ?? streaming;
                    var found = live.Citations.FirstOrDefault(c => c.CiteNo == citeNo)
                        ?? citationsSnapshot.FirstOrDefault(c => c.CiteNo == citeNo);
                    if (found != null) AppLogger.RunSafe(() => ShowCitationDialogAsync(found), "bot");
                }

                markdown.Patch(
                    handles.BodyPanel,
                    handles.MarkdownState,
                    streaming,
                    visible,
                    citationsSnapshot,
                    streaming.Streaming,
                    OnCite);
                handles.RenderedContent = visible;
                handles.CitationCount = citationsSnapshot.Count;
            }
        }
    }

    private void EnsureSmoothTimer(bool needed)
    {
        if (needed)
        {
            if (_smoothTimer == null)
            {
                _smoothTimer = DispatcherQueue.CreateTimer();
                _smoothTimer.Interval = TimeSpan.FromMilliseconds(33);
                _smoothTimer.IsRepeating = true;
                _smoothTimer.OnTick(timer =>
                {
                    if (_store?.IsStreaming == true) PatchStreamingBubble();
                    else timer.Stop();
                });
            }
            if (!_smoothTimer.IsRunning) _smoothTimer.Start();
        }
        else
        {
            _smoothTimer?.Stop();
        }
    }

    // MARK: - Scroll & history pagination

    private void MessageScroller_ViewChanged(object? sender, ScrollViewerViewChangedEventArgs e)
    {
        // Sample only settled scroll positions (ignore animation/measure intermediates).
        if (e.IsIntermediate) return;
        if (_isProgrammaticScroll)
        {
            _lastSettledOffset = MessageScroller.VerticalOffset;
            UpdateScrollChrome();
            return;
        }

        var offset = MessageScroller.VerticalOffset;
        var atBottom = MessageScroller.ScrollableHeight - offset <= FollowThreshold;
        var movedUp = offset < _lastSettledOffset - 0.5;
        var userDriven = _userScrollInFlight || movedUp;
        _lastSettledOffset = offset;
        _userScrollInFlight = false;

        if (userDriven)
        {
            _stickToBottom = atBottom; // only user scrolling may stop following the tail
            if (_messageSearchActive) _messageSearchUserScrolled = true;
        }
        else if (atBottom)
        {
            _stickToBottom = true; // content growth alone must not clear follow; reaching the end restores it
        }
        if (offset > TopLoadThreshold) _suppressTopLoad = false;
        UpdateScrollChrome();

        if (!userDriven || _suppressTopLoad) return; // programmatic/rebuild scrolls must not load history
        if (offset <= TopLoadThreshold
            && _store != null
            && _store.ActiveSessionId != null
            && _store.HasMoreHistory
            && !_store.IsLoadingHistory
            && !_loadingOlder)
        {
            _loadingOlder = true;
            AppLogger.RunSafe(LoadOlderAsync, "bot");
        }
    }

    /// <summary>Single entry point for code-driven scrolling; never treated as user intent.</summary>
    private void ProgrammaticScrollTo(double offset)
    {
        if (!MessageScroller.IsLoaded)
        {
            _userScrollInFlight = false;
            _suppressTopLoad = false;
            return;
        }
        var target = Math.Clamp(offset, 0, Math.Max(0, MessageScroller.ScrollableHeight));
        var gen = ++_programmaticScrollGeneration;
        _isProgrammaticScroll = true;
        if (!MessageScroller.ChangeView(null, target, null, disableAnimation: true))
        {
            // An animation was in flight or the view is not ready: drop the flag and skip this tick.
            _isProgrammaticScroll = false;
            _userScrollInFlight = false;
            _suppressTopLoad = false;
            return;
        }
        _lastSettledOffset = target;
        // Non-animated ChangeView usually raises ViewChanged synchronously; reset on the next loop
        // iteration too in case the view was already at the target and no event fired. Also clear the
        // one-shot user-intent/cooldown flags so a stale wheel or failed compensation cannot swallow
        // the next real user scroll.
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            if (gen != _programmaticScrollGeneration) return;
            _isProgrammaticScroll = false;
            _userScrollInFlight = false;
            _suppressTopLoad = false;
        });
    }

    private void UpdateScrollChrome()
    {
        var want = !_stickToBottom && MessageScroller.ScrollableHeight > FollowThreshold
            ? Visibility.Visible
            : Visibility.Collapsed;
        if (ScrollToBottomButton.Visibility != want) ScrollToBottomButton.Visibility = want;
        // Outline overlay: only on a long session (>= 4 turns) the user has scrolled up off the top;
        // scrolling back to the bottom hides it again.
        var showOutline = TurnOutlineVisibility.ShouldShow(
            _turnCount, TurnOutlineVisibility.IsScrolledUp(MessageScroller.VerticalOffset));
        var outlineVisibility = showOutline ? Visibility.Visible : Visibility.Collapsed;
        if (TurnOutlineButton.Visibility != outlineVisibility) TurnOutlineButton.Visibility = outlineVisibility;
    }

    private async Task LoadOlderAsync()
    {
        var beforeHeight = MessageScroller.ScrollableHeight;
        var beforeOffset = MessageScroller.VerticalOffset;
        var anchorRestoresBefore = _anchorRestoreCount;
        try
        {
            if (_store != null) await _store.LoadOlderHistoryAsync();
        }
        finally
        {
            _loadingOlder = false;
        }
        // RenderMessages rebuilds the panel when the older page arrives; compensate so the row the
        // user was reading stays put instead of jumping down by the prepended height.
        if (!_stickToBottom)
        {
            MessageScroller.UpdateLayout();
            var delta = MessageScroller.ScrollableHeight - beforeHeight;
            _suppressTopLoad = true; // also cool down empty/duplicate pages that did not grow
            // If RenderMessages already restored the keyed anchor for this page, its target is
            // fresher (and avoids overriding a scroll made during the await with stale beforeOffset).
            if (delta > 0.5 && _anchorRestoreCount == anchorRestoresBefore)
            {
                ProgrammaticScrollTo(beforeOffset + delta); // clears the cooldown on completion
            }
            else
            {
                DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () => _suppressTopLoad = false);
            }
        }
    }

    private void ScrollToBottomButton_Click(object sender, RoutedEventArgs e)
    {
        var hadFocus = ReferenceEquals(
            XamlRoot is { } xr ? FocusManager.GetFocusedElement(xr) : null, ScrollToBottomButton);
        _stickToBottom = true;
        _userScrollInFlight = false;
        UpdateScrollChrome();
        ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
        if (hadFocus && ScrollToBottomButton.Visibility != Visibility.Visible)
        {
            MessageScroller.Focus(FocusState.Programmatic); // IsTabStop=True: keep PgUp/PgDn working
        }
    }

    // MARK: - In-conversation message search (loaded window only)

    /// <summary>Opens the find bar and moves focus into it (Ctrl+Shift+F / toolbar button).</summary>
    public void FocusMessageSearch()
    {
        // Defer to Low so it lands after any tab-switch/layout pass, same as the sidebar search.
        if (!DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                if (!IsLoaded || Visibility != Visibility.Visible) return;
                OpenMessageSearchAndFocus();
            }))
        {
            if (IsLoaded) OpenMessageSearchAndFocus();
        }
    }

    private void OpenMessageSearchAndFocus()
    {
        if (MessageSearchBar.Visibility != Visibility.Visible)
        {
            _messageSearchStickBefore = _stickToBottom;
            _messageSearchUserScrolled = false;
            _messageSearchActive = true;
            MessageSearchBar.Visibility = Visibility.Visible;
            // The bar shrinks the viewport: keep the tail pinned when we were following it.
            MessageScroller.UpdateLayout();
            if (_stickToBottom) ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
        }
        _messageSearchDebounce?.Stop();
        _messageSearchDirty = false;
        var hasQuery = !string.IsNullOrWhiteSpace(MessageSearchBox.Text);
        RunMessageSearch(resetIndex: _messageSearchIndex < 0, navigate: hasQuery);
        MessageSearchBox.Focus(FocusState.Programmatic);
        MessageSearchBox.SelectAll();
    }

    private void MessageSearchOpenButton_Click(object sender, RoutedEventArgs e) => FocusMessageSearch();

    private void CloseMessageSearch()
    {
        _messageSearchDebounce?.Stop();
        _messageSearchDirty = false;
        ApplyMessageSearchHighlight(null);
        var wasVisible = MessageSearchBar.Visibility == Visibility.Visible;
        MessageSearchBar.Visibility = Visibility.Collapsed;
        _messageSearchActive = false;
        _messageSearchIndex = -1;
        _messageSearchResult = MessageSearchResult.Empty;
        _messageSearchTextCache.Clear();
        if (MessageSearchBox.Text.Length > 0) MessageSearchBox.Text = ""; // TextChanged ignores inactive bar
        if (wasVisible)
        {
            // Restore the follow-tail intent captured on open unless the user scrolled meanwhile.
            if (!_messageSearchUserScrolled) _stickToBottom = _messageSearchStickBefore;
            _userScrollInFlight = false;
            MessageScroller.UpdateLayout();
            if (_stickToBottom) ProgrammaticScrollTo(MessageScroller.ScrollableHeight);
            else UpdateScrollChrome();
        }
        if (Visibility == Visibility.Visible && IsLoaded) ComposerBox.Focus(FocusState.Programmatic);
    }

    private void MessageSearchBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        // IME composition fires TextChanged with intermediate pinyin; wait for the committed text.
        if (!_messageSearchActive || _messageSearchIme.IsComposing) return;
        _messageSearchDirty = true;
        _messageSearchDebounce?.Stop();
        _messageSearchDebounce?.Start();
    }

    private void MessageSearchBox_TextCompositionStarted(object sender, TextCompositionStartedEventArgs e)
        => _messageSearchIme.OnStarted();

    private void MessageSearchBox_TextCompositionEnded(object sender, TextCompositionEndedEventArgs e)
    {
        _messageSearchIme.OnEnded(NowMs);
        if (!_messageSearchActive) return;
        _messageSearchDirty = true;
        _messageSearchDebounce?.Stop();
        _messageSearchDebounce?.Start();
    }

    private void MessageSearchBox_LostFocus(object sender, RoutedEventArgs e)
    {
        // Safety net: an IME composition interrupted by focus loss may never raise Ended.
        var wasComposing = _messageSearchIme.IsComposing;
        _messageSearchIme.OnLostFocus(NowMs);
        if (!wasComposing || !_messageSearchActive) return;
        _messageSearchDirty = true;
        _messageSearchDebounce?.Stop();
        _messageSearchDebounce?.Start();
    }

    private void MessageSearchBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        // IME guard: VK_PROCESSKEY(229), active composition, or a confirming Enter/Escape within the
        // 80ms trailing window must stay with the IME, never navigate or close the bar.
        var shiftDown = InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Shift)
            .HasFlag(CoreVirtualKeyStates.Down);
        var imeSensitive = e.Key is VirtualKey.Escape or VirtualKey.Enter or VirtualKey.Tab
            or VirtualKey.Up or VirtualKey.Down;
        if (_messageSearchIme.ShouldIgnoreKey(NowMs, (int)e.Key, (int)e.OriginalKey, imeSensitive)) return;
        if (e.Key == VirtualKey.Escape)
        {
            e.Handled = true;
            CloseMessageSearch();
            return;
        }
        if (e.Key == VirtualKey.Enter)
        {
            e.Handled = true;
            StepMessageSearch(shiftDown ? -1 : 1);
        }
    }

    private void MessageSearchBar_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        // Esc while focus sits on the prev/next/close buttons (the TextBox handles its own Esc).
        if (e.Key != VirtualKey.Escape) return;
        // Same IME guard as the TextBox: a confirming/cancelling Esc during composition (or its
        // 80ms trailing window) must stay with the IME and never close the bar.
        if (_messageSearchIme.ShouldIgnoreKey(NowMs, (int)e.Key, (int)e.OriginalKey, imeSensitiveKey: true)) return;
        e.Handled = true;
        CloseMessageSearch();
    }

    private void MessageSearchPrevButton_Click(object sender, RoutedEventArgs e) => StepMessageSearch(-1);

    private void MessageSearchNextButton_Click(object sender, RoutedEventArgs e) => StepMessageSearch(1);

    private void MessageSearchCloseButton_Click(object sender, RoutedEventArgs e) => CloseMessageSearch();

    private void StepMessageSearch(int delta)
    {
        if (!_messageSearchActive) return;
        // Pending debounce: apply the latest text first (RunMessageSearch jumps to the first hit).
        if (FlushMessageSearchPending())
        {
            // User pressed Enter while a debounce was pending: announce the landed hit so the first
            // navigation isn't silent for screen-reader users.
            if (_messageSearchResult.Hits.Count > 0) AnnounceMessageSearchHit(_messageSearchIndex);
            return;
        }
        var hits = _messageSearchResult.Hits;
        if (hits.Count == 0) return;
        if (_messageSearchIndex < 0 || _messageSearchIndex >= hits.Count)
        {
            NavigateToMessageSearchHit(0, announce: true);
            return;
        }
        // Row-level highlight/scroll only changes per message; step across message boundaries so
        // repeated Enter presses don't stall on multiple occurrences inside one long message.
        var currentId = hits[_messageSearchIndex].MessageId;
        var next = _messageSearchIndex;
        var moved = false;
        for (var guard = 0; guard < hits.Count; guard++)
        {
            next += delta;
            if (next < 0) next = hits.Count - 1;
            if (next >= hits.Count) next = 0;
            if (hits[next].MessageId != currentId)
            {
                moved = true;
                break;
            }
        }
        // Every hit lives in the same message: nothing would move on screen, so do not re-announce.
        if (!moved) return;
        NavigateToMessageSearchHit(next, announce: true);
    }

    private bool FlushMessageSearchPending()
    {
        _messageSearchDebounce?.Stop();
        if (!_messageSearchDirty) return false;
        _messageSearchDirty = false;
        RunMessageSearch(resetIndex: true, navigate: true);
        return true;
    }

    private void RunMessageSearch(bool resetIndex, bool navigate, IReadOnlyList<CopilotMessage>? snapshot = null)
    {
        var messages = snapshot ?? _store?.GetMessagesSnapshot() ?? Array.Empty<CopilotMessage>();
        var query = MessageSearchBox.Text ?? "";
        var previousId = _messageSearchIndex >= 0 && _messageSearchIndex < _messageSearchResult.Hits.Count
            ? _messageSearchResult.Hits[_messageSearchIndex].MessageId
            : null;
        var result = MessageSearch.SearchCached(messages, query, _messageSearchTextCache);
        _messageSearchResult = result;

        if (result.Hits.Count == 0)
        {
            _messageSearchIndex = -1;
            ApplyMessageSearchHighlight(null);
        }
        else if (resetIndex)
        {
            _messageSearchIndex = 0;
        }
        else if (previousId != null)
        {
            // Keep the same message after a re-render/streaming update when it still has hits.
            var same = -1;
            for (var i = 0; i < result.Hits.Count; i++)
            {
                if (result.Hits[i].MessageId == previousId) { same = i; break; }
            }
            _messageSearchIndex = same >= 0 ? same : Math.Min(Math.Max(_messageSearchIndex, 0), result.Hits.Count - 1);
        }
        else
        {
            _messageSearchIndex = Math.Min(Math.Max(_messageSearchIndex, 0), result.Hits.Count - 1);
        }

        if (result.Hits.Count > 0)
        {
            if (navigate) NavigateToMessageSearchHit(_messageSearchIndex, announce: false);
            else ApplyMessageSearchHighlight(FindRowForMessage(result.Hits[_messageSearchIndex].MessageId));
        }
        UpdateMessageSearchUi();
    }

    private void NavigateToMessageSearchHit(int index, bool announce)
    {
        var hits = _messageSearchResult.Hits;
        if (hits.Count == 0) return;
        index = ((index % hits.Count) + hits.Count) % hits.Count;
        _messageSearchIndex = index;
        var hit = hits[index];
        var entry = FindRowForMessage(hit.MessageId);
        ApplyMessageSearchHighlight(entry);
        UpdateMessageSearchUi();
        if (entry != null && MessageScroller.IsLoaded)
        {
            MessageScroller.UpdateLayout();
            double rowTop;
            try
            {
                rowTop = entry.Frame.TransformToVisual(MessagePanel)
                    .TransformPoint(new Windows.Foundation.Point(0, 0)).Y;
            }
            catch (Exception)
            {
                rowTop = EstimateRowTop(entry);
            }
            var centered = rowTop - Math.Max(0, (MessageScroller.ViewportHeight - entry.Frame.ActualHeight) / 2);
            var target = Math.Clamp(centered, 0, Math.Max(0, MessageScroller.ScrollableHeight));
            // An explicit jump is user intent: stop following the tail so streaming does not yank the
            // viewport back. Closing the bar restores the intent captured when it was opened.
            _stickToBottom = MessageScroller.ScrollableHeight - target <= FollowThreshold;
            _userScrollInFlight = false;
            ProgrammaticScrollTo(target);
            UpdateScrollChrome();
        }
        if (announce)
        {
            AnnounceMessageSearchHit(index);
        }
    }

    private void AnnounceMessageSearchHit(int index)
    {
        var hits = _messageSearchResult.Hits;
        if (index < 0 || index >= hits.Count) return;
        var role = hits[index].Role == MessageRole.User ? "你" : "助手";
        ScreenReaderService.Announce($"第 {index + 1}/{hits.Count} 处匹配（{role}）");
    }

    private double EstimateRowTop(RowEntry target)
    {
        var top = MessagePanel.Padding.Top;
        foreach (var entry in _rowEntries)
        {
            if (ReferenceEquals(entry, target)) break;
            top += entry.Frame.ActualHeight + MessagePanel.Spacing;
        }
        return top;
    }

    private RowEntry? FindRowForMessage(string messageId)
    {
        foreach (var entry in _rowEntries)
        {
            if (entry.Message is { } m && m.Id == messageId && !entry.IsGroup) return entry;
        }
        return null;
    }

    private static readonly SolidColorBrush TransparentBrush = new(Colors.Transparent);

    private void ApplyMessageSearchHighlight(RowEntry? target)
    {
        if (_highlightedSearchEntry != null && !ReferenceEquals(_highlightedSearchEntry, target))
        {
            _highlightedSearchEntry.Frame.BorderBrush = TransparentBrush;
        }
        _highlightedSearchEntry = target;
        if (target == null) return;
        var accent = _theme?.Brush("FachuanBlueFg");
        if (accent != null) target.Frame.BorderBrush = accent;
    }

    private void UpdateMessageSearchUi()
    {
        var result = _messageSearchResult;
        if (!result.HasQuery)
        {
            MessageSearchCount.Text = MessageSearch.EmptyHint(result.LoadedCount);
        }
        else if (result.Hits.Count == 0)
        {
            var hint = $"无匹配 · {MessageSearch.EmptyHint(result.LoadedCount)}";
            MessageSearchCount.Text = result.Truncated ? hint + "（已截断）" : hint;
        }
        else
        {
            var i = Math.Clamp(_messageSearchIndex, 0, result.Hits.Count - 1);
            MessageSearchCount.Text = result.Truncated
                ? $"第 {i + 1}/{result.Hits.Count} 处（已截断）"
                : $"第 {i + 1}/{result.Hits.Count} 处";
        }
        var hasHits = result.Hits.Count > 0;
        MessageSearchPrevButton.IsEnabled = hasHits;
        MessageSearchNextButton.IsEnabled = hasHits;
    }

    // MARK: - Backends / model / thinking pills

    private static string RiskLevelText(string? level) => (level ?? "").Trim().ToLowerInvariant() switch
    {
        "low" => "低",
        "medium" or "moderate" => "中",
        "high" => "高",
        "critical" => "严重",
        "" => "未知",
        _ => "其他",
    };

    private static string ThinkingLabel(string level) => ThinkingText.Label(level);

    // Responsive density for the composer toolbar: below 672 DIP (16 DIP hysteresis) the compact
    // button collapses to its icon so nothing is clipped at 900 DIP window + 225% text scale.
    private const double ComposerFullToCompact = 672;
    private const double ComposerCompactToFull = 688;
    private bool _composerDensityInit;
    private bool _compactIconOnly;

    private void UpdateComposerDensity()
    {
        var width = ComposerActionsGrid.ActualWidth;
        if (width <= 0) return;
        var iconOnly = _composerDensityInit
            ? (_compactIconOnly ? width < ComposerCompactToFull : width < ComposerFullToCompact)
            : width < ComposerFullToCompact;
        if (!_composerDensityInit)
        {
            _composerDensityInit = true;
            if (!iconOnly) return; // XAML default already shows the text version
        }
        if (iconOnly == _compactIconOnly) return;
        _compactIconOnly = iconOnly;
        CompactButtonText.Visibility = iconOnly ? Visibility.Collapsed : Visibility.Visible;
        CompactButtonIcon.Visibility = iconOnly ? Visibility.Visible : Visibility.Collapsed;
        CompactButton.Padding = iconOnly ? new Thickness(6, 4, 6, 4) : new Thickness(6, 2, 6, 2);
    }

    private void RenderBackends()
    {
        if (_store == null) return;
        var current = _store.Backends.FirstOrDefault(b => b.Kind == _store.SelectedBackend)
            ?? _store.Backends.FirstOrDefault(b => b.Available);
        var kind = current?.Kind ?? _store.SelectedBackend;
        var label = current?.Label ?? (kind.Length > 0 ? kind : "Agent");

        // The picker is rebuilt from the store on every Backends event, so the checked lanes below
        // always mirror SelectedAgents (a single-lane pick clears them store-side and they go blank
        // here; a session/account switch starts from whatever the store now holds).
        var pickedKinds = _store.GetSelectedAgentsSnapshot()
            .Select(a => a.Kind ?? "")
            .Where(k => k.Length > 0)
            .Distinct(StringComparer.Ordinal)
            .ToList();
        if (pickedKinds.Count >= MultiLaneSelection.ExplicitMultiMinLanes)
        {
            label = $"{pickedKinds.Count} 栏对照";
        }

        var agentMenu = new MenuFlyout();
        foreach (var b in _store.Backends.Where(x => x.Available))
        {
            var bKind = b.Kind;
            var item = new RadioMenuFlyoutItem
            {
                Text = string.IsNullOrEmpty(b.Label) ? b.Kind : b.Label,
                GroupName = "agent",
                IsChecked = b.Kind == kind,
            };
            item.Click += (_, _) => _store.SelectBackend(bKind);
            agentMenu.Items.Add(item);
        }
        // Explicit multi-lane picks sit below the single-lane radios: each available backend is a
        // checkable lane, and 2+ checked lanes make the next send ask all of them at once.
        var lanesMenu = new MenuFlyoutSubItem { Text = $"多栏对照（最多 {MultiLaneSelection.ExplicitMultiMaxLanes} 栏）" };
        foreach (var b in _store.Backends.Where(x => x.Available))
        {
            var backend = b;
            var laneItem = new ToggleMenuFlyoutItem
            {
                Text = string.IsNullOrEmpty(backend.Label) ? backend.Kind : backend.Label,
                IsChecked = pickedKinds.Contains(backend.Kind, StringComparer.Ordinal),
            };
            if (!laneItem.IsChecked && pickedKinds.Count >= MultiLaneSelection.ExplicitMultiMaxLanes)
            {
                laneItem.IsEnabled = false;
                ToolTipService.SetToolTip(laneItem, MultiLaneCapReason);
            }
            laneItem.Click += (_, _) => ToggleMultiLane(backend);
            lanesMenu.Items.Add(laneItem);
        }
        agentMenu.Items.Add(new MenuFlyoutSeparator());
        agentMenu.Items.Add(lanesMenu);
        AgentDropDown.Flyout = agentMenu;
        AgentDropDownText.Text = label;
        var tip = pickedKinds.Count >= MultiLaneSelection.ExplicitMultiMinLanes
            ? $"多栏对照（当前 {pickedKinds.Count} 栏：{string.Join("、", pickedKinds)}）"
            : $"选择 Agent（当前：{label}）";
        ToolTipService.SetToolTip(AgentDropDown, tip);
        AutomationProperties.SetName(AgentDropDown, tip);

        var models = current?.Models ?? new List<string>();
        if (models.Count == 0)
        {
            ModelDropDown.Visibility = Visibility.Collapsed;
        }
        else
        {
            ModelDropDown.Visibility = Visibility.Visible;
            var modelMenu = new MenuFlyout();
            var defaultItem = new RadioMenuFlyoutItem
            {
                Text = "默认模型",
                GroupName = "model",
                IsChecked = string.IsNullOrEmpty(_store.SelectedModel),
            };
            defaultItem.Click += (_, _) => _store.SelectModel("");
            modelMenu.Items.Add(defaultItem);
            foreach (var m in models)
            {
                var modelName = m;
                var item = new RadioMenuFlyoutItem
                {
                    Text = modelName,
                    GroupName = "model",
                    IsChecked = _store.SelectedModel == modelName,
                };
                item.Click += (_, _) => _store.SelectModel(modelName);
                modelMenu.Items.Add(item);
            }
            ModelDropDown.Flyout = modelMenu;
            var modelLabel = string.IsNullOrEmpty(_store.SelectedModel)
                ? (string.IsNullOrEmpty(current?.DefaultModel) ? "默认模型" : current!.DefaultModel!)
                : _store.SelectedModel;
            ModelDropDownText.Text = modelLabel;
            ToolTipService.SetToolTip(ModelDropDown, $"选择模型（当前：{modelLabel}）");
            AutomationProperties.SetName(ModelDropDown, $"选择模型（当前：{modelLabel}）");
        }

        var levels = current?.ThinkingLevels is { Count: > 0 } tl
            ? tl
            : new List<string> { "off", "low", "high", "xhigh", "max" };
        var thinkMenu = new MenuFlyout();
        var defaultThink = new RadioMenuFlyoutItem
        {
            Text = "默认",
            GroupName = "thinking",
            IsChecked = string.IsNullOrEmpty(_store.SelectedThinkingLevel),
        };
        defaultThink.Click += (_, _) => _store.SelectThinkingLevel("");
        thinkMenu.Items.Add(defaultThink);
        thinkMenu.Items.Add(new MenuFlyoutSeparator());
        foreach (var level in levels)
        {
            var lv = level;
            var item = new RadioMenuFlyoutItem
            {
                Text = ThinkingLabel(lv),
                GroupName = "thinking",
                IsChecked = _store.SelectedThinkingLevel == lv,
            };
            item.Click += (_, _) => _store.SelectThinkingLevel(lv);
            thinkMenu.Items.Add(item);
        }
        ThinkingDropDown.Flyout = thinkMenu;
        var thinkingLabel = ThinkingLabel(_store.SelectedThinkingLevel);
        ThinkingDropDownText.Text = thinkingLabel;
        ToolTipService.SetToolTip(ThinkingDropDown, $"思考强度（当前：{thinkingLabel}）");
        AutomationProperties.SetName(ThinkingDropDown, $"思考强度（当前：{thinkingLabel}）");
    }

    // MARK: - Attachments (picker + drag-drop + clipboard image paste)

    private static readonly string MultiLaneCapReason =
        $"最多同时选择 {MultiLaneSelection.ExplicitMultiMaxLanes} 栏；再选请先取消一栏";

    /// <summary>
    /// Toggles one backend as a multi-lane pick. The edit goes through <see cref="MultiLaneSelection"/>
    /// so the Core rules apply unchanged (one lane per kind, at most ExplicitMultiMaxLanes picked);
    /// the store is then handed the whole list, and an empty list falls back to the single-lane
    /// picks (SetSelectedAgents never rewrites SelectedBackend/Model/ThinkingLevel).
    /// </summary>
    private void ToggleMultiLane(BackendOption backend)
    {
        var store = _store;
        if (store == null) return;
        var picked = store.GetSelectedAgentsSnapshot()
            .Where(a => !string.IsNullOrEmpty(a.Kind))
            .Select(a => new MultiLaneChoice(a.Kind, a.Model, a.ThinkingLevel))
            .ToList();
        var selection = new MultiLaneSelection(picked, store.SelectedBackend);
        if (picked.Any(c => c.Kind == backend.Kind))
        {
            selection.Toggle(backend.Kind);
        }
        else
        {
            if (picked.Count >= MultiLaneSelection.ExplicitMultiMaxLanes)
            {
                ShowTransientStatus(MultiLaneCapReason);
                return;
            }
            var added = selection.Add(LaneChoiceFor(backend, store.SelectedThinkingLevel));
            if (added.IsRejected)
            {
                ShowTransientStatus(added.Issues[0].Message);
                return;
            }
        }
        store.SetSelectedAgents(selection.Lanes
            .Select(c => new AgentSpec { Kind = c.Kind, Model = c.Model, ThinkingLevel = c.ThinkingLevel })
            .ToList());
    }

    /// <summary>
    /// One lane as picked: the backend's default model and the composer's current thinking level,
    /// each only when that backend actually offers it (a level it does not list would be rejected
    /// by the backend, and a model is never silently substituted).
    /// </summary>
    private static MultiLaneChoice LaneChoiceFor(BackendOption backend, string thinkingLevel)
    {
        var defaultModel = backend.DefaultModel ?? "";
        var model = defaultModel.Length > 0 && backend.Models.Contains(defaultModel) ? defaultModel : null;
        var level = thinkingLevel.Length > 0 && backend.ThinkingLevels.Contains(thinkingLevel) ? thinkingLevel : null;
        return new MultiLaneChoice(backend.Kind, model, level);
    }

    private void RenderAttachments()
    {
        if (_store == null || _theme == null) return;
        AttachmentPanel.Children.Clear();
        var items = _store.GetAttachmentsSnapshot();
        AttachmentScroller.Visibility = items.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
        foreach (var att in items)
        {
            var id = att.AttachmentId;
            var removeBtn = new Button
            {
                Content = new FontIcon { Glyph = "\uE711", FontSize = 9, Foreground = _theme.Brush("FachuanMutedForeground") },
                Background = new SolidColorBrush(Colors.Transparent),
                BorderThickness = new Thickness(0),
                Padding = new Thickness(4, 2, 4, 2),
                MinWidth = 0,
                MinHeight = 0,
            };
            ToolTipService.SetToolTip(removeBtn, "移除附件");
            AutomationProperties.SetName(removeBtn, $"移除附件 {att.Filename}");
            removeBtn.Click += (_, _) =>
            {
                _store.RemoveAttachment(id);
                // The chip bar is rebuilt without the clicked button: if focus fell to nowhere,
                // return it to the composer on the next dispatcher turn.
                DispatcherQueue.SafeEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
                {
                    if (XamlRoot is { } xr && FocusManager.GetFocusedElement(xr) is null)
                    {
                        ComposerBox.Focus(FocusState.Programmatic);
                    }
                });
            };

            var chip = new Border
            {
                Background = _theme.Brush("FachuanCard"),
                BorderBrush = _theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 3, 4, 3),
                Child = new StackPanel
                {
                    Orientation = Orientation.Horizontal,
                    Spacing = 6,
                    Children =
                    {
                        new FontIcon { Glyph = "\uE723", FontSize = 11, Foreground = _theme.Brush("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center },
                        new TextBlock
                        {
                            Text = $"{att.Filename} ({FormatSize(att.Size)})",
                            FontSize = 11,
                            Foreground = _theme.Brush("FachuanForeground"),
                            MaxWidth = 220,
                            TextTrimming = TextTrimming.CharacterEllipsis,
                            VerticalAlignment = VerticalAlignment.Center,
                        },
                        removeBtn,
                    },
                },
            };
            AttachmentPanel.Children.Add(chip);
        }
    }

    private void AttachButton_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(PickAndUploadFilesAsync, "upload");

    private async Task PickAndUploadFilesAsync()
    {
        if (_store == null || _hostWindow == null) return;
        var picker = new FileOpenPicker
        {
            ViewMode = PickerViewMode.List,
            SuggestedStartLocation = PickerLocationId.DocumentsLibrary,
        };
        foreach (var ext in UploadLimits.AllowedAttachmentExtensions) picker.FileTypeFilter.Add(ext);
        var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(_hostWindow);
        WinRT.Interop.InitializeWithWindow.Initialize(picker, hwnd);

        IReadOnlyList<StorageFile> files;
        try
        {
            files = await picker.PickMultipleFilesAsync();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("upload", $"File picker failed: {ex.GetType().Name}");
            ShowTransientStatus("无法打开文件选择器，请重试");
            return;
        }
        if (files == null || files.Count == 0) return;
        await UploadFilesSequentiallyAsync(files);
    }

    private void DropTarget_DragOver(object sender, DragEventArgs e)
    {
        var hasFiles = e.DataView.Contains(StandardDataFormats.StorageItems);
        var busy = _store?.IsStreaming == true || _store?.IsUploadingAttachment == true;
        if (hasFiles && !busy && e.AllowedOperations.HasFlag(DataPackageOperation.Copy))
        {
            e.AcceptedOperation = DataPackageOperation.Copy;
            e.DragUIOverride.Caption = _store == null ? "添加为附件" : "上传为附件";
            e.DragUIOverride.IsCaptionVisible = true;
            DropOverlay.Visibility = Visibility.Visible;
        }
        else
        {
            e.AcceptedOperation = DataPackageOperation.None;
            DropOverlay.Visibility = Visibility.Collapsed;
        }
        // Always consume the drag-over so the composer TextBox never sees a stray drop target.
        e.Handled = true;
    }

    private void DropTarget_DragLeave(object sender, DragEventArgs e)
    {
        DropOverlay.Visibility = Visibility.Collapsed;
    }

    private void DropTarget_Drop(object sender, DragEventArgs e)
    {
        DropOverlay.Visibility = Visibility.Collapsed;
        if (!e.DataView.Contains(StandardDataFormats.StorageItems)) return;
        if (_store?.IsStreaming == true || _store?.IsUploadingAttachment == true)
        {
            ShowTransientStatus("正在生成或上传附件，完成后再添加");
            e.Handled = true;
            return;
        }
        e.Handled = true;
        var deferral = e.GetDeferral();
        var dataView = e.DataView;
        AppLogger.RunSafe(async () =>
        {
            IReadOnlyList<IStorageItem> items;
            try
            {
                items = await dataView.GetStorageItemsAsync();
            }
            finally
            {
                deferral.Complete();
            }
            await AttachStorageItemsAsync(items);
        }, "upload");
    }

    private async Task AttachStorageItemsAsync(IReadOnlyList<IStorageItem> items)
    {
        var files = new List<StorageFile>(items.Count);
        foreach (var item in items)
        {
            if (item is StorageFile file) files.Add(file);
        }
        if (files.Count > 0) await UploadFilesSequentiallyAsync(files);
    }

    /// <summary>
    /// Uploads a batch of files one at a time. A single failure (file locked by another app,
    /// permission denied, dropped network share) is logged and counted without aborting the files
    /// after it (audit R1 T14). Local skips (unsupported type / empty / over 20 MB) report their
    /// own status inside <see cref="UploadStorageFileAsync"/> and are not counted as failures.
    /// Shows an aggregate status when anything failed or more than one file landed.
    /// </summary>
    private async Task<int> UploadFilesSequentiallyAsync(IReadOnlyList<StorageFile> files)
    {
        var succeeded = 0;
        var failed = 0;
        string? firstFailedName = null;
        foreach (var file in files)
        {
            try
            {
                if (await UploadStorageFileAsync(file)) succeeded++;
            }
            catch (Exception ex)
            {
                failed++;
                firstFailedName ??= file.Name;
                AppLogger.Error("upload", $"Attachment upload failed: {ex.GetType().Name}", ex);
            }
        }
        if (failed > 0)
        {
            var first = firstFailedName ?? "文件";
            ShowTransientStatus(succeeded > 0
                ? $"{succeeded} 个成功，{failed} 个失败（首个：「{first}」）"
                : $"{failed} 个失败（首个：「{first}」），请重试");
        }
        else if (succeeded > 1)
        {
            ShowTransientStatus($"已添加 {succeeded} 个附件");
        }
        return succeeded;
    }

    private async Task<bool> UploadStorageFileAsync(StorageFile file)
    {
        if (_store == null) return false;
        if (!UploadLimits.IsAllowedAttachment(file.Name))
        {
            ShowTransientStatus($"「{file.Name}」类型不支持，已跳过");
            return false;
        }
        var props = await file.GetBasicPropertiesAsync();
        if (props.Size == 0)
        {
            ShowTransientStatus($"文件「{file.Name}」为空，已跳过");
            return false;
        }
        if (props.Size > (ulong)MaxUploadBytes)
        {
            ShowTransientStatus($"文件「{file.Name}」超过 20 MB 限制，已跳过");
            return false;
        }
        using var stream = await file.OpenStreamForReadAsync();
        using var ms = new MemoryStream((int)props.Size);
        await stream.CopyToAsync(ms);
        var mime = string.IsNullOrWhiteSpace(file.ContentType) ? "application/octet-stream" : file.ContentType;
        var item = await _store.UploadAttachmentAsync(file.Name, mime, ms.ToArray());
        return item != null;
    }

    private async Task TryPasteClipboardImageAsync()
    {
        if (_store == null) return;
        if (_store.IsStreaming)
        {
            ShowTransientStatus("正在生成，完成后再添加");
            return;
        }
        byte[] bytes;
        try
        {
            var content = Clipboard.GetContent();
            if (!content.Contains(StandardDataFormats.Bitmap)) return;
            var streamRef = await content.GetBitmapAsync();
            using var randomStream = await streamRef.OpenReadAsync();
            if (randomStream.Size == 0 || randomStream.Size > (ulong)MaxUploadBytes)
            {
                ShowTransientStatus("剪贴板图片为空或超过 20 MB，未添加");
                return;
            }
            // GetBitmapAsync does not guarantee PNG (some apps place BMP/JPEG): always re-encode to
            // PNG so the backend's content-vs-extension check passes and MIME matches the bytes.
            bytes = await EncodeClipboardBitmapAsPngAsync(randomStream);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("upload", $"Clipboard image read failed: {ex.GetType().Name}");
            ShowTransientStatus("无法读取剪贴板图片，未添加");
            return;
        }
        if (bytes.Length == 0 || bytes.Length > MaxUploadBytes)
        {
            ShowTransientStatus("剪贴板图片为空或超过 20 MB，未添加");
            return;
        }
        var name = $"clipboard-{DateTime.Now:yyyyMMdd-HHmmss}.png";
        PendingAttachment? item;
        try
        {
            item = await _store.UploadAttachmentAsync(name, "image/png", bytes);
        }
        catch (Exception ex)
        {
            AppLogger.Error("upload", $"Clipboard image upload failed: {ex.GetType().Name}", ex);
            ShowTransientStatus("粘贴图片失败，请重试");
            return;
        }
        if (item != null) ShowTransientStatus("已粘贴剪贴板图片为附件");
    }

    private static async Task<byte[]> EncodeClipboardBitmapAsPngAsync(IRandomAccessStream source)
    {
        var decoder = await BitmapDecoder.CreateAsync(source);
        using var bitmap = await decoder.GetSoftwareBitmapAsync();
        using var outStream = new InMemoryRandomAccessStream();
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, outStream);
        encoder.SetSoftwareBitmap(bitmap);
        await encoder.FlushAsync();
        outStream.Seek(0);
        var bytes = new byte[outStream.Size];
        await outStream.ReadAsync(bytes.AsBuffer(), (uint)bytes.Length, InputStreamOptions.None);
        return bytes;
    }

    // MARK: - Composer & Steer

    private void ComposerBox_PreviewKeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (_composerIme.IsComposing) return; // don't hijack Ctrl+V mid-composition
        if (e.Key == VirtualKey.V)
        {
            var ctrl = InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Control)
                .HasFlag(CoreVirtualKeyStates.Down);
            if (ctrl)
            {
                try
                {
                    var clip = Clipboard.GetContent();
                    if (clip.Contains(StandardDataFormats.StorageItems))
                    {
                        // Files copied in Explorer: paste as attachments (same validation as drag-drop).
                        if (_store?.IsStreaming == true || _store?.IsUploadingAttachment == true)
                        {
                            ShowTransientStatus("正在生成或上传附件，完成后再添加");
                            if (!clip.Contains(StandardDataFormats.Text)) e.Handled = true;
                        }
                        else if (DispatcherQueue.SafeEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Normal, () =>
                        {
                            AppLogger.RunSafe(async () =>
                            {
                                var items = await clip.GetStorageItemsAsync();
                                await AttachStorageItemsAsync(items);
                            }, "upload");
                        }))
                        {
                            e.Handled = true;
                        }
                    }
                    else if (!clip.Contains(StandardDataFormats.Text) && clip.Contains(StandardDataFormats.Bitmap))
                    {
                        // Clipboard reads can block/throw inside a XAML key event; defer to the queue.
                        // Only swallow the key when the work was actually queued.
                        var queued = DispatcherQueue.TryEnqueue(() =>
                        {
                            AppLogger.RunSafe(async () =>
                            {
                                try { await TryPasteClipboardImageAsync(); }
                                catch (Exception ex)
                                {
                                    AppLogger.Warn("upload", $"Clipboard paste failed: {ex.GetType().Name}");
                                    ShowTransientStatus("粘贴图片失败，请重试");
                                }
                            }, "upload");
                        });
                        if (queued) e.Handled = true;
                    }
                }
                catch (Exception)
                {
                }
            }
        }
    }

    private static long NowMs => Environment.TickCount64;

    private void ComposerBox_TextCompositionStarted(object sender, TextCompositionStartedEventArgs e)
        => _composerIme.OnStarted();

    private void ComposerBox_TextCompositionEnded(object sender, TextCompositionEndedEventArgs e)
        => _composerIme.OnEnded(NowMs);

    private void ComposerBox_LostFocus(object sender, RoutedEventArgs e)
    {
        // Losing focus mid-composition may never raise TextCompositionEnded; mark interrupted so an
        // immediate click on Send can't submit half-typed pinyin, and Ctrl+Enter works on return.
        _composerIme.OnLostFocus(NowMs);
    }

    /// <summary>Resets IME state before the window deactivates/hides (Ended may never arrive).</summary>
    public void ResetImeState()
    {
        _composerIme.Reset();
        _messageSearchIme.Reset();
    }

    private void ComposerBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        // IME guard: VK_PROCESSKEY(229), active composition, or an IME-sensitive key within the
        // 80ms trailing window after composition end (some IMEs deliver the confirming Enter late).
        var ctrlDown = e.Key == VirtualKey.Enter && InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Control)
            .HasFlag(CoreVirtualKeyStates.Down);
        // Ctrl+Enter is the explicit send chord, never an IME confirm key, so the trailing window
        // must not swallow it (bare Enter stays protected as the IME candidate-confirm key).
        var imeSensitive = e.Key is VirtualKey.Escape or VirtualKey.Up or VirtualKey.Down or VirtualKey.Tab
            || (e.Key == VirtualKey.Enter && !ctrlDown);
        if (_composerIme.ShouldIgnoreKey(NowMs, (int)e.Key, (int)e.OriginalKey, imeSensitive)) return;
        if (e.Key == VirtualKey.Enter)
        {
            if (ctrlDown)
            {
                e.Handled = true;
                // Ctrl+Shift+Enter queues a follow-up instead of steering into the running turn.
                var shiftDown = InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Shift)
                    .HasFlag(CoreVirtualKeyStates.Down);
                AppLogger.RunSafe(shiftDown ? SendFollowUpFromComposerAsync : SendFromComposerAsync, "bot");
            }
            // Bare Enter always inserts newline (PIT-006).
        }
    }

    private void ComposerBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        if (_suppressDraftSync || _store == null) return;
        _store.SetDraftText(ComposerBox.Text);
        // Refresh the context label's draft estimate (cheap char scan; no layout changes).
        if (_store.ContextTotalTokens != null) RenderStatus();
        // Persist on a short debounce instead of writing drafts.json on every keystroke.
        if (_draftTimer == null)
        {
            _draftTimer = DispatcherQueue.CreateTimer();
            _draftTimer.Interval = TimeSpan.FromMilliseconds(400);
            _draftTimer.IsRepeating = false;
            _draftTimer.OnTick(_ => _store?.FlushDraft());
        }
        _draftTimer.Stop();
        _draftTimer.Start();
    }

    private long _streamStartedAtMs;

    private void SendButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store == null) return;
        if (_store.IsStreaming)
        {
            // A fast double-click on Send hits the second click right after the first started the
            // stream: don't let it turn into an immediate Stop.
            if (Environment.TickCount64 - _streamStartedAtMs < 350) return;
            AppLogger.RunSafe(() => _store.StopAsync(), "bot");
            return;
        }
        if (_composerIme.IsComposing || _composerIme.WasInterruptedRecently(NowMs))
        {
            ComposerBox.Focus(FocusState.Programmatic);
            ShowTransientStatus("请先完成输入法选词");
            return;
        }
        AppLogger.RunSafe(SendFromComposerAsync, "bot");
    }

    private async Task SendFromComposerAsync()
    {
        var store = _store;
        if (store == null) return;
        AppLogger.Breadcrumb("chat", "send");
        if (_composerIme.IsComposing) return; // compositions can't be sent half-typed (Ctrl+Enter path too)
        var text = ComposerBox.Text;

        // Steer while streaming: queue follow-up instruction for the next segment.
        if (store.IsStreaming)
        {
            if (string.IsNullOrWhiteSpace(text)) return;
            var steerSession = store.ActiveSessionId;
            var (ok, disposition) = await store.SteerAsync(text);
            if (!ReferenceEquals(_store, store)) return;
            if (store.ActiveSessionId != steerSession)
            {
                // Session switched while the steer POST was in flight: don't clear the new session's
                // composer/draft or claim the steer landed here.
                return;
            }
            if (ok)
            {
                // success covers queued/follow_up (queued for next segment) and handled (the model
                // picked it up immediately) as well as unknown dispositions from newer backends.
                _suppressDraftSync = true;
                ComposerBox.Text = "";
                _suppressDraftSync = false;
                store.SetDraftText("");
                ShowTransientStatus(disposition is "queued" or "follow_up" ? "已加入本轮插话队列" : "插话已送达");
            }
            else
            {
                ShowTransientStatus("插话未送达，文字已保留，请重试");
            }
            return;
        }

        if (string.IsNullOrWhiteSpace(text) && store.GetAttachmentsSnapshot().Count == 0) return;
        if (store.IsUploadingAttachment)
        {
            ShowTransientStatus("正在上传附件，完成后再发送");
            return;
        }
        if (store.IsCompacting)
        {
            ShowTransientStatus("正在压缩上下文，完成后再发送");
            return;
        }

        _suppressDraftSync = true;
        ComposerBox.Text = "";
        _suppressDraftSync = false;
        _stickToBottom = true;
        _userScrollInFlight = false;
        _suppressTopLoad = false;
        var agents = store.BuildAgentSpecs();
        var sendSession = store.ActiveSessionId;
        var sent = await store.SendAsync(text, agents);
        if (sent) _streamStartedAtMs = Environment.TickCount64;
        if (!sent && !ReferenceEquals(_store, store)) return;
        if (!sent && !store.IsStreaming)
        {
            // The store rejected the send (switched session / still submitting): restore the text
            // if the composer is still empty AND we are still on the same session, so a message
            // composed for session A never lands in session B's composer or draft.
            if (store.ActiveSessionId == sendSession && string.IsNullOrEmpty(ComposerBox.Text))
            {
                _suppressDraftSync = true;
                ComposerBox.Text = text;
                _suppressDraftSync = false;
                store.SetDraftText(text);
            }
            ShowTransientStatus("消息未发送，请重试");
        }
    }

    private void CompactButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store != null) AppLogger.RunSafe(() => _store.CompactAsync(), "bot");
    }

    private void ReloadButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store != null && !string.IsNullOrEmpty(_store.ActiveSessionId))
        {
            // Same-session reload does not change ActiveSessionId, so reset scroll state explicitly:
            // it opens at the tail like a fresh selection instead of keeping a stale top position.
            _stickToBottom = true;
            _userScrollInFlight = false;
            _suppressTopLoad = false;
            _lastScrolledLength = -1;
            UpdateScrollChrome();
            AppLogger.RunSafe(() => _store.SelectSessionAsync(_store.ActiveSessionId!), "bot");
        }
    }

    // MARK: - Session export (markdown / plain text / json)

    private void ExportMarkdownItem_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(() => ExportSessionAsync(SessionExportFormat.Markdown), "export");

    private void ExportPlainTextItem_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(() => ExportSessionAsync(SessionExportFormat.PlainText), "export");

    private void ExportJsonItem_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(() => ExportSessionAsync(SessionExportFormat.Json), "export");

    /// <summary>
    /// Exports the loaded message window through <see cref="SessionExporter"/> (strips thinking /
    /// tool / protocol blocks and sanitises paths and credentials) and writes it to a user-picked
    /// file. Failures always use fixed copy — never the server's error text.
    /// </summary>
    private async Task ExportSessionAsync(SessionExportFormat format)
    {
        var store = _store;
        if (store == null || _hostWindow == null) return;
        var messages = store.GetMessagesSnapshot();
        if (messages.Count == 0)
        {
            ShowTransientStatus("当前会话没有可导出的消息");
            return;
        }
        var title = SessionTitle.Text ?? "";
        var options = new SessionExportOptions
        {
            Title = title,
            // Only the loaded window is exported: unloaded older history makes the file Partial.
            Completeness = store.HasMoreHistory ? ExportCompleteness.Partial : ExportCompleteness.Complete,
        };
        var content = format switch
        {
            SessionExportFormat.PlainText => SessionExporter.ToPlainText(messages, options),
            SessionExportFormat.Json => SessionExporter.ToJson(messages, SessionJsonMode.Full, options),
            _ => SessionExporter.ToMarkdown(messages, options),
        };
        var picker = new FileSavePicker
        {
            SuggestedStartLocation = PickerLocationId.DocumentsLibrary,
            SuggestedFileName = Path.GetFileNameWithoutExtension(SessionExporter.Filename(title, format)),
        };
        picker.FileTypeChoices.Add("法穿导出", new List<string> { "." + SessionExporter.FileExtension(format) });
        StorageFile? file;
        try
        {
            WinRT.Interop.InitializeWithWindow.Initialize(picker, WinRT.Interop.WindowNative.GetWindowHandle(_hostWindow));
            file = await picker.PickSaveFileAsync();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("export", $"Save picker failed: {ex.GetType().Name}");
            ShowTransientStatus("无法打开保存对话框，请重试");
            return;
        }
        if (file == null) return;
        try
        {
            await FileIO.WriteTextAsync(file, content, UnicodeEncoding.Utf8);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("export", $"Export write failed: {ex.GetType().Name}");
            ShowTransientStatus("导出失败，请重试");
            return;
        }
        ShowTransientStatus($"已导出：{file.Name}");
    }

    // MARK: - Turn outline overlay

    private void TurnOutlineButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store == null) return;
        var items = TurnOutline.Build(_store.GetMessagesSnapshot());
        if (items.Count == 0) return;
        var flyout = new MenuFlyout();
        foreach (var item in items)
        {
            var segments = new List<string> { $"第 {item.Turn} 轮" };
            if (item.Preview.Length > 0) segments.Add(item.Preview);
            if (item.Agents.Count > 0) segments.Add(string.Join("/", item.Agents));
            if (TurnOutline.ClockText(item.At) is { Length: > 0 } clock) segments.Add(clock);
            var entry = new MenuFlyoutItem { Text = string.Join(" · ", segments) };
            var promptId = item.PromptId;
            entry.Click += (_, _) => ScrollToTurn(promptId);
            flyout.Items.Add(entry);
        }
        flyout.ShowAt(TurnOutlineButton);
    }

    /// <summary>Jumps to the user row that opened a turn (same geometry helpers as the search bar).</summary>
    private void ScrollToTurn(string promptId)
    {
        var entry = FindRowForMessage(promptId);
        if (entry == null) return;
        MessageScroller.UpdateLayout();
        if (!TryGetRowTop(entry.Frame, out var top)) return;
        _stickToBottom = false;
        _userScrollInFlight = false;
        _suppressTopLoad = false; // jumping inside the loaded window, not reaching for history
        UpdateScrollChrome();
        ProgrammaticScrollTo(Math.Max(0, top - MessagePanel.Padding.Top));
    }

    // MARK: - Global approval mode pill

    private void ApprovalModeButton_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(ToggleApprovalModeAsync, "approval");

    private async Task ToggleApprovalModeAsync()
    {
        var store = _store;
        if (store == null) return;
        // Re-read the server's mode first: the pill only shows the last known value (the safe
        // default Ask before any load), so flipping blindly could re-send the current mode.
        await store.LoadApprovalModeAsync();
        if (!ReferenceEquals(_store, store)) return;
        var next = store.GlobalApprovalMode == GlobalApprovalMode.AllowAll
            ? GlobalApprovalMode.Ask
            : GlobalApprovalMode.AllowAll;
        var saved = await store.SetApprovalModeAsync(next);
        if (!ReferenceEquals(_store, store)) return;
        if (!saved)
        {
            ShowTransientStatus("审批模式切换失败，请重试");
            return;
        }
        ShowTransientStatus(next == GlobalApprovalMode.AllowAll ? "已开启免审批" : "已恢复逐项审批");
    }

    // MARK: - Queue (follow-up / clear queue)

    private void ClearQueueButton_Click(object sender, RoutedEventArgs e) =>
        AppLogger.RunSafe(ClearQueuedMessagesAsync, "bot");

    private async Task ClearQueuedMessagesAsync()
    {
        var store = _store;
        if (store == null) return;
        var receipt = await store.ClearQueueAsync();
        if (!ReferenceEquals(_store, store)) return;
        ShowTransientStatus(receipt?.Success == true ? "已撤回排队消息" : "没有可撤回的排队消息");
    }

    /// <summary>Ctrl+Shift+Enter: queue a follow-up instead of steering into the running turn.</summary>
    private async Task SendFollowUpFromComposerAsync()
    {
        var store = _store;
        if (store == null || _composerIme.IsComposing) return;
        var text = ComposerBox.Text;
        if (string.IsNullOrWhiteSpace(text)) return;
        if (!store.IsStreaming)
        {
            // Nothing is running: a follow-up is just a normal new turn.
            await SendFromComposerAsync();
            return;
        }
        var session = store.ActiveSessionId;
        var (ok, _) = await store.FollowUpAsync(text);
        if (!ReferenceEquals(_store, store) || store.ActiveSessionId != session) return;
        if (!ok)
        {
            ShowTransientStatus("追问未送达，文字已保留，请重试");
            return;
        }
        _suppressDraftSync = true;
        ComposerBox.Text = "";
        _suppressDraftSync = false;
        store.SetDraftText("");
        ShowTransientStatus("已加入追问队列（本轮结束后执行）");
    }

    // MARK: - Device tool confirmation bar

    private void RenderDeviceTools()
    {
        if (_store == null) return;
        var pending = _store.GetPendingDeviceToolsSnapshot().FirstOrDefault(t => t.RequiresApproval);
        if (pending == null)
        {
            _pendingDeviceToolCallId = null;
            if (DeviceToolBar.IsOpen) DeviceToolBar.IsOpen = false;
            return;
        }
        if (_pendingDeviceToolCallId == pending.CallId && DeviceToolBar.IsOpen) return;
        _pendingDeviceToolCallId = pending.CallId;
        DeviceToolBar.Title = $"设备工具请求：{pending.ToolName}";
        DeviceToolNameText.Text = pending.ToolName;
        DeviceToolBar.IsOpen = true;
        ScreenReaderService.Announce($"设备工具 {pending.ToolName} 正在等待确认");
    }

    private void DeviceToolAllowButton_Click(object sender, RoutedEventArgs e) => RespondPendingDeviceTool("ok");

    private void DeviceToolDenyButton_Click(object sender, RoutedEventArgs e) => RespondPendingDeviceTool("denied");

    private void RespondPendingDeviceTool(string status)
    {
        var store = _store;
        var callId = _pendingDeviceToolCallId;
        if (store == null || string.IsNullOrEmpty(callId)) return;
        AppLogger.RunSafe(async () =>
        {
            var receipt = await store.RespondDeviceToolAsync(callId, status);
            if (!ReferenceEquals(_store, store)) return;
            if (receipt == null) ShowTransientStatus("设备工具回应未送达，请重试");
        }, "device");
    }

    // MARK: - Row context-menu callbacks

    /// <summary>Writes a payload that the Core helpers already stripped and sanitised.</summary>
    /// <param name="sensitive">
    /// A whole answer / summary: the host clipboard guard keeps it out of clipboard history and
    /// clears it shortly after. Ordinary copies pass <c>false</c>.
    /// </param>
    private bool CopyTextToClipboard(string text, bool sensitive = false)
    {
        if (string.IsNullOrEmpty(text))
        {
            ScreenReaderService.AnnounceError("没有可复制的正文");
            return false;
        }
        // MainWindow wires CopyTextProvider to the capture-protected clipboard (ClipboardGuard);
        // the plain Windows clipboard is only the fallback for views without a host.
        var copied = CopyTextProvider?.Invoke(text, sensitive) ?? MarkdownRenderer.CopyText(text);
        if (copied)
        {
            ScreenReaderService.Announce("已复制");
        }
        else
        {
            ScreenReaderService.AnnounceError("复制失败，请重试");
        }
        return copied;
    }

    /// <summary>
    /// Retrieves a message back into the composer. A user bubble returns its own question, an
    /// assistant row returns its plain-text body; hidden blocks and protocol markers are stripped
    /// by Core. A non-empty composer (or pending attachments) is never overwritten.
    /// </summary>
    private void RetrieveDraftIntoComposer(CopilotMessage message)
    {
        var text = message.Role == MessageRole.User
            ? MessageContentActions.CopyText(message, markdown: false)
            : MessageContentActions.RetrieveDraft(message)?.InsertionText ?? "";
        var plan = MessageContentActions.PlanInsertToDraft(
            ComposerBox.Text, (_store?.GetAttachmentsSnapshot().Count ?? 0) > 0, text);
        if (plan.IsBlocked)
        {
            ShowTransientStatus(plan.Reason ?? MessageContentActions.DraftOccupiedReason);
            return;
        }
        _suppressDraftSync = true;
        ComposerBox.Text = plan.Text;
        _suppressDraftSync = false;
        _store?.SetDraftText(plan.Text);
        ComposerBox.Focus(FocusState.Programmatic);
        ShowTransientStatus("已取回到输入框");
    }

    private void DismissError_Click(InfoBar sender, object args) => DismissError();

    private void ErrorActionButton_Click(object sender, RoutedEventArgs e)
    {
        var tag = ErrorActionButton.Tag as string;
        if (tag == "compact")
        {
            if (_store == null || _store.IsCompacting) return;
            var store = _store;
            var compactSession = store.ActiveSessionId;
            AppLogger.RunSafe(async () =>
            {
                var ok = await store.CompactAsync();
                if (!ReferenceEquals(_store, store) || store.ActiveSessionId != compactSession) return;
                if (ok)
                {
                    store.DismissError();
                    ShowTransientStatus("已压缩上下文，可重新发送");
                }
            }, "bot");
            return;
        }
        if (tag == "settings")
        {
            SettingsRequested?.Invoke();
            return;
        }
        if (tag == "reload")
        {
            DismissError();
            if (_store != null && !string.IsNullOrEmpty(_store.ActiveSessionId))
            {
                AppLogger.RunSafe(() => _store.SelectSessionAsync(_store.ActiveSessionId!), "bot");
            }
            return;
        }
        try
        {
            Directory.CreateDirectory(AppLogger.LogDirectory);
            Process.Start(new ProcessStartInfo
            {
                FileName = AppLogger.LogDirectory,
                UseShellExecute = true,
            });
        }
        catch (Exception ex)
        {
            AppLogger.Warn("bot", $"Failed to open log directory: {ex.GetType().Name}");
        }
    }

    private void RenderStatus()
    {
        if (_store == null) return;
        StatusLabel.Text = _store.IsUploadingAttachment
            ? "正在上传附件…"
            : _store.IsLoadingHistory
                ? "加载中…"
                : _store.IsCompacting
                    ? "正在压缩上下文…"
                    : _transientStatus;

        // Persistent re-entry for deferred approvals/questions: the 3s transient notice vanishes, so a
        // visible status-row button keeps them reachable without relying on toast or session switch.
        // Only take the (locked, copying) store snapshots when something is actually deferred;
        // the common no-deferred case stays allocation-free.
        var pendingApprovals = _approvalDismissed.Count > 0
            ? _store.GetApprovalsSnapshot().Count(a => _approvalDismissed.Contains(a.ApprovalId))
            : 0;
        var pendingQuestions = _questionDismissed.Count > 0
            ? _store.GetQuestionsSnapshot().Count(q => _questionDismissed.Contains(q.QuestionId))
            : 0;
        var deferredCount = pendingApprovals + pendingQuestions;
        if (deferredCount > 0)
        {
            PendingEntryButton.Content = pendingApprovals > 0 && pendingQuestions > 0
                ? $"待处理（{deferredCount}）"
                : pendingApprovals > 0 ? $"待审批（{pendingApprovals}）" : $"待回答（{pendingQuestions}）";
            AutomationProperties.SetName(PendingEntryButton, $"有 {deferredCount} 项已稍后处理，重新打开");
            AutomationProperties.SetHelpText(PendingEntryButton, "按 Enter 或空格重新打开已稍后处理的审批或问题");
            PendingEntryButton.Visibility = Visibility.Visible;
        }
        else
        {
            PendingEntryButton.Visibility = Visibility.Collapsed;
        }

        var used = _store.ContextUsedTokens;
        var total = _store.ContextTotalTokens;
        var draftTokens = TokenEstimate.ApproximateTokens(ComposerBox.Text);
        var serverPercent = _store.Stats?.ContextPercent;
        // When the server reports a percentage, use it for both the text and the level so the color
        // can never disagree with the number shown.
        var level = serverPercent is { } sp && used != null && total != null
            ? ContextBudget.ClassifyPercent(sp)
            : ContextBudget.Classify(used, total, draftTokens);
        ContextLabel.Text = ContextBudget.Format(used, total, draftTokens, serverPercent);
        if (level != ContextLevel.None && _theme != null)
        {
            ContextLabel.Foreground = _theme.Brush(level switch
            {
                ContextLevel.Danger => "FachuanRedFg",
                ContextLevel.Warning => "FachuanYellowFg",
                _ => "FachuanMutedForeground",
            });
        }

        var err = _store.LastError ?? "";
        var wasOpen = ErrorBanner.IsOpen;
        ErrorBanner.Message = err;
        ErrorBanner.IsOpen = err.Length > 0;
        if (err != _lastAnnouncedError)
        {
            _lastAnnouncedError = err;
            // WASDK 1.7 InfoBar itself raises InfoBarOpened notification when IsOpen flips
            // false→true and its peer exists; announcing again would double-speak the error.
            var infoBarWillAnnounce = !wasOpen
                && Microsoft.UI.Xaml.Automation.Peers.FrameworkElementAutomationPeer.FromElement(ErrorBanner) != null;
            if (err.Length > 0 && !infoBarWillAnnounce)
            {
                ScreenReaderService.AnnounceError($"出错了：{err}");
            }
        }

        var streaming = _store.IsStreaming;
        // Turn a dead-end banner into a one-click recovery path. Context-overflow errors map to
        // the existing compact action (never auto-compact/auto-retry); auth errors point at settings;
        // otherwise reload the transcript when a session is open and idle, else open the log folder.
        var errInfo = err.Length > 0 ? ErrorClassifier.Classify(err) : null;
        if (err.Length > 0 && errInfo!.Category == ErrorCategory.ContextOverflow
            && !streaming && !_store.IsCompacting && !string.IsNullOrEmpty(_store.ActiveSessionId))
        {
            ErrorActionButton.Content = "压缩上下文";
            ErrorActionButton.Tag = "compact";
            AutomationProperties.SetName(ErrorActionButton, "压缩当前会话上下文");
            ErrorActionButton.Visibility = Visibility.Visible;
        }
        else if (err.Length > 0 && errInfo!.Category == ErrorCategory.Auth && !streaming)
        {
            ErrorActionButton.Content = "打开设置";
            ErrorActionButton.Tag = "settings";
            AutomationProperties.SetName(ErrorActionButton, "打开设置");
            ErrorActionButton.Visibility = Visibility.Visible;
        }
        else if (err.Length > 0 && !streaming && !_store.IsCompacting && !string.IsNullOrEmpty(_store.ActiveSessionId))
        {
            ErrorActionButton.Content = "重新加载";
            ErrorActionButton.Tag = "reload";
            AutomationProperties.SetName(ErrorActionButton, "重新加载当前会话");
            ErrorActionButton.Visibility = Visibility.Visible;
        }
        else if (err.Length > 0 && !_store.IsCompacting)
        {
            ErrorActionButton.Content = "打开日志";
            ErrorActionButton.Tag = "logs";
            AutomationProperties.SetName(ErrorActionButton, "打开日志目录");
            ErrorActionButton.Visibility = Visibility.Visible;
        }
        else
        {
            ErrorActionButton.Visibility = Visibility.Collapsed;
        }
        SendButton.Content = streaming ? "停止" : "发送";
        // Streaming must keep the button enabled (it becomes "停止"); otherwise disable while an
        // upload/compaction is in flight so Send is not a misleading dead click.
        SendButton.IsEnabled = streaming || (!_store.IsUploadingAttachment && !_store.IsCompacting);
        AutomationProperties.SetName(SendButton, streaming ? "停止生成" : "发送消息");
        // While streaming Ctrl+Enter queues a steer message instead of stopping: don't advertise
        // the chord on the stop button.
        AutomationProperties.SetAcceleratorKey(SendButton, streaming ? "" : "Ctrl+Enter");
        ToolTipService.SetToolTip(SendButton, streaming ? "停止生成" : "发送（Ctrl+Enter）");
        AgentDropDown.IsEnabled = !streaming;
        ModelDropDown.IsEnabled = !streaming;
        ThinkingDropDown.IsEnabled = !streaming;
        AttachButton.IsEnabled = !streaming && !_store.IsUploadingAttachment;
        CompactButton.IsEnabled = !streaming && !_store.IsCompacting && !string.IsNullOrEmpty(_store.ActiveSessionId);
        // Nothing loaded (new/empty session) means nothing to export; _turnCount mirrors that.
        ExportButton.IsEnabled = _turnCount > 0;

        // Global approval mode pill: the server enforces allow_all, so this only reflects state.
        var allowAll = _store.GlobalApprovalMode == GlobalApprovalMode.AllowAll;
        var pillText = allowAll ? "免审批" : "需审批";
        if (ApprovalModeText.Text != pillText) ApprovalModeText.Text = pillText;
        ToolTipService.SetToolTip(ApprovalModeButton, _store.CriticalProtected
            ? $"全局审批模式：{pillText}（critical 风险仍二次确认）"
            : $"全局审批模式：{pillText}");
        AutomationProperties.SetName(ApprovalModeButton,
            allowAll ? "免审批模式，点击切换为需审批" : "需审批模式，点击切换为免审批");
        // A running turn may have steer / follow-up messages queued behind it.
        ClearQueueButton.Visibility = streaming ? Visibility.Visible : Visibility.Collapsed;
        RenderTurnStats();
    }

    /// <summary>
    /// Turn usage line (turn usage buckets formatted with the Core formatters). Called from
    /// RenderStatus and from the 30Hz stream patch: it only reads two store fields and assigns a
    /// single TextBlock when the text changed.
    /// </summary>
    private void RenderTurnStats()
    {
        if (_store == null) return;
        var usage = _store.TurnUsage;
        var total = usage.Output + usage.Input;
        var parts = new List<string>();
        if (total > 0) parts.Add($"本轮 {TurnStatsFormatting.FormatTokenCount(total)} tok");
        if (_store.IsStreaming && usage.Output > 0 && _streamStartedAtMs > 0)
        {
            var elapsed = Environment.TickCount64 - _streamStartedAtMs;
            var rate = TurnStatsFormatting.LaneUsageSpeed((int)usage.Output, elapsed);
            if (rate is > 0) parts.Add($"{TurnStatsFormatting.FormatSpeed(rate.Value)} tok/s");
        }
        var text = string.Join(" · ", parts);
        if (TurnStatsLabel.Text != text) TurnStatsLabel.Text = text;
    }

    private void PendingEntryButton_Click(object sender, RoutedEventArgs e) => ReopenPendingDialogs();

    private void ShowTransientStatus(string message)
    {
        _transientStatus = message;
        RenderStatus();
        ScreenReaderService.Announce(message);
        // Wire the tick once (OnTick appends a handler; rewiring per call would accumulate).
        _transientTimerMessage = message;
        if (_transientTimer == null)
        {
            _transientTimer = DispatcherQueue.CreateTimer();
            _transientTimer.IsRepeating = false;
            _transientTimer.OnTick(_ =>
            {
                if (_transientStatus == _transientTimerMessage)
                {
                    _transientStatus = "";
                    RenderStatus();
                }
            });
        }
        _transientTimer.Interval = TimeSpan.FromSeconds(3);
        _transientTimer.Stop();
        _transientTimer.Start();
    }

    // MARK: - Serialized Dialogs (Citation / Approval / Question)

    private async Task ShowCitationDialogAsync(Citation c)
    {
        if (_dialogs == null || _theme == null) return;
        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(new TextBlock
        {
            Text = $"{CitationView.KindLabel(c.Kind)} · {CitationView.DisplayName(c)}",
            FontWeight = FontWeights.SemiBold,
            TextWrapping = TextWrapping.Wrap,
        });
        panel.Children.Add(new TextBlock
        {
            Text = CitationView.LocationNote(c.Page, c.Clause, c.Kind),
            FontSize = 12,
            Foreground = _theme.Brush("FachuanMutedForeground"),
        });
        if (!string.IsNullOrEmpty(c.Text))
        {
            panel.Children.Add(new Border
            {
                Background = _theme.Brush("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(10, 8, 10, 8),
                Child = new TextBlock
                {
                    Text = c.Text,
                    FontSize = 12,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    // No MaxHeight here: at 225% text scaling a fixed height clips the quote; the
                    // dialog's outer ScrollViewer (MaxHeight=360) already bounds the dialog.
                },
            });
        }
        var dialog = new ContentDialog
        {
            Title = $"来源 K{c.CiteNo}",
            Content = new ScrollViewer { Content = panel, MaxHeight = 360 },
            CloseButtonText = "关闭",
        };
        await _dialogs.ShowAsync(dialog, focusFallback: FocusComposerIfVisible);
    }

    private void FocusComposerIfVisible()
    {
        if (Visibility == Visibility.Visible && IsLoaded)
        {
            ComposerBox.Focus(FocusState.Programmatic);
        }
    }

    /// <summary>Re-opens a deferred approval/question dialog (e.g. after clicking its toast).</summary>
    public void ReopenPendingDialogs()
    {
        _approvalDismissed.Clear();
        _questionDismissed.Clear();
        RenderApprovals();
        RenderQuestions();
        RenderStatus();
    }

    private void RenderApprovals()
    {
        if (_store == null || _approvalDialogOpen) return;
        var pending = _store.GetApprovalsSnapshot();
        if (pending.Count == 0)
        {
            _approvalDismissed.Clear();
            return;
        }
        // Drop ids that no longer exist; every still-pending deferred id stays suppressed so two
        // deferred approvals do not reopen each other.
        _approvalDismissed.RemoveWhere(id => pending.All(a => a.ApprovalId != id));
        var next = pending.FirstOrDefault(a => !_approvalDismissed.Contains(a.ApprovalId));
        if (next == null) return;
        ScreenReaderService.Announce($"工具 {next.ToolName} 正在等待确认");
        AppLogger.RunSafe(() => ShowApprovalDialogAsync(next), "approval");
    }

    private async Task ShowApprovalDialogAsync(PendingApproval approval)
    {
        var store = _store;
        if (store == null || _dialogs == null || _theme == null) return;
        _approvalDialogOpen = true;
        try
        {
            var argsText = ToolView.FormatArgs(approval.ToolArgs, 2000);
            var panel = new StackPanel { Spacing = 8 };
            panel.Children.Add(new TextBlock { Text = $"工具：{approval.ToolName}", FontWeight = FontWeights.SemiBold });
            if (!string.IsNullOrEmpty(approval.RiskLevel))
            {
                panel.Children.Add(new Border
                {
                    Background = _theme.Brush("FachuanYellowBg"),
                    CornerRadius = new CornerRadius(999),
                    Padding = new Thickness(8, 2, 8, 2),
                    HorizontalAlignment = HorizontalAlignment.Left,
                    Child = new TextBlock { Text = $"风险等级：{RiskLevelText(approval.RiskLevel)}", FontSize = 11, Foreground = _theme.Brush("FachuanYellowFg") },
                });
            }
            if (!string.IsNullOrEmpty(approval.Message))
            {
                panel.Children.Add(new TextBlock { Text = approval.Message, TextWrapping = TextWrapping.Wrap });
            }
            panel.Children.Add(new Border
            {
                Background = _theme.Brush("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = argsText,
                    FontFamily = _theme.MonoFont,
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    MaxHeight = 200,
                },
            });
            var reasonBox = new TextBox { PlaceholderText = "拒绝理由（可选）" };
            AutomationProperties.SetName(reasonBox, "拒绝理由（可选）");
            ImeDialogGuard.Attach(reasonBox);
            panel.Children.Add(reasonBox);

            var dialog = new ContentDialog
            {
                Title = "需要你的审批",
                Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
                PrimaryButtonText = approval.NeedsSecondConfirmation ? "同意（二次确认）" : "同意",
                SecondaryButtonText = "拒绝",
                CloseButtonText = "稍后处理",
                // Has a text box: never let Enter trigger the destructive/primary action by accident.
                // Close = the safe "稍后处理" path, so Enter never approves or rejects.
                DefaultButton = ContentDialogButton.Close,
            };
            var result = await _dialogs.ShowAsync(dialog, focusFallback: FocusComposerIfVisible);
            if (result == ContentDialogResult.None)
            {
                // Esc/close = defer, not reject: keep pending and suppress auto re-open of this id.
                _approvalDismissed.Add(approval.ApprovalId);
                ShowTransientStatus("审批已稍后处理，将在有新审批或切换会话时再次提示");
                return;
            }
            var approved = result == ContentDialogResult.Primary;
            // Store may have been swapped (logout/close) while the dialog was open.
            if (!ReferenceEquals(_store, store)) return;
            await store.ApproveAsync(approval.ApprovalId, approved, approved ? null : reasonBox.Text);
            // Only announce success when the store actually removed the pending approval; on API
            // failure the error banner announces the failure instead of a false success.
            if (!ReferenceEquals(_store, store)) return;
            if (store.GetApprovalsSnapshot().All(a => a.ApprovalId != approval.ApprovalId))
            {
                ScreenReaderService.Announce(approved ? "已同意工具调用" : "已拒绝工具调用");
            }
        }
        finally
        {
            _approvalDialogOpen = false;
            // Drain next queued approval if any arrived while dialog was open.
            RenderApprovals();
        }
    }

    private void RenderQuestions()
    {
        if (_store == null || _questionDialogOpen) return;
        var pending = _store.GetQuestionsSnapshot();
        if (pending.Count == 0)
        {
            _questionDismissed.Clear();
            return;
        }
        _questionDismissed.RemoveWhere(id => pending.All(q => q.QuestionId != id));
        var next = pending.FirstOrDefault(q => !_questionDismissed.Contains(q.QuestionId));
        if (next == null) return;
        ScreenReaderService.Announce($"有 {pending.Count} 个问题需要你回答");
        AppLogger.RunSafe(() => ShowQuestionDialogAsync(next), "question");
    }

    private async Task ShowQuestionDialogAsync(PendingQuestion pending)
    {
        var store = _store;
        if (store == null || _dialogs == null || _theme == null) return;
        _questionDialogOpen = true;
        try
        {
            var panel = new StackPanel { Spacing = 10 };
            var inputs = new List<(QuestionSpec Spec, RadioButtons? Radio, List<(CheckBox Box, string Label)>? Checks, TextBox? FreeText, TextBox? Comment)>();

            foreach (var spec in pending.Questions)
            {
                panel.Children.Add(new TextBlock
                {
                    Text = spec.Question,
                    TextWrapping = TextWrapping.Wrap,
                    FontWeight = FontWeights.SemiBold,
                });
                if (!string.IsNullOrEmpty(spec.Context))
                {
                    panel.Children.Add(new TextBlock
                    {
                        Text = spec.Context,
                        TextWrapping = TextWrapping.Wrap,
                        FontSize = 12,
                        Foreground = _theme.Brush("FachuanMutedForeground"),
                    });
                }

                RadioButtons? radio = null;
                List<(CheckBox Box, string Label)>? checks = null;
                if (spec.Options.Count > 0)
                {
                    if (spec.AllowMultiple)
                    {
                        checks = new List<(CheckBox, string)>();
                        var checkPanel = new StackPanel { Spacing = 4 };
                        foreach (var option in spec.Options)
                        {
                            var cb = new CheckBox { Content = OptionDisplay(option) };
                            checkPanel.Children.Add(cb);
                            checks.Add((cb, option.Label));
                        }
                        panel.Children.Add(checkPanel);
                    }
                    else
                    {
                        radio = new RadioButtons { MaxColumns = 1 };
                        AutomationProperties.SetName(radio, spec.Question);
                        foreach (var option in spec.Options)
                        {
                            radio.Items.Add(OptionDisplay(option));
                        }
                        panel.Children.Add(radio);
                    }
                }

                TextBox? free = null;
                if (spec.AllowFreeform)
                {
                    free = new TextBox { PlaceholderText = "自由文本回答" };
                    AutomationProperties.SetName(free, "自由文本回答");
                    ImeDialogGuard.Attach(free);
                    panel.Children.Add(free);
                }

                TextBox? comment = null;
                if (spec.AllowComment)
                {
                    comment = new TextBox { PlaceholderText = "补充说明（可选）" };
                    AutomationProperties.SetName(comment, "补充说明（可选）");
                    ImeDialogGuard.Attach(comment);
                    panel.Children.Add(comment);
                }

                inputs.Add((spec, radio, checks, free, comment));
            }

            var dialog = new ContentDialog
            {
                Title = "需要你回答",
                Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
                PrimaryButtonText = "提交",
                SecondaryButtonText = "跳过",
                CloseButtonText = "稍后处理",
                // Form dialog: Enter must not submit the whole questionnaire by accident.
                DefaultButton = ContentDialogButton.None,
            };
            var result = await _dialogs.ShowAsync(dialog, focusFallback: FocusComposerIfVisible);
            if (result == ContentDialogResult.None)
            {
                _questionDismissed.Add(pending.QuestionId);
                ShowTransientStatus("问题已稍后处理，将在有新问题或切换会话时再次提示");
                return;
            }

            var skipped = result == ContentDialogResult.Secondary;
            var answers = new List<QuestionAnswerItem>();
            if (!skipped)
            {
                foreach (var (spec, radio, checks, free, comment) in inputs)
                {
                    var item = new QuestionAnswerItem { Id = spec.Id };
                    if (checks != null)
                    {
                        foreach (var (box, label) in checks)
                        {
                            if (box.IsChecked == true) item.Selections.Add(label);
                        }
                    }
                    else if (radio?.SelectedItem is string selected)
                    {
                        var label = spec.Options.FirstOrDefault(o => OptionDisplay(o) == selected)?.Label ?? selected;
                        item.Selections.Add(label);
                    }
                    if (free != null && !string.IsNullOrWhiteSpace(free.Text)) item.Text = free.Text.Trim();
                    if (comment != null && !string.IsNullOrWhiteSpace(comment.Text)) item.Comment = comment.Text.Trim();
                    answers.Add(item);
                }
            }
            if (!ReferenceEquals(_store, store)) return;
            await store.AnswerAsync(pending.QuestionId, answers, skipped);
            if (!ReferenceEquals(_store, store)) return;
            if (store.GetQuestionsSnapshot().All(q => q.QuestionId != pending.QuestionId))
            {
                ScreenReaderService.Announce(skipped ? "已跳过问题" : "已提交回答");
            }
        }
        finally
        {
            _questionDialogOpen = false;
            RenderQuestions();
        }
    }

    private static string OptionDisplay(QuestionOption option) => QuestionText.OptionDisplay(option);

    private static string FormatSize(long bytes) => FileSize.Format(bytes);
}
