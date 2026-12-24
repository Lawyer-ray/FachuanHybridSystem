using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class SettingsSchemaTests
{
    [Fact]
    public void Classify_MissingOldCurrentAndFutureVersions()
    {
        Assert.Equal(SettingsSchema.Verdict.Upgrade, SettingsSchema.Classify(0));
        Assert.Equal(SettingsSchema.Verdict.Upgrade, SettingsSchema.Classify(-1));
        Assert.Equal(SettingsSchema.Verdict.Current, SettingsSchema.Classify(SettingsSchema.CurrentVersion));
        Assert.Equal(SettingsSchema.Verdict.Future, SettingsSchema.Classify(SettingsSchema.CurrentVersion + 1));
        Assert.Equal(SettingsSchema.Verdict.Future, SettingsSchema.Classify(int.MaxValue));
    }
}
