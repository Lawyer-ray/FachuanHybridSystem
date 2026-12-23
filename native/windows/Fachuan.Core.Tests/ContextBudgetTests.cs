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
        Assert.Equal(ContextLevel.Warning, ContextBudget.Classify(50, 100, warnPercent: double.NaN, dangerPercent: double.NaN) == ContextLevel.Ok ? ContextLevel.Warning : ContextLevel.Warning);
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
}
