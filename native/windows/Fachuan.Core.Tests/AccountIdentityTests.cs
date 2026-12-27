using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class AccountIdentityTests
{
    private const string SessionA = "3f2c1d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f";

    private static LawyerUser User(long? id, string username, bool? active = true) =>
        new() { Id = id, Username = username, IsActive = active };

    [Fact]
    public void SameAccount_PrefersNumericId_AndFallsBackToUsernameWhenIdMissing()
    {
        Assert.True(AccountIdentity.SameAccount(User(7, "u1"), User(7, "u1-renamed")));
        Assert.False(AccountIdentity.SameAccount(User(7, "same"), User(8, "same")));
        Assert.True(AccountIdentity.SameAccount(User(null, "u1"), User(null, "U1")));
        Assert.False(AccountIdentity.SameAccount(User(null, ""), User(null, "")));
        Assert.False(AccountIdentity.SameAccount(null, User(7, "u1")));
        Assert.False(AccountIdentity.SameAccount(User(7, "u1"), null));
    }

    [Fact]
    public void DecideWebTokenUpdate_RejectsLoggedOutInactiveOrUnverified()
    {
        Assert.Equal(WebTokenUpdateAction.Reject,
            AccountIdentity.DecideWebTokenUpdate(null, User(7, "u1")));
        Assert.Equal(WebTokenUpdateAction.Reject,
            AccountIdentity.DecideWebTokenUpdate(User(7, "u1"), null));
        Assert.Equal(WebTokenUpdateAction.Reject,
            AccountIdentity.DecideWebTokenUpdate(User(7, "u1"), User(8, "u2", active: false)));
    }

    [Fact]
    public void DecideWebTokenUpdate_DistinguishesRefreshFromAccountSwitch()
    {
        Assert.Equal(WebTokenUpdateAction.SameAccount,
            AccountIdentity.DecideWebTokenUpdate(User(7, "u1"), User(7, "u1")));
        Assert.Equal(WebTokenUpdateAction.SwitchAccount,
            AccountIdentity.DecideWebTokenUpdate(User(7, "u1"), User(8, "u2")));
        // Same username but different numeric id is a different account (id is authoritative).
        Assert.Equal(WebTokenUpdateAction.SwitchAccount,
            AccountIdentity.DecideWebTokenUpdate(User(7, "u1"), User(8, "u1")));
    }

    [Fact]
    public void IsSelectableSession_RequiresStrictUuidPresentInCurrentAccountSessions()
    {
        var sessions = new[]
        {
            new AgentSession { SessionId = SessionA, Title = "t" },
            new AgentSession { SessionId = "s-1", Title = "legacy-stub" },
        };
        Assert.True(AccountIdentity.IsSelectableSession(SessionA, sessions));
        Assert.False(AccountIdentity.IsSelectableSession("3f2c1d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5e", sessions));
        // Even if a legacy row exists with a non-UUID id, notification/launch payloads must not use it.
        Assert.False(AccountIdentity.IsSelectableSession("s-1", sessions));
        Assert.False(AccountIdentity.IsSelectableSession("../" + SessionA, sessions));
        Assert.False(AccountIdentity.IsSelectableSession(SessionA + "?x=1", sessions));
        Assert.False(AccountIdentity.IsSelectableSession(SessionA, null));
        Assert.False(AccountIdentity.IsSelectableSession(null, sessions));
    }
}
