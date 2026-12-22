using System.Collections.ObjectModel;
using System.ComponentModel;
using Fachuan.Core;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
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

    public SessionRowVm(AgentSession session, bool isActive)
    {
        SessionId = session.SessionId;
        Session = session;
        _isActive = isActive;
    }

    public string DisplayTitle => string.IsNullOrEmpty(Session.Title) ? "未命名会话" : Session.Title;
    public string TimeLabel => TimeText.ShortDate(Session.UpdatedAt);
    public bool IsRunning => Session.TaskState is "running" or "pending";
    public Visibility RunningVisibility => IsRunning ? Visibility.Visible : Visibility.Collapsed;
    public FontWeight TitleWeight => _isActive ? FontWeights.SemiBold : FontWeights.Normal;

    public string ScopeBadge
    {
        get
        {
            if (string.IsNullOrEmpty(Session.ScopeName)) return "";
            var prefix = Session.Origin switch
            {
                "case" => "案件",
                "contract" => "合同",
                _ => "",
            };
            return string.IsNullOrEmpty(prefix) ? Session.ScopeName : $"{prefix} · {Session.ScopeName}";
        }
    }

    public Visibility ScopeVisibility => string.IsNullOrEmpty(ScopeBadge) ? Visibility.Collapsed : Visibility.Visible;

    public void Update(AgentSession session, bool isActive)
    {
        var changed = Session.Title != session.Title
            || Session.UpdatedAt != session.UpdatedAt
            || Session.TaskState != session.TaskState
            || Session.ScopeName != session.ScopeName
            || _isActive != isActive;
        Session = session;
        _isActive = isActive;
        if (changed)
        {
            PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(string.Empty));
        }
    }
}

public sealed partial class SessionSidebarView : UserControl
{
    private readonly ObservableCollection<SessionRowVm> _items = new();
    private readonly MenuFlyout _rowMenu;
    private SessionRowVm? _menuTarget;
    private IReadOnlyList<AgentSession> _allSessions = Array.Empty<AgentSession>();
    private string? _activeSessionId;
    private string _searchQuery = "";
    private bool _searchComposing;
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
        _searchDebounce.Interval = TimeSpan.FromMilliseconds(120);
        _searchDebounce.IsRepeating = false;
        _searchDebounce.Tick += (_, _) => ApplyFilter();

        // Single shared context menu: one set of MenuFlyoutItems for every row, opened through
        // ContextRequested so mouse right-click, Shift+F10/Menu key and touch long-press all work.
        _rowMenu = new MenuFlyout();
        var rename = new MenuFlyoutItem { Text = "重命名…" };
        rename.Click += (_, _) =>
        {
            if (_menuTarget != null) RenameRequested?.Invoke(_menuTarget.Session);
        };
        var delete = new MenuFlyoutItem { Text = "删除会话" };
        delete.Click += (_, _) =>
        {
            if (_menuTarget != null) DeleteRequested?.Invoke(_menuTarget.Session);
        };
        _rowMenu.Items.Add(rename);
        _rowMenu.Items.Add(delete);
        SessionList.ContextRequested += SessionList_ContextRequested;
    }

    public void SetUser(string name, string initial)
    {
        SidebarUserName.Text = name;
        SidebarAvatar.Text = initial;
    }

    public void FocusSearch()
    {
        SearchBox.Focus(FocusState.Programmatic);
        SearchBox.SelectAll();
    }

    public void UpdateSessions(IReadOnlyList<AgentSession> sessions, string? activeSessionId)
    {
        _allSessions = sessions;
        _activeSessionId = activeSessionId;
        ApplyFilter();
    }

    public void UpdateScopeOptions(IReadOnlyList<ScopeOption> options)
    {
        if (options.Count == 0)
        {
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

    private static bool TryParseOptionId(string rawId, out long id)
    {
        var colon = rawId.IndexOf(':');
        return long.TryParse(colon >= 0 ? rawId[(colon + 1)..] : rawId, out id);
    }

    private void ApplyFilter()
    {
        var query = _searchQuery;
        var hits = SessionSearch.Rank(_allSessions, query);
        var filtered = new List<AgentSession>(hits.Count);
        foreach (var hit in hits) filtered.Add(hit.Session);

        // In-place reconciliation to preserve ListView UI virtualization & scroll position.
        var existingById = _items.ToDictionary(vm => vm.SessionId, StringComparer.Ordinal);
        var desiredIds = filtered.Select(s => s.SessionId).ToHashSet(StringComparer.Ordinal);

        for (var i = _items.Count - 1; i >= 0; i--)
        {
            if (!desiredIds.Contains(_items[i].SessionId)) _items.RemoveAt(i);
        }

        for (var i = 0; i < filtered.Count; i++)
        {
            var session = filtered[i];
            var isActive = session.SessionId == _activeSessionId;
            if (existingById.TryGetValue(session.SessionId, out var vm))
            {
                vm.Update(session, isActive);
                var currentIdx = _items.IndexOf(vm);
                if (currentIdx >= 0 && currentIdx != i) _items.Move(currentIdx, i);
            }
            else
            {
                _items.Insert(i, new SessionRowVm(session, isActive));
            }
        }

        var selected = _items.FirstOrDefault(vm => vm.SessionId == _activeSessionId);
        if (!ReferenceEquals(SessionList.SelectedItem, selected))
        {
            SessionList.SelectedItem = selected;
        }

        UpdateEmptyState();
    }

    private void UpdateEmptyState()
    {
        var isEmpty = _items.Count == 0;
        EmptyHint.Visibility = isEmpty ? Visibility.Visible : Visibility.Collapsed;
        EmptyHint.Text = _searchQuery.Length > 0
            ? $"没有匹配“{_searchQuery}”的会话"
            : "暂无会话";
    }

    private void SearchBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        // IME composition fires TextChanged with intermediate pinyin; wait for the committed text.
        if (_searchComposing) return;
        _searchQuery = (SearchBox.Text ?? "").Trim();
        ScheduleFilter();
    }

    private void SearchBox_TextCompositionStarted(object sender, TextCompositionStartedEventArgs e)
        => _searchComposing = true;

    private void SearchBox_TextCompositionEnded(object sender, TextCompositionEndedEventArgs e)
    {
        _searchComposing = false;
        _searchQuery = (SearchBox.Text ?? "").Trim();
        ScheduleFilter();
    }

    private void ScheduleFilter()
    {
        // Debounce typing so fast input doesn't re-rank and reconcile the list on every keystroke.
        if (_searchDebounce == null)
        {
            ApplyFilter();
            return;
        }
        _searchDebounce.Stop();
        _searchDebounce.Start();
    }

    private void SearchBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == Windows.System.VirtualKey.Escape)
        {
            if (SearchBox.Text.Length > 0)
            {
                SearchBox.Text = "";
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
    }

    private void SessionList_ItemClick(object sender, ItemClickEventArgs e)
    {
        if (e.ClickedItem is SessionRowVm vm)
        {
            SessionSelected?.Invoke(vm.SessionId);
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
