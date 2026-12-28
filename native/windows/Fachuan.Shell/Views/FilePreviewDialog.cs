using System.Diagnostics;
using System.Text;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>
/// Attachment / folder-file preview shell (macOS <c>NativeFilePreviewView</c>).
///
/// The dangerous-format verdict is not re-implemented here: it comes from
/// <see cref="DownloadedFolderFile.FromRaw"/> so the html/svg/xml/js rule has exactly one spelling
/// in Core. Those formats are never rendered inline — only a safety banner is shown.
///
/// Scope of this round: plain text is decoded and shown (capped at 200 KB, with a truncation note);
/// PDF/image/other binaries show metadata plus "用系统默认程序打开" through a %TEMP% copy.
/// Inline PDF rendering (Windows.Data.Pdf or a WebView2 text layer) is a separate slice — the
/// dialog says so instead of pretending the preview is complete.
/// </summary>
public static class FilePreviewDialog
{
    /// <summary>Byte cap for inline text preview; the rest is dropped with a visible note.</summary>
    public const int TextPreviewByteLimit = 200 * 1024;

    private const string TruncatedText = "内容超过 200 KB，已截断显示。";
    private const string DangerousText = "为防止脚本执行，已禁用该格式的内联预览。请确认来源可信后再用其他程序打开。";
    private const string PdfBoundaryText = "PDF 内嵌渲染尚未接入（计划使用 Windows.Data.Pdf / WebView2 文本层）；当前可用系统默认程序打开查看。";
    private const string BinaryText = "该格式不支持内联预览，可用系统默认程序打开。";
    private const string OpenFailedText = "无法用系统默认程序打开，请稍后重试。";
    private const string EmptyFileText = "文件内容为空。";

    private static readonly string[] TextExtensions =
        { "txt", "md", "markdown", "json", "jsonl", "ndjson", "csv", "tsv", "log", "yaml", "yml", "ini", "conf" };

