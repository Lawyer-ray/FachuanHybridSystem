using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class AppVersionTests
{
    private static AppVersion V(string text) => AppVersion.Parse(text);

    [Fact]
    public void ComparesNumericallyNotLexically()
    {
        Assert.True(V("1.1.0") < V("1.2.0"));
        Assert.True(V("1.2.0") < V("1.10.0"));
    }

    [Fact]
    public void SemVerPrecedenceChain()
    {
        var chain = new[] { "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0" };
        for (var i = 0; i + 1 < chain.Length; i++)
        {
            Assert.True(V(chain[i]) < V(chain[i + 1]), $"{chain[i]} should be < {chain[i + 1]}");
        }
    }

    [Fact]
    public void NumericPrereleaseIdentifiersCompareByValue()
    {
        Assert.True(V("1.2.0-rc.2") < V("1.2.0-rc.10"));
        Assert.True(V("1.2.0-1") < V("1.2.0-2"));
        Assert.True(V("1.0.0-999999999999999999999") < V("1.0.0-1000000000000000000000"));
    }

    [Fact]
    public void NumericIdentifiersSortBeforeAlphanumeric()
    {
        Assert.True(V("1.2.0-1") < V("1.2.0-alpha"));
        Assert.True(V("1.0.0-beta.1") < V("1.0.0-beta.alpha"));
    }

    [Fact]
    public void LongerPrereleaseWinsWhenPrefixMatches()
    {
        Assert.True(V("1.0.0-alpha") < V("1.0.0-alpha.1"));
    }

    [Fact]
    public void BuildMetadataIgnoredInComparisonAndEquality()
    {
        Assert.Equal(0, V("1.2.0+build.1").CompareTo(V("1.2.0+build.2")));
        Assert.Equal(V("1.2.0-rc.1+sha"), V("1.2.0-rc.1"));
        Assert.Equal(V("1.2.0-rc.1+sha").GetHashCode(), V("1.2.0-rc.1").GetHashCode());
    }

    [Fact]
    public void PrereleaseIsCaseSensitiveOrdinal()
    {
        Assert.True(V("1.0.0-Beta") < V("1.0.0-alpha"));
    }

    [Fact]
    public void TrimAndLeadingVAccepted()
    {
        Assert.True(AppVersion.TryParse(" v1.2.0 ", out var a));
        Assert.Equal("1.2.0", a.ToNormalizedString());
        Assert.True(AppVersion.TryParse("V1.2.3-RC.1", out var b));
        Assert.Equal("1.2.3-RC.1", b.ToNormalizedString());
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("1")]
    [InlineData("1.2")]
    [InlineData("1.2.3.4")]
    [InlineData("01.2.3")]
    [InlineData("1.2.3-")]
    [InlineData("1.2.3-01")]
    [InlineData("1.2.3-a..b")]
    [InlineData("1.2.3+")]
    [InlineData("1.2.3-a_b")]
    [InlineData("1.2.3-\u03b1")]
    public void RejectsInvalidStrings(string? text)
    {
        Assert.False(AppVersion.TryParse(text, out _));
        Assert.Throws<FormatException>(() => AppVersion.Parse(text!));
    }

    [Fact]
    public void NormalizedStringDropsBuildMetadata()
    {
        Assert.Equal("1.2.0-rc.1", V("1.2.0-rc.1+20261223.abc").ToNormalizedString());
    }

    [Fact]
    public void UpdateAvailabilityRespectsPrereleasePolicy()
    {
        Assert.False(AppVersion.IsUpdateAvailable(V("1.2.0"), V("1.3.0-rc.1"), allowPrerelease: false));
        Assert.True(AppVersion.IsUpdateAvailable(V("1.3.0-beta"), V("1.3.0-rc.1"), allowPrerelease: false));
        Assert.True(AppVersion.IsUpdateAvailable(V("1.2.0"), V("1.3.0-rc.1"), allowPrerelease: true));
        Assert.False(AppVersion.IsUpdateAvailable(V("1.2.0"), V("1.2.0")));
        Assert.False(AppVersion.IsUpdateAvailable(V("1.2.0"), V("1.1.9")));
    }

    [Fact]
    public void DefaultValueIsSafeForAllMembers()
    {
        var d = default(AppVersion);
        Assert.False(d.IsPrerelease);
        Assert.Equal("0.0.0", d.ToNormalizedString());
        Assert.Equal("0.0.0", d.ToString());
        Assert.Equal(d, new AppVersion(0, 0, 0));
        Assert.Equal(0, d.CompareTo(default));
        Assert.True(d < V("1.0.0"));
        Assert.Equal(d.GetHashCode(), new AppVersion(0, 0, 0).GetHashCode());
    }

    [Fact]
    public void CurrentReadsVersionFromTheGivenAssembly()
    {
        // SettingsDialog passes typeof(SettingsDialog).Assembly; reading a non-Core assembly must
        // not silently fall back to Fachuan.Core's default 1.0.0. System.Private.CoreLib reports
        // major 8 on .NET 8, which differs from both Fachuan.Core and the test assembly (1.0.0).
        var coreLib = AppVersion.Current(typeof(object).Assembly);
        Assert.Equal(Environment.Version.Major, coreLib.Major);
        Assert.Equal("0.0.0", default(AppVersion).ToNormalizedString());
        // No explicit assembly: must not throw even if the test host has no version metadata.
        _ = AppVersion.Current().ToNormalizedString();
    }
}
