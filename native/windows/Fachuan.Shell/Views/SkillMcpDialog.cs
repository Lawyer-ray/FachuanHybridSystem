using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>
/// Skills drawer + MCP server management + account-wide approval mode, one dialog per macOS
/// <c>SkillDrawerSheet</c> / <c>McpServersSectionView</c> / <c>McpServerEditorSheet</c>.
///
/// Code-built (no XAML): the host only calls <see cref="ShowAsync"/>. Every mutation goes through
/// <see cref="ICopilotApi"/> and then fires <c>onChanged</c> so the caller can drop cached data.
/// Failure copy is fixed text — a server message is logged by type name only and never rendered
/// into the dialog body, because backend errors can echo tool payloads back to the screen.
/// </summary>
public static class SkillMcpDialog
{
    private const string SkillsLoadFailedText = "技能列表加载失败，请稍后重试。";
    private const string SkillToggleFailedText = "技能启停失败，请稍后重试。";
    private const string SkillCreateFailedText = "技能创建失败，请检查填写内容后重试。";
    private const string SkillDeleteFailedText = "技能删除失败，请稍后重试。";
    private const string SkillTitleRequiredText = "请先填写技能标题。";
    private const string McpLoadFailedText = "MCP 服务列表加载失败，请稍后重试。";
    private const string McpSaveFailedText = "MCP 服务保存失败，请检查填写内容后重试。";
    private const string McpToggleFailedText = "MCP 服务启停失败，请稍后重试。";
    private const string McpProbeFailedText = "探测失败，请检查地址与鉴权配置后重试。";
    private const string McpDeleteFailedText = "MCP 服务删除失败，请稍后重试。";
    private const string McpSlugRequiredText = "请填写英文服务名（小写字母、数字、- 或 _）。";
    private const string McpUrlRequiredText = "请填写服务地址。";
    private const string ApprovalLoadFailedText = "审批模式加载失败，请稍后重试。";
    private const string ApprovalSaveFailedText = "审批模式保存失败，请稍后重试。";
    private const string DeleteConfirmText = "再点一次确认删除";
    private const string ApprovalHintText = "无论哪种模式，critical 风险操作都会二次确认。";

    private const string DefaultMcpApprovalMode = "confirm_writes";

