using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ContextBudgetTests
{
    [Fact]
    public void TokenEstimate_RoughlyCountsCjkAndAscii()
    {
        Assert.Equal(0, TokenEstimate.ApproximateTokens(null));
        Assert.Equal(0, TokenEstimate.ApproximateTokens(""));
        Assert.True(TokenEstimate.ApproximateTokens("hello world") > 0);
        Assert.True(TokenEstimate.ApproximateTokens("你好世界") >= TokenEstimate.ApproximateTokens("abcd"));
    }

    [Fact]
    public void Classify_ThresholdsAndBadInputs()
    {
        Assert.Equal(ContextLevel.None, ContextBudget.Classify(null, null));
        Assert.Equal(ContextLevel.None, ContextBudget.Classify(10, 0));
        Assert.Equal(ContextLevel.Ok, ContextBudget.Classify(50, 100));
        Assert.Equal(ContextLevel.Warning, ContextBudget.Classify(80, 100));
        Assert.Equal(ContextLevel.Danger, ContextBudget.Classify(90, 100));
        Assert.Equal(ContextLevel.Warning, ContextBudget.Classify(79, 100, draftApprox: 5));
        Assert.Equal(ContextLevel.Danger, ContextBudget.Classify(999, 100)); // clamped to 100
        // NaN thresholds fall back to the 80/90 defaults (the old assert here was a tautology).
        Assert.Equal(ContextLevel.Ok, ContextBudget.Classify(50, 100, warnPercent: double.NaN, dangerPercent: double.NaN));
        Assert.Equal(ContextLevel.Warning, ContextBudget.Classify(80, 100, warnPercent: double.NaN, dangerPercent: double.NaN));
        Assert.Equal(ContextLevel.Danger, ContextBudget.Classify(90, 100, warnPercent: double.NaN, dangerPercent: double.NaN));
        // NaN dangerPercent must not drop danger below warn (warn=95 → danger clamped to 95.01).
        Assert.Equal(ContextLevel.Ok, ContextBudget.Classify(91, 100, warnPercent: 95, dangerPercent: double.NaN));
        Assert.Equal(ContextLevel.Warning, ContextBudget.Classify(95, 100, warnPercent: 95, dangerPercent: double.NaN));
        Assert.Equal(50, ContextBudget.Percent(50, 100));
        Assert.Null(ContextBudget.Percent(null, 100));
    }

    [Fact]
    public void Format_UsesServerPercentWhenGivenAndMarksDraftAsEstimate()
    {
        var text = ContextBudget.Format(120_000, 150_000, draftApprox: 860, serverPercent: 81.5);
        Assert.Contains("81.5%", text);
        Assert.Contains("120k", text);
        Assert.Contains("~860", text);
        Assert.Equal("", ContextBudget.Format(null, null));
    }

    [Fact]
    public void ClassifyPercent_HandlesServerValue()
    {
        Assert.Equal(ContextLevel.None, ContextBudget.ClassifyPercent(null));
        Assert.Equal(ContextLevel.None, ContextBudget.ClassifyPercent(double.NaN));
        Assert.Equal(ContextLevel.Warning, ContextBudget.ClassifyPercent(82));
        Assert.Equal(ContextLevel.Danger, ContextBudget.ClassifyPercent(95));
        Assert.Equal(ContextLevel.Ok, ContextBudget.ClassifyPercent(12.5));
    }

    [Fact]
    public void OriginPolicy_IsLoopbackHost()
    {
        Assert.True(OriginPolicy.IsLoopbackHost("127.0.0.1"));
        Assert.True(OriginPolicy.IsLoopbackHost("localhost"));
        Assert.True(OriginPolicy.IsLoopbackHost("[::1]"));
        Assert.True(OriginPolicy.IsLoopbackHost("::1"));
        Assert.False(OriginPolicy.IsLoopbackHost("192.168.100.109"));
        Assert.False(OriginPolicy.IsLoopbackHost(null));
        Assert.False(OriginPolicy.IsLoopbackHost(""));
    }

    [Fact]
    public void ErrorClassifier_MapsCategories()
    {
        Assert.Equal(ErrorCategory.ContextOverflow, ErrorClassifier.Classify("This model's maximum context length is 8192 tokens").Category);
        Assert.Equal(ErrorCategory.ContextOverflow, ErrorClassifier.Classify("prompt is too long: 100000 tokens > 128000 maximum").Category);
        var o = ErrorClassifier.Classify("request (9000 tokens) exceeds the available context size (8000 tokens)");
        Assert.Equal(ErrorCategory.ContextOverflow, o.Category);
        Assert.Equal(9000, o.RequestTokens);
        Assert.Equal(8000, o.ContextTokens);
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("rate limit", 429).Category);
        Assert.Equal(ErrorCategory.Auth, ErrorClassifier.Classify("未登录或登录已过期", 401).Category);
        Assert.Equal(ErrorCategory.Timeout, ErrorClassifier.Classify("连接超时").Category);
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("HTTP 413 payload too large", 413).Category);
    }

    [Fact]
    public void ErrorClassifier_RecognizesContextWindowPhrasingsAndSkipsHttpStatus()
    {
        foreach (var msg in new[]
        {
            "上下文超出限制", "上下文窗口已满", "超过上下文窗口", "上下文已满",
            "exceeded the context window", "context is too long",
        })
        {
            Assert.Equal(ErrorCategory.ContextOverflow, ErrorClassifier.Classify(msg).Category);
        }
        // Must stay Unknown: "上下文" alone is too broad (compaction failures are not overflow).
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("上下文压缩失败").Category);

        var info = ErrorClassifier.Classify("HTTP 400: context length 8192 but got 9000 tokens");
        Assert.Equal(ErrorCategory.ContextOverflow, info.Category);
        Assert.Equal((9000, 8192), (info.RequestTokens, info.ContextTokens));
        // HTTPS and HTTP/1.1 status codes are skipped the same way.
        Assert.Equal((9000, 8192), (ErrorClassifier.Classify("HTTPS 400: context length 8192 but got 9000 tokens").RequestTokens,
            ErrorClassifier.Classify("HTTPS 400: context length 8192 but got 9000 tokens").ContextTokens));
        Assert.Equal((9000, 8192), (ErrorClassifier.Classify("HTTP/1.1 400: context length 8192 but got 9000 tokens").RequestTokens,
            ErrorClassifier.Classify("HTTP/1.1 400: context length 8192 but got 9000 tokens").ContextTokens));
        // Path-like prefixes still resolve the http segment (w33 review P2 narrow regression).
        Assert.Equal((9000, 8192), (ErrorClassifier.Classify("x/http 400: context length 8192 but got 9000 tokens").RequestTokens,
            ErrorClassifier.Classify("x/http 400: context length 8192 but got 9000 tokens").ContextTokens));
        Assert.Equal((9000, 8192), (ErrorClassifier.Classify("/HTTP 400: context length 8192 but got 9000 tokens").RequestTokens,
            ErrorClassifier.Classify("/HTTP 400: context length 8192 but got 9000 tokens").ContextTokens));
        // Colon form and trailing slash in a path also resolve the http segment (w34 review P2-3/P2-4).
        foreach (var prefix in new[] { "HTTP: 400", "HTTP:400", "a/http/1.1 400" })
        {
            var r = ErrorClassifier.Classify(prefix + ": context length 8192 but got 9000 tokens");
            Assert.Equal((9000, 8192), (r.RequestTokens, r.ContextTokens));
        }
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("HTTP 413: payload too large").Category);
    }

    [Fact]
    public void ErrorClassifier_BackendChineseDefaultsAndStatusOnly()
    {
        // Backend errors.py class-default Chinese wordings must classify (w41 F1).
        Assert.Equal(ErrorCategory.ContextOverflow,
            ErrorClassifier.Classify("上下文已超出模型窗口，请先压缩上下文或新开会话").Category);
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("请求过于频繁，已限流").Category);
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("当前使用人数较多，请稍后再试").Category);
        Assert.Equal(ErrorCategory.Auth, ErrorClassifier.Classify("访问凭证已失效，请重新登录").Category);
        // status-only classification works even when the message text is empty.
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("", status: 429).Category);
        Assert.Equal(ErrorCategory.Auth, ErrorClassifier.Classify(null, status: 401).Category);
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("", status: 500).Category);
        // Shell's single call site passes no status; the HTTP status lives inside the message text.
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("请求失败（HTTP 429）").Category);
        Assert.Equal(ErrorCategory.Auth, ErrorClassifier.Classify("请求失败（HTTP 401）").Category);
        // A 4-digit status sharing the prefix must not match (boundary check).
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("请求失败（HTTP 4290）").Category);
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify("请求失败（HTTP 4011）").Category);
        // Terminators: ')' and end-of-string both match.
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("error (http 429)").Category);
        Assert.Equal(ErrorCategory.RateLimit, ErrorClassifier.Classify("upstream returned http 429").Category);
    }
}
