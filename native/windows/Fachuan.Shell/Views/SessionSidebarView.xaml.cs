using System.Collections.ObjectModel;
using System.ComponentModel;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Windows.UI.Text;

namespace Fachuan.Shell.Views;

/// <summary>
/// Bindable row ViewModel for virtualized ListView session items.
/// </summary>
public sealed class SessionRowVm : INotifyPropertyChanged
{
    public event PropertyChangedEventHandler? PropertyChanged;

    public string SessionId { get; }
    public AgentSession Session { get; private set; }

    private bool _isActive;

    /// <summary>Matched title span from SessionSearch (-1 when the title itself did not match).</summary>
    public int MatchStart { get; private set; } = -1;
    public int MatchLength { get; private set; }

    public SessionRowVm(AgentSession session, bool isActive, int matchStart = -1, int matchLength = 0)
    {
        SessionId = session.SessionId;
        Session = session;
        _isActive = isActive;
        MatchStart = matchStart;
        MatchLength = matchLength;
    }

    public string DisplayTitle => SessionText.DisplayTitle(Session.Title);
    public string TimeLabel => TimeText.ShortDate(Session.UpdatedAt);
    public bool IsRunning => Session.TaskState is "running" or "pending";
    public Visibility RunningVisibility => IsRunning ? Visibility.Visible : Visibility.Collapsed;
    public FontWeight TitleWeight => _isActive ? FontWeights.SemiBold : FontWeights.Normal;

    public string ScopeBadge => SessionText.ScopeBadge(Session.Origin, Session.ScopeName);

    public Visibility ScopeVisibility => string.IsNullOrEmpty(ScopeBadge) ? Visibility.Collapsed : Visibility.Visible;

    public void Update(AgentSession session, bool isActive, int matchStart = -1, int matchLength = 0)
    {
        // Raise only the changed properties so x:Bind OneWay updates do less work per row.
        MatchStart = matchStart;
        MatchLength = matchLength;
        var old = Session;
        var wasActive = _isActive;
        var titleChanged = old.Title != session.Title;
        var timeChanged = old.UpdatedAt != session.UpdatedAt;
        var runningChanged = (old.TaskState is "running" or "pending") != (session.TaskState is "running" or "pending");
        var scopeChanged = old.ScopeName != session.ScopeName || old.Origin != session.Origin;
        Session = session;
        _isActive = isActive;
        if (titleChanged)
        {
            Raise(nameof(DisplayTitle));
        }
        if (timeChanged)
        {
            Raise(nameof(TimeLabel));
        }
        if (runningChanged)
        {
            Raise(nameof(IsRunning));
            Raise(nameof(RunningVisibility));
        }
        if (scopeChanged)
        {
            Raise(nameof(ScopeBadge));
            Raise(nameof(ScopeVisibility));
        }
        if (wasActive != isActive)
        {
            Raise(nameof(TitleWeight));
        }

        void Raise(string name) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
    }
}

public sealed partial class SessionSidebarView : UserControl
{
    private readonly ObservableCollection<SessionRowVm> _items = new();
    private readonly MenuFlyout _rowMenu;
    private SessionRowVm? _menuTarget;
    private IReadOnlyList<AgentSession> _allSessions = Array.Empty<AgentSession>();
    private IReadOnlyList<ScopeOption> _scopeOptions = Array.Empty<ScopeOption>();
    private string? _activeSessionId;
    private string _searchQuery = "";
    private readonly ImeGuard _searchIme = new();
    private bool _syncingSelection;
    private bool _announcedFilteredEmpty;
    private ThemeService? _theme;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _searchDebounce;

    public event Action<string>? SessionSelected;
    public event Action<SessionScope>? NewSessionRequested;
    public event Action<AgentSession>? RenameRequested;
    public event Action<AgentSession>? DeleteRequested;
    public event Action? SettingsRequested;
    public event Action? LogoutRequested;