    private static readonly string[] Transports = { "streamable_http", "sse" };
    private static readonly string[] AuthTypes = { "none", "bearer", "header" };

    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        ICopilotApi api,
        Action? focusFallback = null,
        Func<Task>? onChanged = null)
    {
        // Code-built elements don't re-resolve {ThemeResource}; register a refresher per brush so
        // appearance switches and ActualThemeChanged repaint cards/text/icons consistently.
        var themeRefreshers = new List<Action>();
        void TrackMuted(TextBlock tb) => themeRefreshers.Add(() => tb.Foreground = theme.Brush("FachuanMutedForeground"));
        void TrackCard(Border border) => themeRefreshers.Add(() =>
        {
            border.Background = theme.Brush("FachuanCard");
            border.BorderBrush = theme.Brush("FachuanBorder");
        });
        void RefreshThemeBrushes()
        {
            foreach (var refresh in themeRefreshers) refresh();
        }

        TextBlock SectionHeader(string text)
        {
            var header = new TextBlock
            {
                Text = text,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 8, 0, 0),
            };
            AutomationProperties.SetHeadingLevel(header, AutomationHeadingLevel.Level2);
            TrackMuted(header);
            return header;
        }

        TextBlock Note(string text)
        {
            var note = new TextBlock { Text = text, FontSize = 12, TextWrapping = TextWrapping.Wrap };
            TrackMuted(note);
            return note;
        }

        Border Card(FrameworkElement content)
        {
            var border = new Border
            {
                Background = theme.Brush("FachuanCard"),
                BorderBrush = theme.Brush("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(12, 10, 12, 10),
                Child = content,
            };
            TrackCard(border);
            return border;
        }

        async Task NotifyChangedAsync()
        {
            if (onChanged == null) return;
            try
            {
                await onChanged();
            }
            catch (Exception ex)
            {
                AppLogger.Warn("skills", $"onChanged failed: {ex.GetType().Name}");
            }
        }

        // MARK: - Skills tab

        var skillStatus = Note("正在加载技能…");
        var skillList = new StackPanel { Spacing = 6 };
        var skills = new List<SkillOut>();

        var skillNameBox = new TextBox
        {
            Header = "命令名（可选，英文小写；留空由服务端生成）",
            PlaceholderText = "evidence-check",
        };
        AutomationProperties.SetName(skillNameBox, "技能命令名");
        var skillTitleBox = new TextBox { Header = "标题" };
        AutomationProperties.SetName(skillTitleBox, "技能标题");
        var skillDescBox = new TextBox { Header = "说明" };
        AutomationProperties.SetName(skillDescBox, "技能说明");
        var skillBodyBox = new TextBox
        {
            Header = "正文（Markdown）",
            AcceptsReturn = true,
            TextWrapping = TextWrapping.Wrap,
            MinHeight = 96,
        };
        AutomationProperties.SetName(skillBodyBox, "技能正文");
        var skillCreateSubmit = new Button { Content = "创建" };
        AutomationProperties.SetName(skillCreateSubmit, "创建技能");
        var skillCreateDismiss = new Button { Content = "取消" };
        AutomationProperties.SetName(skillCreateDismiss, "取消新建技能");
        var skillCreateForm = new StackPanel { Spacing = 6, Visibility = Visibility.Collapsed };
        skillCreateForm.Children.Add(skillNameBox);
        skillCreateForm.Children.Add(skillTitleBox);
        skillCreateForm.Children.Add(skillDescBox);
        skillCreateForm.Children.Add(skillBodyBox);
        var skillCreateButtons = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        skillCreateButtons.Children.Add(skillCreateSubmit);
        skillCreateButtons.Children.Add(skillCreateDismiss);
        skillCreateForm.Children.Add(skillCreateButtons);

        var skillNewButton = new Button { Content = "新建技能", HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(skillNewButton, "新建技能");
        AutomationProperties.SetHelpText(skillNewButton, "创建个人技能（作用域 lawyer）");

        void RenderSkills()
        {
            skillList.Children.Clear();
            if (skills.Count == 0)
            {
                skillList.Children.Add(Note("还没有技能。点「新建技能」创建个人技能。"));
                return;
            }
            foreach (var skill in skills) skillList.Children.Add(BuildSkillRow(skill));
        }

        Border BuildSkillRow(SkillOut skill)
        {
            var title = string.IsNullOrWhiteSpace(skill.Title) ? skill.Name : skill.Title;
            var head = new StackPanel { Spacing = 2 };
            head.Children.Add(new TextBlock
            {
                Text = title,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                TextWrapping = TextWrapping.Wrap,
            });
            var meta = string.IsNullOrWhiteSpace(skill.Description)
                ? $"{skill.Scope} · /{skill.Name}"
                : $"{skill.Scope} · /{skill.Name} · {skill.Description}";
            head.Children.Add(Note(meta));
            if (!skill.Effective && skill.ShadowedBy is { } shadow)
            {
                head.Children.Add(Note($"已被更上层同键技能覆盖（{shadow.Scope}）"));
            }

            var toggle = new ToggleSwitch
            {
                IsOn = skill.Enabled,
                OnContent = "启用",
                OffContent = "停用",
                MinWidth = 0,
                VerticalAlignment = VerticalAlignment.Center,
            };
            AutomationProperties.SetName(toggle, skill.Enabled ? $"停用技能 {title}" : $"启用技能 {title}");
            AutomationProperties.SetHelpText(toggle, skill.Enabled
                ? $"停用后 /{skill.Name} 不再参与对话"
                : $"启用技能 {title}");
            var busy = false;
            toggle.Toggled += async (_, _) =>
            {
                // A revert below re-raises Toggled; the flag keeps that from starting a second call.
                if (busy) return;
                busy = true;
                var want = toggle.IsOn;
                try
                {
                    var receipt = await api.ToggleSkillAsync(skill.Key, want);
                    skill.Enabled = receipt.Enabled;
                    if (toggle.IsOn != receipt.Enabled) toggle.IsOn = receipt.Enabled;
                    skillStatus.Text = receipt.Enabled ? $"已启用「{title}」" : $"已停用「{title}」";
                    ScreenReaderService.Announce(receipt.Enabled ? $"技能 {title} 已启用" : $"技能 {title} 已停用");
                    await NotifyChangedAsync();
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("skills", $"skill toggle failed: {ex.GetType().Name}");
                    if (toggle.IsOn != skill.Enabled) toggle.IsOn = skill.Enabled;
                    skillStatus.Text = SkillToggleFailedText;
                    ScreenReaderService.AnnounceError(SkillToggleFailedText);
                }
                finally
                {
                    busy = false;
                }
            };

            var actions = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 8,
                VerticalAlignment = VerticalAlignment.Center,
            };
            // Only personal skills are deletable (macOS allowsDelete = scope == "lawyer").
            if (skill.Scope == "lawyer")
            {
                var delete = new Button { Content = "删除", VerticalAlignment = VerticalAlignment.Center };
                WireTwoStepDelete(delete, "删除", $"删除技能 {title}", async () =>
                {
                    try
                    {
                        await api.DeleteSkillAsync(skill.Key);
                        skillStatus.Text = $"已删除「{title}」";
                        ScreenReaderService.Announce($"技能 {title} 已删除");
                        await LoadSkillsAsync();
                        await NotifyChangedAsync();
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("skills", $"skill delete failed: {ex.GetType().Name}");
                        skillStatus.Text = SkillDeleteFailedText;
                        ScreenReaderService.AnnounceError(SkillDeleteFailedText);
                    }
                });
                actions.Children.Add(delete);
            }
            actions.Children.Add(toggle);

            var body = new Grid { ColumnSpacing = 12 };
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            body.Children.Add(head);
            Grid.SetColumn(actions, 1);
            body.Children.Add(actions);
            return Card(body);
        }

        async Task LoadSkillsAsync()
        {
            skillStatus.Text = "正在加载技能…";
            try
            {
                var list = await api.FetchSkillsAsync();
                skills = list.Skills.ToList();
                RenderSkills();
                skillStatus.Text = skills.Count == 0 ? "" : $"共 {skills.Count} 个技能";
            }
            catch (Exception ex)
            {
                AppLogger.Warn("skills", $"skill list failed: {ex.GetType().Name}");
                skills = new List<SkillOut>();
                RenderSkills();
                skillStatus.Text = SkillsLoadFailedText;
                ScreenReaderService.AnnounceError(SkillsLoadFailedText);
            }
        }

        skillNewButton.Click += (_, _) =>
        {
            var open = skillCreateForm.Visibility != Visibility.Visible;
            skillCreateForm.Visibility = open ? Visibility.Visible : Visibility.Collapsed;
            if (open) skillTitleBox.Focus(FocusState.Programmatic);
        };
        skillCreateDismiss.Click += (_, _) =>
        {
            skillNameBox.Text = "";
            skillTitleBox.Text = "";
            skillDescBox.Text = "";
            skillBodyBox.Text = "";
            skillCreateForm.Visibility = Visibility.Collapsed;
            skillNewButton.Focus(FocusState.Programmatic);
        };
        skillCreateSubmit.Click += async (_, _) =>
        {
            var title = skillTitleBox.Text.Trim();
            if (title.Length == 0)
            {
                skillStatus.Text = SkillTitleRequiredText;
                ScreenReaderService.AnnounceError(SkillTitleRequiredText);
                return;
            }
            skillCreateSubmit.IsEnabled = false;
            try
            {
                var name = skillNameBox.Text.Trim();
                await api.CreateSkillAsync(new SkillCreateRequest
                {
                    Name = name.Length == 0 ? null : name,
                    Title = title,
                    Description = skillDescBox.Text.Trim(),
                    Body = skillBodyBox.Text,
                    Scope = "lawyer",
                });
                skillNameBox.Text = "";
                skillTitleBox.Text = "";
                skillDescBox.Text = "";
                skillBodyBox.Text = "";
                skillCreateForm.Visibility = Visibility.Collapsed;
                skillStatus.Text = $"已创建「{title}」";
                ScreenReaderService.Announce($"技能 {title} 已创建");
                await LoadSkillsAsync();
                await NotifyChangedAsync();
            }
            catch (Exception ex)
            {
                AppLogger.Warn("skills", $"skill create failed: {ex.GetType().Name}");
                skillStatus.Text = SkillCreateFailedText;
                ScreenReaderService.AnnounceError(SkillCreateFailedText);
            }
            finally
            {
                skillCreateSubmit.IsEnabled = true;
            }
        };

        var skillsPanel = new StackPanel { Spacing = 8 };
        skillsPanel.Children.Add(skillNewButton);
        skillsPanel.Children.Add(skillCreateForm);
        skillsPanel.Children.Add(skillStatus);
        skillsPanel.Children.Add(skillList);

        // MARK: - MCP tab

        var mcpStatus = Note("正在加载 MCP 服务…");
        var mcpList = new StackPanel { Spacing = 6 };
        var mcpServers = new McpServerListOut();

        var mcpNameBox = new TextBox { Header = "服务名（英文小写，创建后不可改）", PlaceholderText = "yuandian-search" };
        AutomationProperties.SetName(mcpNameBox, "MCP 服务名");
        var mcpTitleBox = new TextBox { Header = "标题" };
        AutomationProperties.SetName(mcpTitleBox, "MCP 服务标题");
        var mcpDescBox = new TextBox { Header = "说明" };
        AutomationProperties.SetName(mcpDescBox, "MCP 服务说明");
        var mcpUrlBox = new TextBox { Header = "地址（https://…）", PlaceholderText = "https://mcp.example.com/mcp" };
        AutomationProperties.SetName(mcpUrlBox, "MCP 服务地址");
        var mcpTransportBox = new ComboBox { Header = "传输方式", HorizontalAlignment = HorizontalAlignment.Stretch };
        foreach (var transport in Transports) mcpTransportBox.Items.Add(transport);
        mcpTransportBox.SelectedIndex = 0;
        AutomationProperties.SetName(mcpTransportBox, "MCP 传输方式");
        var mcpAuthBox = new ComboBox { Header = "鉴权方式", HorizontalAlignment = HorizontalAlignment.Stretch };
        foreach (var auth in AuthTypes) mcpAuthBox.Items.Add(auth);
        mcpAuthBox.SelectedIndex = 0;
        AutomationProperties.SetName(mcpAuthBox, "MCP 鉴权方式");
        var mcpAuthHeaderBox = new TextBox { Header = "鉴权请求头名（鉴权方式为 header 时必填）", PlaceholderText = "X-API-Key" };
        AutomationProperties.SetName(mcpAuthHeaderBox, "MCP 鉴权请求头名");
        var mcpSecretBox = new PasswordBox { Header = "密钥（编辑时留空表示不变）" };
        AutomationProperties.SetName(mcpSecretBox, "MCP 服务密钥");
        var mcpEnabledBox = new CheckBox { Content = "启用" };
        mcpEnabledBox.IsChecked = true;
        AutomationProperties.SetName(mcpEnabledBox, "启用 MCP 服务");
        var mcpLazyBox = new CheckBox { Content = "懒加载工具清单" };
        mcpLazyBox.IsChecked = true;
        AutomationProperties.SetName(mcpLazyBox, "懒加载 MCP 工具清单");
        var mcpSaveButton = new Button { Content = "保存" };
        AutomationProperties.SetName(mcpSaveButton, "保存 MCP 服务");
        var mcpDismissButton = new Button { Content = "取消" };
        AutomationProperties.SetName(mcpDismissButton, "取消编辑 MCP 服务");
        var mcpEditorHeading = Note("新建外部服务");
        AutomationProperties.SetHeadingLevel(mcpEditorHeading, AutomationHeadingLevel.Level3);
        var mcpEditor = new StackPanel { Spacing = 6, Visibility = Visibility.Collapsed };
        mcpEditor.Children.Add(mcpEditorHeading);
        mcpEditor.Children.Add(mcpNameBox);
        mcpEditor.Children.Add(mcpTitleBox);
        mcpEditor.Children.Add(mcpDescBox);
        mcpEditor.Children.Add(mcpTransportBox);
        mcpEditor.Children.Add(mcpUrlBox);
        mcpEditor.Children.Add(mcpAuthBox);
        mcpEditor.Children.Add(mcpAuthHeaderBox);
        mcpEditor.Children.Add(mcpSecretBox);
        mcpEditor.Children.Add(mcpEnabledBox);
        mcpEditor.Children.Add(mcpLazyBox);
        var mcpEditorButtons = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        mcpEditorButtons.Children.Add(mcpSaveButton);
        mcpEditorButtons.Children.Add(mcpDismissButton);
        mcpEditor.Children.Add(mcpEditorButtons);

        var mcpNewButton = new Button { Content = "新建外部服务", HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(mcpNewButton, "新建外部 MCP 服务");

        ExternalMcpServerOut? editingServer = null;

        void CloseMcpEditor()
        {
            editingServer = null;
            mcpNameBox.Text = "";
            mcpTitleBox.Text = "";
            mcpDescBox.Text = "";
            mcpUrlBox.Text = "";
            mcpAuthHeaderBox.Text = "";
            mcpSecretBox.Password = "";
            mcpTransportBox.SelectedIndex = 0;
            mcpAuthBox.SelectedIndex = 0;
            mcpEnabledBox.IsChecked = true;
            mcpLazyBox.IsChecked = true;
            mcpNameBox.IsEnabled = true;
            mcpEditor.Visibility = Visibility.Collapsed;
        }

        void OpenMcpEditor(ExternalMcpServerOut? server)
        {
            CloseMcpEditor();
            editingServer = server;
            mcpEditorHeading.Text = server == null ? "新建外部服务" : "编辑外部服务";
            if (server != null)
            {
                mcpNameBox.Text = server.Name;
                mcpNameBox.IsEnabled = false; // name is immutable after creation (no name field in McpServerUpdateIn)
                mcpTitleBox.Text = server.Title;
                mcpDescBox.Text = server.Description;
                mcpUrlBox.Text = server.Url;
                var transportIndex = Array.IndexOf(Transports, server.Transport);
                mcpTransportBox.SelectedIndex = transportIndex >= 0 ? transportIndex : 0;
                var authIndex = Array.IndexOf(AuthTypes, server.AuthType);
                mcpAuthBox.SelectedIndex = authIndex >= 0 ? authIndex : 0;
                mcpAuthHeaderBox.Text = server.AuthHeaderName;
                mcpEnabledBox.IsChecked = server.Enabled;
                mcpLazyBox.IsChecked = server.LazyLoad;
            }
            mcpEditor.Visibility = Visibility.Visible;
            mcpNameBox.Focus(FocusState.Programmatic);
        }

        void RenderMcpServers()
        {
            mcpList.Children.Clear();
            mcpList.Children.Add(SectionHeader($"内置服务（{mcpServers.BuiltinServers.Count}）"));
            if (mcpServers.BuiltinServers.Count == 0)
            {
                mcpList.Children.Add(Note("当前账号没有可用的内置服务。"));
            }
            foreach (var builtin in mcpServers.BuiltinServers)
            {
                var title = string.IsNullOrWhiteSpace(builtin.Title) ? builtin.Name : builtin.Title;
                var body = new StackPanel { Spacing = 2 };
                body.Children.Add(new TextBlock
                {
                    Text = title,
                    FontSize = 14,
                    FontWeight = FontWeights.SemiBold,
                    TextWrapping = TextWrapping.Wrap,
                });
                var text = string.IsNullOrWhiteSpace(builtin.Description)
                    ? $"{builtin.Id} · {builtin.Transport} · {(builtin.Enabled ? "已启用" : "未启用")}"
                    : $"{builtin.Id} · {builtin.Transport} · {(builtin.Enabled ? "已启用" : "未启用")} · {builtin.Description}";
                body.Children.Add(Note(text));
                mcpList.Children.Add(Card(body));
            }

            mcpList.Children.Add(SectionHeader($"外部服务（{mcpServers.ExternalServers.Count}）"));
            if (mcpServers.ExternalServers.Count == 0)
            {
                mcpList.Children.Add(Note("还没有外部 MCP 服务。点「新建外部服务」添加。"));
            }
            foreach (var server in mcpServers.ExternalServers) mcpList.Children.Add(BuildMcpRow(server));
        }

        Border BuildMcpRow(ExternalMcpServerOut server)
        {
            var title = string.IsNullOrWhiteSpace(server.Title) ? server.Name : server.Title;
            var head = new StackPanel { Spacing = 2 };
            head.Children.Add(new TextBlock
            {
                Text = title,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                TextWrapping = TextWrapping.Wrap,
            });
            var probeText = server.LastProbeStatus switch
            {
                "ok" or "success" => $"探测通过（{server.ToolCount} 个工具）",
                "failed" or "error" => "上次探测失败",
                _ => server.HasSecret || server.AuthType == "none" ? "尚未探测" : "尚未探测（已保存密钥）",
            };
            head.Children.Add(Note($"{server.Scope} · {server.Transport} · {server.Url} · {probeText}"));

            var toggle = new ToggleSwitch
            {
                IsOn = server.Enabled,
                OnContent = "启用",
                OffContent = "停用",
                MinWidth = 0,
                VerticalAlignment = VerticalAlignment.Center,
            };
            AutomationProperties.SetName(toggle, server.Enabled ? $"停用 MCP 服务 {title}" : $"启用 MCP 服务 {title}");
            var toggleBusy = false;
            toggle.Toggled += async (_, _) =>
            {
                // A failed toggle reverts IsOn, which raises Toggled again; the flag stops recursion.
                if (toggleBusy) return;
                toggleBusy = true;
                var want = toggle.IsOn;
                try
                {
                    var updated = await api.ToggleMcpServerAsync(server.Id, want);
                    mcpStatus.Text = updated.Enabled ? $"已启用「{title}」" : $"已停用「{title}」";
                    ScreenReaderService.Announce(updated.Enabled ? $"MCP 服务 {title} 已启用" : $"MCP 服务 {title} 已停用");
                    await LoadMcpServersAsync();
                    await NotifyChangedAsync();
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("mcp", $"mcp toggle failed: {ex.GetType().Name}");
                    if (toggle.IsOn != server.Enabled) toggle.IsOn = server.Enabled; // still busy: no re-entry
                    mcpStatus.Text = McpToggleFailedText;
                    ScreenReaderService.AnnounceError(McpToggleFailedText);
                }
                finally
                {
                    toggleBusy = false;
                }
            };

            var actions = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 8,
                VerticalAlignment = VerticalAlignment.Center,
            };

            var probe = new Button { Content = "探测", VerticalAlignment = VerticalAlignment.Center };
            AutomationProperties.SetName(probe, $"探测 MCP 服务 {title}");
            probe.Click += async (_, _) =>
            {
                if (probe.Tag as string == "busy") return;
                probe.Tag = "busy";
                mcpStatus.Text = $"正在探测「{title}」…";
                ScreenReaderService.Announce($"正在探测 {title}");
                try
                {
                    var receipt = await api.ProbeMcpServerAsync(server.Id);
                    // probe.error is server-redacted but still echoes server copy: fixed wording only.
                    mcpStatus.Text = receipt.Ok
                        ? $"「{title}」探测通过，可用工具 {receipt.ToolCount} 个"
                        : McpProbeFailedText;
                    if (receipt.Ok) ScreenReaderService.Announce($"MCP 服务 {title} 探测通过");
                    else ScreenReaderService.AnnounceError(McpProbeFailedText);
                    await LoadMcpServersAsync();
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("mcp", $"mcp probe failed: {ex.GetType().Name}");
                    mcpStatus.Text = McpProbeFailedText;
                    ScreenReaderService.AnnounceError(McpProbeFailedText);
                }
                finally
                {
                    probe.Tag = null;
                }
            };
            actions.Children.Add(probe);

            if (server.CanEdit)
            {
                var edit = new Button { Content = "编辑", VerticalAlignment = VerticalAlignment.Center };
                AutomationProperties.SetName(edit, $"编辑 MCP 服务 {title}");
                edit.Click += (_, _) =>
                {
                    OpenMcpEditor(server);
                    ScreenReaderService.Announce($"正在编辑 {title}");
                };
                actions.Children.Add(edit);
            }
            if (server.CanDelete)
            {
                var delete = new Button { Content = "删除", VerticalAlignment = VerticalAlignment.Center };
                WireTwoStepDelete(delete, "删除", $"删除 MCP 服务 {title}", async () =>
                {
                    try
                    {
                        await api.DeleteMcpServerAsync(server.Id);
                        mcpStatus.Text = $"已删除「{title}」";
                        ScreenReaderService.Announce($"MCP 服务 {title} 已删除");
                        await LoadMcpServersAsync();
                        await NotifyChangedAsync();
                    }
                    catch (Exception ex)
                    {
                        AppLogger.Warn("mcp", $"mcp delete failed: {ex.GetType().Name}");
                        mcpStatus.Text = McpDeleteFailedText;
                        ScreenReaderService.AnnounceError(McpDeleteFailedText);
                    }
                });
                actions.Children.Add(delete);
            }
            actions.Children.Add(toggle);

            var body = new Grid { ColumnSpacing = 12 };
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            body.Children.Add(head);
            Grid.SetColumn(actions, 1);
            body.Children.Add(actions);
            return Card(body);
        }

        async Task LoadMcpServersAsync()
        {
            mcpStatus.Text = "正在加载 MCP 服务…";
            try
            {
                mcpServers = await api.FetchMcpServersAsync();
                RenderMcpServers();
                mcpStatus.Text = $"内置 {mcpServers.BuiltinServers.Count} 个，外部 {mcpServers.ExternalServers.Count} 个";
            }
            catch (Exception ex)
            {
                AppLogger.Warn("mcp", $"mcp list failed: {ex.GetType().Name}");
                mcpServers = new McpServerListOut();
                RenderMcpServers();
                mcpStatus.Text = McpLoadFailedText;
                ScreenReaderService.AnnounceError(McpLoadFailedText);
            }
        }

        mcpNewButton.Click += (_, _) =>
        {
            OpenMcpEditor(null);
            ScreenReaderService.Announce("新建外部 MCP 服务");
        };
        mcpDismissButton.Click += (_, _) =>
        {
            CloseMcpEditor();
            mcpNewButton.Focus(FocusState.Programmatic);
        };
        mcpSaveButton.Click += async (_, _) =>
        {
            var url = mcpUrlBox.Text.Trim();
            if (url.Length == 0)
            {
                mcpStatus.Text = McpUrlRequiredText;
                ScreenReaderService.AnnounceError(McpUrlRequiredText);
                return;
            }
            var transport = mcpTransportBox.SelectedItem as string ?? Transports[0];
            var authType = mcpAuthBox.SelectedItem as string ?? AuthTypes[0];
            var authHeader = mcpAuthHeaderBox.Text.Trim();
            var secret = mcpSecretBox.Password;
            var enabled = mcpEnabledBox.IsChecked == true;
            var lazyLoad = mcpLazyBox.IsChecked == true;
            mcpSaveButton.IsEnabled = false;
            try
            {
                if (editingServer is { } editing)
                {
                    await api.UpdateMcpServerAsync(editing.Id, new McpServerUpdateIn
                    {
                        Title = mcpTitleBox.Text.Trim(),
                        Description = mcpDescBox.Text.Trim(),
                        Transport = transport,
                        Url = url,
                        AuthType = authType,
                        AuthHeaderName = authHeader,
                        // A blank secret keeps the stored one (McpServerUpdateIn omits null).
                        Secret = secret.Length == 0 ? null : secret,
                        Enabled = enabled,
                        LazyLoad = lazyLoad,
                    });
                    mcpStatus.Text = "已保存外部服务";
                    ScreenReaderService.Announce("外部 MCP 服务已保存");
                }
                else
                {
                    var slug = McpServerSlug.Sanitize(mcpNameBox.Text);
                    if (slug.Length == 0)
                    {
                        mcpStatus.Text = McpSlugRequiredText;
                        ScreenReaderService.AnnounceError(McpSlugRequiredText);
                        return;
                    }
                    await api.CreateMcpServerAsync(new McpServerCreateIn
                    {
                        Scope = "lawyer",
                        Name = slug,
                        Title = mcpTitleBox.Text.Trim(),
                        Description = mcpDescBox.Text.Trim(),
                        Transport = transport,
                        Url = url,
                        AuthType = authType,
                        AuthHeaderName = authHeader,
                        Secret = secret.Length == 0 ? null : secret,
                        Enabled = enabled,
                        LazyLoad = lazyLoad,
                        ApprovalMode = DefaultMcpApprovalMode,
                    });
                    mcpStatus.Text = "已新建外部服务";
                    ScreenReaderService.Announce("外部 MCP 服务已新建");
                }
                CloseMcpEditor();
                await LoadMcpServersAsync();
                await NotifyChangedAsync();
            }
            catch (Exception ex)
            {
                AppLogger.Warn("mcp", $"mcp save failed: {ex.GetType().Name}");
                mcpStatus.Text = McpSaveFailedText;
                ScreenReaderService.AnnounceError(McpSaveFailedText);
            }
            finally
            {
                mcpSaveButton.IsEnabled = true;
            }
        };

        var mcpPanel = new StackPanel { Spacing = 8 };
        mcpPanel.Children.Add(mcpNewButton);
        mcpPanel.Children.Add(mcpEditor);
        mcpPanel.Children.Add(mcpStatus);
        mcpPanel.Children.Add(mcpList);

        // MARK: - Approval mode tab

        // allow_all lifts approval for HIGH-risk tools only; critical operations keep their second
        // confirmation, which the server always reports as critical_protected=true.
        var approvalChoice = new RadioButtons { MaxColumns = 1 };
        AutomationProperties.SetName(approvalChoice, "全局审批模式");
        approvalChoice.Items.Add("逐条确认（ask）：每次工具调用前都要我确认");
        approvalChoice.Items.Add("自动放行高风险工具（allow_all）：critical 操作仍需二次确认");
        var approvalStatus = Note("正在加载审批模式…");
        var approvalHint = Note(ApprovalHintText);
        var approvalLoading = true;
        var approvalPanel = new StackPanel { Spacing = 8 };
        approvalPanel.Children.Add(approvalChoice);
        approvalPanel.Children.Add(approvalStatus);
        approvalPanel.Children.Add(approvalHint);

        void ApplyApprovalOutcome(GlobalApprovalModeOut outcome, bool announce)
        {
            var resolved = outcome.ResolvedMode;
            approvalChoice.SelectedIndex = resolved == GlobalApprovalMode.AllowAll ? 1 : 0;
            approvalStatus.Text = resolved == GlobalApprovalMode.AllowAll
                ? "当前：自动放行高风险工具（critical 操作仍会二次确认）"
                : "当前：逐条确认";
            if (announce)
            {
                ScreenReaderService.Announce(resolved == GlobalApprovalMode.AllowAll
                    ? "审批模式已切换为自动放行高风险工具"
                    : "审批模式已切换为逐条确认");
            }
        }

        async Task LoadApprovalAsync()
        {
            approvalLoading = true;
            approvalStatus.Text = "正在加载审批模式…";
            try
            {
                var outcome = await api.FetchGlobalApprovalModeAsync();
                ApplyApprovalOutcome(outcome, announce: false);
            }
            catch (Exception ex)
            {
                AppLogger.Warn("approval", $"approval mode load failed: {ex.GetType().Name}");
                approvalStatus.Text = ApprovalLoadFailedText;
                ScreenReaderService.AnnounceError(ApprovalLoadFailedText);
            }
            finally
            {
                approvalLoading = false;
            }
        }

        var approvalSaving = false;
        approvalChoice.SelectionChanged += async (_, _) =>
        {
            if (approvalLoading || approvalSaving || approvalChoice.SelectedIndex < 0) return;
            approvalSaving = true;
            var previous = approvalStatus.Text;
            var mode = approvalChoice.SelectedIndex == 1 ? GlobalApprovalMode.AllowAll : GlobalApprovalMode.Ask;
            approvalStatus.Text = "正在保存审批模式…";
            try
            {
                var outcome = await api.SetGlobalApprovalModeAsync(mode);
                approvalLoading = true; // programmatic re-select must not start another save
                ApplyApprovalOutcome(outcome, announce: true);
                approvalLoading = false;
                await NotifyChangedAsync();
            }
            catch (Exception ex)
            {
                AppLogger.Warn("approval", $"approval mode save failed: {ex.GetType().Name}");
                approvalLoading = true; // re-selecting the old index must not start another save
                approvalChoice.SelectedIndex = mode == GlobalApprovalMode.AllowAll ? 0 : 1;
                approvalLoading = false;
                approvalStatus.Text = previous.StartsWith("当前：", StringComparison.Ordinal) ? previous : ApprovalSaveFailedText;
                ScreenReaderService.AnnounceError(ApprovalSaveFailedText);
            }
            finally
            {
                approvalSaving = false;
            }
        };

        // MARK: - Dialog assembly

        static ScrollViewer TabScroll(UIElement content) => new()
        {
            Content = content,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            MaxHeight = 360,
        };

        var skillsTab = new PivotItem { Header = "技能", Content = TabScroll(skillsPanel) };
        AutomationProperties.SetName(skillsTab, "技能");
        var mcpTab = new PivotItem { Header = "MCP 服务", Content = TabScroll(mcpPanel) };
        AutomationProperties.SetName(mcpTab, "MCP 服务");
        var approvalTab = new PivotItem { Header = "审批模式", Content = TabScroll(approvalPanel) };
        AutomationProperties.SetName(approvalTab, "审批模式");

        var pivot = new Pivot { Width = 520 };
        pivot.Items.Add(skillsTab);
        pivot.Items.Add(mcpTab);
        pivot.Items.Add(approvalTab);

        var dialog = new ContentDialog
        {
            Title = "技能与 MCP",
            Content = pivot,
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Close,
        };
        dialog.ActualThemeChanged += (_, _) => RefreshThemeBrushes();
        Action systemThemeHandler = RefreshThemeBrushes;
        theme.SystemThemeChanged += systemThemeHandler;
        dialog.Opened += async (_, _) =>
        {
            await LoadSkillsAsync();
            await LoadMcpServersAsync();
            await LoadApprovalAsync();
        };
        try
        {
            await dialogs.ShowAsync(dialog, focusFallback);
        }
        finally
        {
            theme.SystemThemeChanged -= systemThemeHandler;
        }
    }

    /// <summary>
    /// Two-step inline delete confirmation. <see cref="DialogService"/> holds its semaphore for the
    /// whole lifetime of a dialog, so a nested confirm <see cref="ContentDialog"/> would only
    /// appear after this one closed; the second click on the same button is the confirmation.
    /// </summary>
    private static void WireTwoStepDelete(Button button, string idleContent, string accessibleName, Func<Task> onConfirm)
    {
        var armed = false;
        button.Content = idleContent;
        AutomationProperties.SetName(button, accessibleName);
        button.Click += async (_, _) =>
        {
            if (!armed)
            {
                armed = true;
                button.Content = DeleteConfirmText;
                AutomationProperties.SetName(button, $"再次点击确认删除，{accessibleName}");
                ScreenReaderService.Announce("再点一次确认删除");
                return;
            }
            armed = false;
            button.IsEnabled = false;
            try
            {
                await onConfirm();
            }
            finally
            {
                // The row may already be rebuilt and detached; restoring only matters when it was not.
                button.IsEnabled = true;
                button.Content = idleContent;
                AutomationProperties.SetName(button, accessibleName);
            }
        };
    }
}