    public static async Task ShowAsync(
        DialogService dialogs,
        ThemeService theme,
        string title,
        string contentType,
        byte[] data,
        Action? focusFallback = null)
    {
        var bytes = data ?? Array.Empty<byte>();
        var name = string.IsNullOrWhiteSpace(title) ? "file" : title.Trim();
        // Same normalization the folder-file download path uses: lowercased mime, and a dangerous
        // format collapses to application/octet-stream with the flag set.
        var file = DownloadedFolderFile.FromRaw(
            new RawResponse(bytes, contentType ?? "", LastModified: null, Status: 200), name);
        var extension = ExtensionOf(file.Filename);

        var themeRefreshers = new List<Action>();
        void Track(Action refreshBrush) => themeRefreshers.Add(refreshBrush);
        void RefreshThemeBrushes()
        {
            foreach (var refreshBrush in themeRefreshers) refreshBrush();
        }

        TextBlock Note(string text, string brushKey = "FachuanMutedForeground")
        {
            var note = new TextBlock { Text = text, FontSize = 12, TextWrapping = TextWrapping.Wrap };
            note.Foreground = theme.Brush(brushKey);
            Track(() => note.Foreground = theme.Brush(brushKey));
            return note;
        }

        Border Banner(FrameworkElement content, string backgroundKey, string borderKey)
        {
            var border = new Border
            {
                Background = theme.Brush(backgroundKey),
                BorderBrush = theme.Brush(borderKey),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(8),
                Padding = new Thickness(12, 10, 12, 10),
                Child = content,
            };
            Track(() =>
            {
                border.Background = theme.Brush(backgroundKey);
                border.BorderBrush = theme.Brush(borderKey);
            });
            return border;
        }

        var panel = new StackPanel { Spacing = 8, MinWidth = 460 };
        panel.Children.Add(new TextBlock
        {
            Text = file.Filename,
            FontSize = 14,
            FontWeight = FontWeights.SemiBold,
            TextWrapping = TextWrapping.Wrap,
        });
        panel.Children.Add(Note(
            $"{file.Mime} · {FormatSize(bytes.Length)}{(string.IsNullOrEmpty(file.LastModified) ? "" : $" · {file.LastModified}")}"));

        var previewStatus = Note("");
        AutomationProperties.SetName(previewStatus, "预览状态");

        if (file.IsDangerousInline)
        {
            var safe = Note(DangerousText, "FachuanYellowFg");
            panel.Children.Add(Banner(safe, "FachuanYellowBg", "FachuanBorder"));
            panel.Children.Add(Note("出于安全考虑，此格式没有「用系统默认程序打开」入口；请回到原会话另存后自行确认处理。"));
        }
        else if (IsTextLike(file.Mime, extension))
        {
            if (bytes.Length == 0)
            {
                panel.Children.Add(Note(EmptyFileText));
            }
            else
            {
                var truncated = bytes.Length > TextPreviewByteLimit;
                if (truncated) panel.Children.Add(Note(TruncatedText, "FachuanYellowFg"));
                var preview = new TextBlock
                {
                    Text = DecodeText(bytes, TextPreviewByteLimit),
                    FontSize = 12,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                };
                AutomationProperties.SetName(preview, $"{file.Filename} 文本预览");
                panel.Children.Add(new ScrollViewer
                {
                    Content = preview,
                    MaxHeight = 360,
                    VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                    HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                });
            }
        }
        else
        {
            var isPdf = file.Mime == "application/pdf" || extension == "pdf";
            panel.Children.Add(Note(isPdf ? PdfBoundaryText : BinaryText));
            panel.Children.Add(BuildOpenWithDefaultButton(file, bytes, previewStatus));
        }

        panel.Children.Add(previewStatus);

        var dialog = new ContentDialog
        {
            Title = "文件预览",
            Content = new ScrollViewer { Content = panel, MaxHeight = 460 },
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Close,
        };
        dialog.ActualThemeChanged += (_, _) => RefreshThemeBrushes();
        Action systemThemeHandler = RefreshThemeBrushes;
        theme.SystemThemeChanged += systemThemeHandler;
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
    /// Writes the payload into a per-preview %TEMP% folder and hands it to the shell. The folder is
    /// removed when the dialog closes; a viewer that still holds the file open makes the delete fail
    /// silently, which is why the folder name is unique per preview rather than shared.
    /// </summary>
    private static Button BuildOpenWithDefaultButton(
        DownloadedFolderFile file,
        byte[] bytes,
        TextBlock status)
    {
        var button = new Button { Content = "用系统默认程序打开", HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetName(button, $"用系统默认程序打开 {file.Filename}");
        AutomationProperties.SetHelpText(button, "把原件复制到临时目录后交给系统默认程序；关闭预览时清理临时文件");

        string? tempDirectory = null;
        button.Click += async (_, _) =>
        {
            if (button.Tag as string == "busy") return;
            button.Tag = "busy";
            try
            {
                tempDirectory ??= Path.Combine(Path.GetTempPath(), "fachuan-preview-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(tempDirectory);
                var target = Path.Combine(tempDirectory, SafeFileName(file.Filename, file.Mime));
                if (!File.Exists(target)) await File.WriteAllBytesAsync(target, bytes);
                Process.Start(new ProcessStartInfo { FileName = target, UseShellExecute = true });
                status.Text = "已用系统默认程序打开。";
                ScreenReaderService.Announce("已用系统默认程序打开");
            }
            catch (Exception ex)
            {
                AppLogger.Warn("preview", $"open with default failed: {ex.GetType().Name}");
                status.Text = OpenFailedText;
                ScreenReaderService.AnnounceError(OpenFailedText);
            }
            finally
            {
                button.Tag = null;
            }
        };
        button.Unloaded += (_, _) =>
        {
            if (tempDirectory == null) return;
            try
            {
                Directory.Delete(tempDirectory, recursive: true);
            }
            catch (Exception)
            {
                // The default viewer may still hold the file; the unique folder keeps it harmless.
            }
        };
        return button;
    }

    private static bool IsTextLike(string mime, string extension)
    {
        if (extension.Length > 0 && Array.IndexOf(TextExtensions, extension) >= 0) return true;
        if (mime.StartsWith("text/", StringComparison.Ordinal)) return true;
        return mime is "application/json" or "application/x-ndjson" or "application/x-yaml" or "application/yaml";
    }

    /// <summary>
    /// Decodes at most <paramref name="limit"/> bytes as UTF-8. Decoding the byte prefix (not the
    /// whole payload) keeps a 30 MB log from being materialized for a preview that drops it anyway;
    /// a multi-byte character cut in half at the boundary renders as the replacement character.
    /// </summary>
    private static string DecodeText(byte[] bytes, int limit)
    {
        var count = Math.Min(bytes.Length, limit);
        var start = count >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF ? 3 : 0;
        return Encoding.UTF8.GetString(bytes, start, count - start);
    }

    private static string ExtensionOf(string filename)
    {
        var dot = filename.LastIndexOf('.');
        if (dot < 0 || dot == filename.Length - 1) return "";
        return filename[(dot + 1)..].Trim().ToLowerInvariant();
    }

    private static string FormatSize(int bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        if (bytes < 1024 * 1024) return $"{bytes / 1024.0:0.#} KB";
        return $"{bytes / (1024.0 * 1024.0):0.#} MB";
    }

    /// <summary>
    /// Builds the on-disk name for the temp copy: only the last path segment is kept, every
    /// character illegal in a Windows file name becomes <c>_</c>, and a missing extension is taken
    /// from the mime type. The display name can come from a server-side folder subpath, so it must
    /// never be used as a path component verbatim.
    /// </summary>
    private static string SafeFileName(string filename, string mime)
    {
        var trimmed = (filename ?? "").Trim();
        var cut = trimmed.LastIndexOfAny(new[] { '/', '\\' });
        if (cut >= 0 && cut < trimmed.Length - 1) trimmed = trimmed[(cut + 1)..];
        var invalid = Path.GetInvalidFileNameChars();
        var builder = new StringBuilder(trimmed.Length);
        foreach (var ch in trimmed) builder.Append(Array.IndexOf(invalid, ch) >= 0 ? '_' : ch);
        var name = builder.ToString().Trim().TrimEnd('.');
        if (name.Length > 80) name = name[..80].TrimEnd('.', ' ');
        if (name.Length == 0) name = "file";
        if (name.Contains('.') && ExtensionOf(name).Length > 0) return name;
        var extension = mime switch
        {
            "application/pdf" => ".pdf",
            "image/png" => ".png",
            "image/jpeg" => ".jpg",
            "image/gif" => ".gif",
            "image/webp" => ".webp",
            "image/bmp" => ".bmp",
            "text/plain" => ".txt",
            "application/json" => ".json",
            _ => "",
        };
        return name + extension;
    }
}