    public SessionSidebarView()
    {
        InitializeComponent();
        SessionList.ItemsSource = _items;
        _searchDebounce = DispatcherQueue.CreateTimer();
        _searchDebounce.Interval = TimeSpan.FromMilliseconds(50);
        _searchDebounce.IsRepeating = false;
        _searchDebounce.OnTick(_ => ApplyFilter());

        // Single shared context menu: one set of MenuFlyoutItems for every row, opened through
        // ContextRequested so mouse right-click, Shift+F10/Menu key and touch long-press all work.
        _rowMenu = new MenuFlyout();
        var rename = new MenuFlyoutItem { Text = "重命名…" };
        rename.KeyboardAccelerators.Add(new KeyboardAccelerator { Key = Windows.System.VirtualKey.F2 });
        rename.Click += (_, _) =>
        {
            if (_menuTarget != null) RenameRequested?.Invoke(_menuTarget.Session);
        };
        var delete = new MenuFlyoutItem { Text = "删除会话" };
        delete.KeyboardAccelerators.Add(new KeyboardAccelerator { Key = Windows.System.VirtualKey.Delete });
        delete.Click += (_, _) =>
        {
            if (_menuTarget != null) DeleteRequested?.Invoke(_menuTarget.Session);
        };
        _rowMenu.Items.Add(rename);
        _rowMenu.Items.Add(delete);
        SessionList.ContextRequested += SessionList_ContextRequested;
        SessionList.ContainerContentChanging += SessionList_ContainerContentChanging;
        ActualThemeChanged += (_, _) => RefreshRealizedHighlights();
        // MenuFlyoutItem accelerators only fire while the flyout is open; register F2/Delete on the
        // list so a focused row can be renamed/deleted directly from the keyboard.
        var renameAccel = new KeyboardAccelerator { Key = Windows.System.VirtualKey.F2, ScopeOwner = SessionList };
        renameAccel.Invoked += (_, args) =>
        {
            if (ResolveMenuTarget() is { } target)
            {
                args.Handled = true;
                RenameRequested?.Invoke(target.Session);
            }
        };
        var deleteAccel = new KeyboardAccelerator { Key = Windows.System.VirtualKey.Delete, ScopeOwner = SessionList };
        deleteAccel.Invoked += (_, args) =>
        {
            if (ResolveMenuTarget() is { } target)
            {
                args.Handled = true;
                DeleteRequested?.Invoke(target.Session);
            }
        };
        SessionList.KeyboardAccelerators.Add(renameAccel);
        SessionList.KeyboardAccelerators.Add(deleteAccel);
        _rowMenu.Closed += (_, _) => _menuTarget = null;
    }

    private SessionRowVm? ResolveMenuTarget()
    {
        var target = _menuTarget ?? SessionList.SelectedItem as SessionRowVm;
        _menuTarget = null;
        return target;
    }

    /// <summary>Wires theme access for search-hit highlighting and refreshes on contrast changes.</summary>
    public void Initialize(ThemeService theme)
    {
        _theme = theme;
        theme.SystemThemeChanged += RefreshRealizedHighlights;
    }

    public void SetUser(string name, string initial)
    {
        SidebarUserName.Text = name;
        SidebarAvatar.Text = initial;
    }

    /// <summary>
    /// Wipes every per-account sidebar field (sessions, active id, search box text/query, filtered-
    /// empty announce latch, user badge, scope menu) so the next account's first frame can never
    /// flash the previous account's session titles or search term (audit R1 T1). The set of
    /// cleared fields is defined by <see cref="SidebarResetPolicy.ResetForAccountSwitch"/> in Core
    /// and locked by SidebarResetPolicyTests.
    /// </summary>
    public void ResetForAccountSwitch()
    {
        var state = SidebarResetPolicy.ResetForAccountSwitch(new SessionSidebarState
        {
            Sessions = _allSessions,
            ActiveSessionId = _activeSessionId,
            SearchQuery = _searchQuery,
            SearchBoxText = SearchBox.Text ?? "",
            AnnouncedFilteredEmpty = _announcedFilteredEmpty,
            UserName = SidebarUserName.Text ?? "",
            UserInitial = SidebarAvatar.Text ?? "",
            ScopeOptions = _scopeOptions,
        });
        _searchDebounce?.Stop();
        _searchIme.Reset();
        // Assign the backing fields first so the TextChanged handler fired by clearing SearchBox
        // below sees the empty session list (never re-ranks the previous account's sessions).
        _scopeOptions = state.ScopeOptions;
        _allSessions = state.Sessions;
        _activeSessionId = state.ActiveSessionId;
        _searchQuery = state.SearchQuery;
        _announcedFilteredEmpty = state.AnnouncedFilteredEmpty;
        SetUser(state.UserName, state.UserInitial);
        UpdateScopeOptions(state.ScopeOptions);
        if ((SearchBox.Text ?? "").Length > 0) SearchBox.Text = state.SearchBoxText;
        ApplyFilter();
    }

