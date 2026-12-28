using System.Text;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Windows.System;

namespace Fachuan.Shell.Views;

/// <summary>
/// Quick-ask panel (macOS <c>QuickAskPanelController</c>), hosted by a frameless window the host
/// creates: the panel owns no window lifecycle, so the host wires the global hotkey, the border /
/// size and Esc (Esc should call <see cref="Cancel"/> and hide the window).
///
/// The panel keeps its own minimal transcript instead of touching the main window's
/// <see cref="CopilotStore"/>: the host passes a streaming callback (usually
/// <c>(text, ct) =&gt; api.SendMessageAsync(quickSessionId, text, null, null, ct)</c>), and
/// <see cref="StreamAccumulator"/> folds the SSE frames so the visible answer text follows the exact
/// same delta/thinking/tool/done bookkeeping as the chat surface.
/// </summary>
public sealed class QuickAskPanel : UserControl
{
    private const string EmptyInputText = "请输入要问的内容。";
    private const string UnavailableText = "速问暂不可用，请稍后重试。";
    private const string FailedText = "回答失败，请稍后重试。";
    private const string StoppedText = "已停止。";
    private const string ThinkingText = "正在思考…";
    private const string IdleText = "输入问题后按回车或点发送；Esc 收起。";

    private readonly ThemeService _theme;
    private readonly TextBox _input;
    private readonly Button _send;
    private readonly TextBlock _output;
    private readonly TextBlock _status;
    private readonly ScrollViewer _scroll;
    private readonly StringBuilder _text = new();
    private CancellationTokenSource? _cts;
    private bool _streaming;

    public QuickAskPanel(ThemeService theme)
    {
        _theme = theme;

        _input = new TextBox { PlaceholderText = "问点什么…" };
        AutomationProperties.SetName(_input, "速问输入框");
        AutomationProperties.SetHelpText(_input, "回车发送，Esc 收起窗口");

        _send = new Button { Content = "发送", VerticalAlignment = VerticalAlignment.Center };
        AutomationProperties.SetName(_send, "发送速问");
        AutomationProperties.SetHelpText(_send, "发送当前问题；回答过程中按钮变为停止");

        _output = new TextBlock
        {
            Text = "",
            FontSize = 13,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        };
        AutomationProperties.SetName(_output, "速问回答");

        _status = new TextBlock { Text = IdleText, FontSize = 12, TextWrapping = TextWrapping.Wrap };
        _status.Foreground = theme.Brush("FachuanMutedForeground");
        AutomationProperties.SetName(_status, "速问状态");

        _scroll = new ScrollViewer
        {
            Content = _output,
            MaxHeight = 320,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        };

        var row = new Grid { ColumnSpacing = 8 };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.Children.Add(_input);
        Grid.SetColumn(_send, 1);
        row.Children.Add(_send);

        var root = new StackPanel { Spacing = 8, Padding = new Thickness(12), MinWidth = 360 };
        root.Children.Add(row);
        root.Children.Add(_status);
        root.Children.Add(_scroll);
        Content = root;

        theme.SystemThemeChanged += OnSystemThemeChanged;
        Unloaded += (_, _) => theme.SystemThemeChanged -= OnSystemThemeChanged;

        _send.Click += async (_, _) =>
        {
            if (_streaming)
            {
                Cancel();
                return;
            }
            await Submit(Sender);
        };
        _input.AddHandler(
            UIElement.KeyDownEvent,
            new KeyEventHandler((_, e) =>
            {
                if (e.Key != VirtualKey.Enter) return;
                e.Handled = true;
                if (!_streaming) _ = Submit(Sender);
            }),
            handledEventsToo: true);
    }

    /// <summary>
    /// Streaming source of the answer. The host builds it once (it owns the quick-ask session id and
    /// the api client); <see cref="Submit"/> also accepts it per call.
    /// </summary>
    public Func<string, CancellationToken, IAsyncEnumerable<SseFrame>>? Sender { get; set; }

    /// <summary>Focuses the question box so the host can call it right after showing the window.</summary>
    public void FocusInput() => _input.Focus(FocusState.Programmatic);