    public void FocusSearch()
    {
        // Defer to Low so it lands after any sidebar-expand layout/animation pass, and verify the
        // box is actually loaded/visible before focusing (never focus a collapsed search box).
        if (!DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
            {
                if (!SearchBox.IsLoaded || SearchBox.Visibility != Visibility.Visible) return;
                SearchBox.Focus(FocusState.Programmatic);
                SearchBox.SelectAll();
            }))
        {
            SearchBox.Focus(FocusState.Programmatic);
            SearchBox.SelectAll();
        }
    }

    public void UpdateSessions(IReadOnlyList<AgentSession> sessions, string? activeSessionId)
    {
        _allSessions = sessions;
        _activeSessionId = activeSessionId;
        ApplyFilter();
    }

    public void UpdateScopeOptions(IReadOnlyList<ScopeOption> options)
    {
        _scopeOptions = options;
        if (options.Count == 0)
        {
            // Drop the previous account's flyout (case/contract names) instead of keeping it
            // reachable through the collapsed button.
            NewScopedButton.Flyout = null;
            NewScopedButton.Visibility = Visibility.Collapsed;
            return;
        }
        var menu = new MenuFlyout();
        var chatItem = new MenuFlyoutItem { Text = "通用对话" };
        chatItem.Click += (_, _) => NewSessionRequested?.Invoke(SessionScope.Chat());
        menu.Items.Add(chatItem);
        menu.Items.Add(new MenuFlyoutSeparator());

        var cases = options.Where(o => o.Kind == "case").Take(15).ToList();
        if (cases.Count > 0)
        {
            var caseSub = new MenuFlyoutSubItem { Text = "按案件新建…" };
            foreach (var c in cases)
            {
                if (!TryParseOptionId(c.Id, out var id)) continue;
                var item = new MenuFlyoutItem { Text = c.Name };
                var title = c.Name;
                item.Click += (_, _) => NewSessionRequested?.Invoke(new SessionScope
                {
                    Kind = ScopeKind.Case,
                    RefId = id,
                    Title = title,
                });
                caseSub.Items.Add(item);
            }
            if (caseSub.Items.Count > 0) menu.Items.Add(caseSub);
        }

        var contracts = options.Where(o => o.Kind == "contract").Take(15).ToList();
        if (contracts.Count > 0)
        {
            var contractSub = new MenuFlyoutSubItem { Text = "按合同新建…" };
            foreach (var c in contracts)
            {
                if (!TryParseOptionId(c.Id, out var id)) continue;
                var item = new MenuFlyoutItem { Text = c.Name };
                var title = c.Name;
                item.Click += (_, _) => NewSessionRequested?.Invoke(new SessionScope
                {
                    Kind = ScopeKind.Contract,
                    RefId = id,
                    Title = title,
                });
                contractSub.Items.Add(item);
            }
            if (contractSub.Items.Count > 0) menu.Items.Add(contractSub);
        }

        NewScopedButton.Flyout = menu;
        NewScopedButton.Visibility = Visibility.Visible;
    }

    private static bool TryParseOptionId(string rawId, out long id) =>
        SessionText.TryParseOptionId(rawId, out id);

    private void ApplyFilter()
    {
        // Remember whether keyboard focus was on a row so reconcile can restore it if the
        // container was recycled/moved (virtualized ListView loses focus when items shuffle).
        var focused = XamlRoot != null ? FocusManager.GetFocusedElement(XamlRoot) : null;
        var hadListFocus = IsFocusWithin(focused, SessionList);
        var focusedSessionId = hadListFocus && (focused as FrameworkElement)?.DataContext is SessionRowVm focusedVm
            ? focusedVm.SessionId
            : null;

        var query = _searchQuery;
        var hits = SessionSearch.Rank(_allSessions, query);
        var wanted = new List<RowWant>(hits.Count);
        foreach (var hit in hits) wanted.Add(new RowWant(hit.Session, hit.TitleMatchStart, hit.TitleMatchLength));

        // Collection edits below can make WinUI clear/move the selected container; guard the whole
        // reconcile (not just the SelectedItem assignment) so no spurious SessionSelected fires.
        _syncingSelection = true;
        try
        {
            // In-place reconcile (Remove/Move/Insert only, never Reset) so ListView UI
            // virtualization, scroll position and row VM instances survive; pure Core logic is
            // covered by SessionListSyncTests.
            SessionListSync.Apply(
                _items,
                wanted,
                vm => vm.SessionId,
                w => w.Session.SessionId,
                (existing, w) => existing.Update(w.Session, w.Session.SessionId == _activeSessionId, w.MatchStart, w.MatchLength),
                w => new SessionRowVm(w.Session, w.Session.SessionId == _activeSessionId, w.MatchStart, w.MatchLength));

            var selected = _items.FirstOrDefault(vm => vm.SessionId == _activeSessionId);
            if (!ReferenceEquals(SessionList.SelectedItem, selected))
            {
                SessionList.SelectedItem = selected;
            }
        }
        finally
        {
            _syncingSelection = false;
        }

        UpdateEmptyState();
        RefreshRealizedHighlights();

        if (hadListFocus && focusedSessionId != null)
        {
            var nowFocused = XamlRoot != null ? FocusManager.GetFocusedElement(XamlRoot) : null;
            var keep = _items.FirstOrDefault(vm => vm.SessionId == focusedSessionId);
            if (keep != null && !IsFocusWithin(nowFocused, SessionList))
            {
                try
                {
                    // ScrollIntoView realizes the container asynchronously; focus after layout (and
                    // re-check current focus in the deferred callback so we never steal a new focus).
                    SessionList.ScrollIntoView(keep);
                    SessionList.UpdateLayout();
                    if (SessionList.ContainerFromItem(keep) is Control container)
                    {
                        container.Focus(FocusState.Programmatic);
                    }
                    else
                    {
                        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
                        {
                            if (_items.Contains(keep)
                                && !IsFocusWithin(XamlRoot != null ? FocusManager.GetFocusedElement(XamlRoot) : null, SessionList)
                                && SessionList.ContainerFromItem(keep) is Control deferred)
                            {
                                deferred.Focus(FocusState.Programmatic);
                            }
                        });
                    }
                }
                catch (Exception)
                {
                }
            }
        }
    }

    private readonly record struct RowWant(AgentSession Session, int MatchStart, int MatchLength);

    private static bool IsFocusWithin(object? focused, DependencyObject ancestor)
    {
        for (var cur = focused as DependencyObject; cur != null; cur = VisualTreeHelper.GetParent(cur))
        {
            if (ReferenceEquals(cur, ancestor)) return true;
        }
        return false;
    }

    private void UpdateEmptyState()
    {
        var isEmpty = _items.Count == 0;
        EmptyHint.Visibility = isEmpty ? Visibility.Visible : Visibility.Collapsed;
        EmptyHint.Text = _searchQuery.Length > 0
            ? $"没有匹配“{_searchQuery}”的会话"
            : "暂无会话";

        // Announce only the rising edge of a filtered-empty state (typed query yields 0 results);
        // further keystrokes that stay empty stay silent, and recovering/clearing resets the latch.
        var filteredEmpty = _searchQuery.Length > 0 && isEmpty;
        if (!filteredEmpty)
        {
            _announcedFilteredEmpty = false;
            return;
        }
        if (_announcedFilteredEmpty) return;
        _announcedFilteredEmpty = true;
        ScreenReaderService.Announce(EmptyHint.Text);
    }

    // MARK: - Search-hit highlighting (realized containers only)

    private void SessionList_ContainerContentChanging(ListViewBase sender, ContainerContentChangingEventArgs args)
    {
        if (args.InRecycleQueue)
        {
            ApplyRowHighlight(args.ItemContainer, null);
            return;
        }
        if (args.Phase != 0 || args.Item is not SessionRowVm) return;
        // Explicit row name so Narrator reads one coherent label instead of concatenating the
        // DataTemplate's ProgressRing + title + scope badge + time TextBlocks.
        if (args.ItemContainer is DependencyObject container)
        {
            var vm = (SessionRowVm)args.Item;
            var parts = new List<string> { vm.DisplayTitle };
            if (!string.IsNullOrEmpty(vm.ScopeBadge)) parts.Add(vm.ScopeBadge!);
            if (vm.IsRunning) parts.Add("运行中");
            if (!string.IsNullOrEmpty(vm.TimeLabel)) parts.Add(vm.TimeLabel);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(container, string.Join("，", parts));
        }
        // Phase 1: run after the template's phase-0 text binding has applied the DisplayTitle.
        args.RegisterUpdateCallback(1, (_, e) =>
        {
            if (!e.InRecycleQueue && e.Item is SessionRowVm vm) ApplyRowHighlight(e.ItemContainer, vm);
        });
    }

    private void RefreshRealizedHighlights()
    {
        if (SessionList.ItemsPanelRoot is not Panel panel) return;
        foreach (var child in panel.Children)
        {
            if (child is ListViewItem { DataContext: SessionRowVm vm } container)
            {
                ApplyRowHighlight(container, vm);
            }
        }
    }

    private void ApplyRowHighlight(DependencyObject? container, SessionRowVm? vm)
    {
        ApplyHighlight(FindTitleText(container), vm?.MatchStart ?? -1, vm?.MatchLength ?? 0);
    }

    private static TextBlock? FindTitleText(DependencyObject? root)
    {
        if (root == null) return null;
        if (root is TextBlock tb && tb.Name == "TitleText") return tb;
        var count = VisualTreeHelper.GetChildrenCount(root);
        for (var i = 0; i < count; i++)
        {
            var found = FindTitleText(VisualTreeHelper.GetChild(root, i));
            if (found != null) return found;
        }
        return null;
    }

    private void ApplyHighlight(TextBlock? title, int start, int length)
    {
        if (title == null) return;
        var text = title.Text ?? "";
        if (_theme == null || start < 0 || length <= 0 || start >= text.Length)
        {
            title.TextHighlighters.Clear();
            return;
        }
        if (length > text.Length - start) length = text.Length - start;

        var highlighter = new TextHighlighter();
        if (_theme.IsHighContrast)
        {
            // YellowBg/Fg collapse to Window colors under high contrast; use accent text only.
            highlighter.Foreground = _theme.Brush("FachuanBlueFg");
        }
        else
        {
            highlighter.Background = _theme.Brush("FachuanYellowBg");
            highlighter.Foreground = _theme.Brush("FachuanYellowFg");
        }
        highlighter.Ranges.Add(new TextRange(start, length));
        title.TextHighlighters.Clear();
        title.TextHighlighters.Add(highlighter);
    }

    private static long NowMs => Environment.TickCount64;

    private void SearchBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        // IME composition fires TextChanged with intermediate pinyin; wait for the committed text.
        if (_searchIme.IsComposing) return;
        _searchQuery = (SearchBox.Text ?? "").Trim();
        ScheduleFilter();
    }

    private void SearchBox_TextCompositionStarted(object sender, TextCompositionStartedEventArgs e)
        => _searchIme.OnStarted();

    private void SearchBox_LostFocus(object sender, RoutedEventArgs e)
    {
        // Safety net: if IME composition is interrupted by focus loss the Ended event may never
        // fire; reset the flag and apply whatever text is committed so search never sticks.
        var wasComposing = _searchIme.IsComposing;
        _searchIme.OnLostFocus(NowMs);
        if (!wasComposing) return;
        _searchQuery = (SearchBox.Text ?? "").Trim();
        ScheduleFilter();
    }

    private void SearchBox_TextCompositionEnded(object sender, TextCompositionEndedEventArgs e)
    {
        _searchIme.OnEnded(NowMs);
        _searchQuery = (SearchBox.Text ?? "").Trim();
        ScheduleFilter();
    }

    /// <summary>Resets IME state before the window deactivates/hides (Ended may never arrive).</summary>
    public void ResetImeState() => _searchIme.Reset();

    private void ScheduleFilter()
    {
        // Debounce typing so fast input doesn't re-rank and reconcile the list on every keystroke;
        // empty/single-character queries apply immediately (clearing search must feel instant).
        if (_searchDebounce == null || _searchQuery.Length <= 1)
        {
            _searchDebounce?.Stop();
            ApplyFilter();
            return;
        }
        _searchDebounce.Stop();
        _searchDebounce.Start();
    }

    private void SearchBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        // Never steal Down/Up/Enter/Escape while the IME candidate window is composing, nor during
        // the 80ms trailing window after composition end (some IMEs deliver the confirming key late).
        var imeSensitive = e.Key is Windows.System.VirtualKey.Enter or Windows.System.VirtualKey.Escape
            or Windows.System.VirtualKey.Up or Windows.System.VirtualKey.Down or Windows.System.VirtualKey.Tab;
        if (_searchIme.ShouldIgnoreKey(NowMs, (int)e.Key, (int)e.OriginalKey, imeSensitive)) return;
        if (e.Key == Windows.System.VirtualKey.Escape)
        {
            if (SearchBox.Text.Length > 0)
            {
                SearchBox.Text = "";
            }
            else if (_items.Count > 0)
            {
                // Already empty: Escape hands keyboard focus back to the session list instead of
                // trapping it in the search box.
                _searchDebounce?.Stop();
                ApplyFilter();
                SessionList.Focus(FocusState.Programmatic);
            }
            e.Handled = true;
            return;
        }
        if (e.Key == Windows.System.VirtualKey.Enter)
        {
            // Commit the pending filter first so Enter acts on what the user sees, not a stale list.
            _searchDebounce?.Stop();
            ApplyFilter();
            var target = SessionList.SelectedItem as SessionRowVm ?? _items.FirstOrDefault();
            if (target != null)
            {
                if (ReferenceEquals(SessionList.SelectedItem, target))
                {
                    // Already selected: assigning would not raise SelectionChanged, so invoke once.
                    SessionSelected?.Invoke(target.SessionId);
                }
                else
                {
                    // Selecting a new row raises SelectionChanged (single SessionSelected).
                    SessionList.SelectedItem = target;
                }
            }
            e.Handled = true;
            return;
        }
        if (e.Key == Windows.System.VirtualKey.Down && _items.Count > 0)
        {
            _searchDebounce?.Stop();
            ApplyFilter();
            SessionList.Focus(FocusState.Programmatic);
            if (SessionList.SelectedIndex < 0) SessionList.SelectedIndex = 0;
            e.Handled = true;
        }
        else if (e.Key == Windows.System.VirtualKey.Up && _items.Count > 0)
        {
            _searchDebounce?.Stop();
            ApplyFilter();
            SessionList.Focus(FocusState.Programmatic);
            SessionList.SelectedIndex = _items.Count - 1;
            e.Handled = true;
        }
    }

    private void SessionList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        AppLogger.Breadcrumb("nav", "session_selected");
        // Guard programmatic selection from ApplyFilter so active-session sync never re-fires a switch.
        if (_syncingSelection) return;
        if (SessionList.SelectedItem is SessionRowVm vm && vm.SessionId != _activeSessionId)
        {
            SessionSelected?.Invoke(vm.SessionId);
        }
    }

    private void SessionList_ItemClick(object sender, ItemClickEventArgs e)
    {
        // Clicking the already-selected row does not raise SelectionChanged; keep the old
        // "click again to reload this session" path (CopilotStore.SelectSessionAsync same-session).
        if (e.ClickedItem is SessionRowVm vm
            && (vm.SessionId == _activeSessionId || ReferenceEquals(vm, SessionList.SelectedItem)))
        {
            // Clicking the already-selected row (active or after a failed switch) re-invokes.
            SessionSelected?.Invoke(vm.SessionId);
        }
    }

    private void SessionList_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        // Re-selecting the already-active row would not raise SelectionChanged; Enter re-opens it
        // explicitly (e.g. to reload a stuck session from the keyboard).
        if (e.Key != Windows.System.VirtualKey.Enter) return;
        if (SessionList.SelectedItem is SessionRowVm vm)
        {
            SessionSelected?.Invoke(vm.SessionId);
            e.Handled = true;
        }
    }

    private void SessionList_ContextRequested(UIElement sender, ContextRequestedEventArgs args)
    {
        var target = FindRowElement(args.OriginalSource as DependencyObject);
        if (target == null) return; // blank area: leave the event unhandled
        if (target.DataContext is not SessionRowVm vm) return;
        _menuTarget = vm;
        if (_rowMenu.IsOpen) _rowMenu.Hide();
        if (args.TryGetPosition(target, out var pt))
        {
            _rowMenu.ShowAt(target, pt);
        }
        else
        {
            _rowMenu.ShowAt(target);
        }
        args.Handled = true;
    }

    /// <summary>Walks up the visual tree until an element bound to a SessionRowVm is found.</summary>
    private static FrameworkElement? FindRowElement(DependencyObject? source)
    {
        var current = source;
        while (current != null)
        {
            if (current is FrameworkElement fe && fe.DataContext is SessionRowVm)
            {
                return fe;
            }
            current = VisualTreeHelper.GetParent(current);
        }
        return null;
    }

    private void NewChatButton_Click(object sender, RoutedEventArgs e) =>
        NewSessionRequested?.Invoke(SessionScope.Chat());

    private void SettingsButton_Click(object sender, RoutedEventArgs e) => SettingsRequested?.Invoke();

    private void LogoutButton_Click(object sender, RoutedEventArgs e) => LogoutRequested?.Invoke();

    private void SettingsButton_PointerEntered(object sender, PointerRoutedEventArgs e)
    {
        try { AnimatedIcon.SetState(SettingsAnimatedIcon, "PointerOver"); } catch (Exception) { }
    }

    private void SettingsButton_PointerExited(object sender, PointerRoutedEventArgs e)
    {
        try { AnimatedIcon.SetState(SettingsAnimatedIcon, "Normal"); } catch (Exception) { }
    }
}