    /// <summary>
    /// Swaps the send button between 发送 and 停止 and flips the busy gate. The button stays enabled
    /// on purpose: disabling it drops keyboard/screen-reader focus mid-answer.
    /// </summary>
    public void SetStreaming(bool streaming)
    {
        _streaming = streaming;
        _send.Content = streaming ? "停止" : "发送";
        AutomationProperties.SetName(_send, streaming ? "停止速问" : "发送速问");
    }

    /// <summary>Appends raw text to the visible answer (for hosts that feed text themselves).</summary>
    public void AppendText(string chunk)
    {
        if (string.IsNullOrEmpty(chunk)) return;
        _text.Append(chunk);
        _output.Text = _text.ToString();
        ScrollToEnd();
    }

    /// <summary>Clears the answer text and status line for the next question.</summary>
    public void Reset()
    {
        _text.Clear();
        _output.Text = "";
        _status.Text = IdleText;
    }

    /// <summary>Stops the in-flight answer (Esc in the host, or the 停止 button).</summary>
    public void Cancel()
    {
        try
        {
            _cts?.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // The turn already finished and disposed its source.
        }
    }

    /// <summary>
    /// Sends the text currently in the box. A null <paramref name="sender"/> falls back to
    /// <see cref="Sender"/>; with neither, the panel reports "暂不可用" instead of throwing.
    /// </summary>
    public async Task Submit(Func<string, CancellationToken, IAsyncEnumerable<SseFrame>>? sender)
    {
        if (sender != null) Sender = sender;
        if (_streaming) return;
        var message = (_input.Text ?? "").Trim();
        if (message.Length == 0)
        {
            _status.Text = EmptyInputText;
            ScreenReaderService.AnnounceError("请输入要问的内容");
            return;
        }
        var source = Sender;
        if (source == null)
        {
            _status.Text = UnavailableText;
            ScreenReaderService.AnnounceError(UnavailableText);
            return;
        }

        Reset();
        _input.Text = "";
        SetStreaming(true);
        _status.Text = ThinkingText;
        ScreenReaderService.Announce("正在获取回答");

        _cts?.Dispose();
        _cts = new CancellationTokenSource();
        var ct = _cts.Token;
        // A throw-away transcript: StreamAccumulator folds deltas into the last streaming assistant
        // bubble, so the visible answer text is the same fold the chat surface uses.
        var bubble = new CopilotMessage { Id = Guid.NewGuid().ToString(), Role = MessageRole.Assistant, Streaming = true };
        var messages = new List<CopilotMessage>
        {
            new() { Id = Guid.NewGuid().ToString(), Role = MessageRole.User, Content = message },
            bubble,
        };
        var approvals = new List<PendingApproval>();
        var questions = new List<PendingQuestion>();
        try
        {
            await foreach (var frame in source(message, ct))
            {
                StreamAccumulator.Apply(frame.Event, messages, approvals, questions);
                var answer = bubble.Content;
                if (answer.Length == 0) continue;
                _text.Clear();
                _text.Append(answer);
                _output.Text = answer;
                ScrollToEnd();
            }
            _status.Text = _output.Text.Length == 0 ? FailedText : IdleText;
            if (_output.Text.Length == 0) ScreenReaderService.AnnounceError(FailedText);
            else ScreenReaderService.Announce("回答完成");
        }
        catch (OperationCanceledException)
        {
            _status.Text = StoppedText;
            ScreenReaderService.Announce("已停止");
        }
        catch (Exception ex)
        {
            AppLogger.Warn("quick-ask", $"stream failed: {ex.GetType().Name}");
            _status.Text = FailedText;
            ScreenReaderService.AnnounceError(FailedText);
        }
        finally
        {
            SetStreaming(false);
            FocusInput();
        }
    }

    private void ScrollToEnd()
    {
        // Clamped server-side: double.MaxValue always lands on the current bottom, and the layout
        // pass may not have measured the new text yet.
        _scroll.ChangeView(null, double.MaxValue, null, disableAnimation: true);
    }

    private void OnSystemThemeChanged()
    {
        try
        {
            _status.Foreground = _theme.Brush("FachuanMutedForeground");
            _output.Foreground = _theme.Brush("FachuanForeground");
        }
        catch (Exception)
        {
            // A closed window can raise the system theme event while it tears down.
        }
    }
}
