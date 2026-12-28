using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// WebBridge v2 信封与字段校验（MAC-06）。每条断言都对着一个真实的攻击面：version 门让 v1
/// 消息不被 v2 吞掉，sanitize 规则挡住路径穿越 / 协议相对 URL / 控制字符 / 失败类型，
/// 未知 type 与非法 payload 必须落到可丢弃、可记录的 Kind 上而不是被当作有效业务数据。
/// </summary>
public class NativeBridgeProtocolTests
{
    private static NativeBridgeMessage? V2Envelope(string type, string payloadJson) =>
        NativeBridgeProtocol.Parse($"{{\"v\":2,\"type\":\"{type}\",\"payload\":{payloadJson}}}");

    // MARK: - 信封版本门

    [Fact]
    public void Parse_NonV2Envelope_ReturnsNull_SoTheV1PathKeepsIt()
    {
        // v1 nativeAuth 消息（refresh / tokenUpdate / logout）没有 v：必须回落到 v1。
        Assert.Null(NativeBridgeProtocol.Parse("{\"type\":\"logout\"}"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"type\":\"refresh\",\"id\":7}"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"type\":\"tokenUpdate\",\"access\":\"a\",\"refresh\":\"r\"}"));
        // 版本不对、版本不是数字、非对象、坏 JSON、空值：一律非 v2。
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":1,\"type\":\"contextSync\",\"payload\":{}}"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":3,\"type\":\"contextSync\",\"payload\":{}}"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":\"2\",\"type\":\"contextSync\",\"payload\":{}}"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":null,\"type\":\"contextSync\",\"payload\":{}}"));
        Assert.Null(NativeBridgeProtocol.Parse("[{\"v\":2}]"));
        Assert.Null(NativeBridgeProtocol.Parse("42"));
        Assert.Null(NativeBridgeProtocol.Parse("\"v2\""));
        Assert.Null(NativeBridgeProtocol.Parse("null"));
        Assert.Null(NativeBridgeProtocol.Parse("not json"));
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":2,"));
        Assert.Null(NativeBridgeProtocol.Parse(""));
        Assert.Null(NativeBridgeProtocol.Parse(null));
    }

    [Fact]
    public void Parse_V2EnvelopeWithoutUsableTypeOrPayload_IsInvalidNotEmpty()
    {
        var emptyType = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"\",\"payload\":{}}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, emptyType!.Kind);
        Assert.Equal("", emptyType.Type);

        var numericType = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":123,\"payload\":{}}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, numericType!.Kind);

        var missingPayload = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"contextSync\"}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, missingPayload!.Kind);
        Assert.Equal("contextSync", missingPayload.Type);

        var arrayPayload = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"contextSync\",\"payload\":[]}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, arrayPayload!.Kind);
        Assert.Null(arrayPayload.Context);

        var nullPayload = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"onlyOfficeDirty\",\"payload\":null}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, nullPayload!.Kind);
    }

    [Fact]
    public void Parse_UnknownType_KeepsRawTypeAndNoPayload()
    {
        foreach (var type in new[] { "dispatchUiAction", "requestUiSnapshot", "totallyNewCommand", "contextSync2" })
        {
            // dispatchUiAction / requestUiSnapshot 只用于 native→web：上行收到时按 Unknown 丢弃。
            var message = V2Envelope(type, "{\"callId\":\"c1\"}");
            Assert.Equal(NativeBridgeMessageKind.Unknown, message!.Kind);
            Assert.Equal(type, message.Type);
            Assert.Null(message.Context);
            Assert.Null(message.OnlyOfficeDirty);
            Assert.Null(message.Ack);
            Assert.Null(message.Snapshot);
        }
        // 未知 type 不要求 payload 是对象（前端先发版时不能被判成「非法业务数据」）。
        var noPayload = NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"futureThing\"}");
        Assert.Equal(NativeBridgeMessageKind.Unknown, noPayload!.Kind);
        Assert.Equal("futureThing", noPayload.Type);
    }

    [Fact]
    public void Parse_LoneSurrogateInPayload_IsInvalidNotThrow()
    {
        // JsonDocument 接受 JSON 里的孤立代理项，GetString() 会抛；必须是 Invalid 而不是崩溃。
        var raw = "{\"v\":2,\"type\":\"contextSync\",\"payload\":{\"route\":\"/a\",\"title\":\"\\ud800\"}}";
        Assert.Equal(NativeBridgeMessageKind.Invalid, NativeBridgeProtocol.Parse(raw)!.Kind);
        // type 本身就是孤立代理项：连 type 都读不出来，外层护栏当成非 v2 丢弃（回落 v1 也会是 Invalid）。
        Assert.Null(NativeBridgeProtocol.Parse("{\"v\":2,\"type\":\"\\ud800\",\"payload\":{}}"));
    }

    // MARK: - contextSync

    [Fact]
    public void Parse_ContextSync_ValidPayload()
    {
        var message = V2Envelope("contextSync",
            "{\"route\":\"/cases/12?tab=files\",\"scopeKind\":\"case\",\"refId\":12,\"title\":\"  张三诉李四  \"," +
            "\"subpath\":\"证据/一审\",\"selectionQuote\":\"第一段\\r\\n第二段\"}");
        Assert.Equal(NativeBridgeMessageKind.ContextSync, message!.Kind);
        Assert.Equal("contextSync", message.Type);
        var context = message.Context!;
        Assert.Equal("/cases/12?tab=files", context.Route);
        Assert.Equal("case", context.ScopeKind);
        Assert.Equal(12, context.RefId);
        Assert.Equal("张三诉李四", context.Title);
        Assert.Equal("证据/一审", context.Subpath);
        Assert.Equal("第一段\n第二段", context.SelectionQuote);
    }

    [Fact]
    public void Parse_ContextSync_OptionalFieldsBecomeDefaults()
    {
        var message = V2Envelope("contextSync", "{\"route\":\"/\",\"scopeKind\":\"GLOBAL\"}");
        var context = message!.Context!;
        Assert.Equal("global", context.ScopeKind);
        Assert.Null(context.RefId);
        Assert.Equal("", context.Title);
        Assert.Null(context.Subpath);
        Assert.Null(context.SelectionQuote);
        // 空串 subpath / 空白 quote 归一成 null，不当成「有值」。
        var blank = V2Envelope("contextSync",
            "{\"route\":\"/\",\"scopeKind\":\"global\",\"subpath\":\"  \",\"selectionQuote\":\" \\r\\n \\t \"}");
        Assert.Null(blank!.Context!.Subpath);
        Assert.Null(blank.Context.SelectionQuote);
    }

    [Theory]
    [InlineData("//evil.example/cases/1")]     // 协议相对 URL
    [InlineData("/\\evil.example")]            // 反斜杠
    [InlineData("/a\\b")]
    [InlineData("cases/12")]                   // 无前导斜杠
    [InlineData("http://evil.example/x")]      // 绝对 URL
    [InlineData("javascript:alert(1)")]
    [InlineData("/a\nb")]                      // 换行
    [InlineData("/a\rb")]
    [InlineData("/a\tb")]
    [InlineData("/a\u0000b")]                  // NUL
    [InlineData("/a\u007Fb")]                  // DEL
    [InlineData("\n/cases/12")]                // 换行 + 前导斜杠（先裁就蒙混过关）
    public void Parse_ContextSync_RouteSanitize(string route)
    {
        var message = V2Envelope("contextSync",
            $"{{\"route\":{JsonSerializer.Serialize(route)},\"scopeKind\":\"global\"}}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, message!.Kind);
        Assert.Null(message.Context);
    }

    [Fact]
    public void Parse_ContextSync_RouteIsTrimmedThenAccepted()
    {
        // 首尾空格裁掉后是合法站内路由：允许（与 Mac 端口一致）。
        var context = V2Envelope("contextSync",
            "{\"route\":\" /cases/12 \",\"scopeKind\":\"global\"}")!.Context!;
        Assert.Equal("/cases/12", context.Route);
    }

    [Fact]
    public void Parse_ContextSync_OverlongRouteAndSubpathAreRejected()
    {
        var longRoute = "/" + new string('a', WebBridgeActiveContext.MaxRouteLength);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync",
                $"{{\"route\":\"{longRoute}\",\"scopeKind\":\"global\"}}")!.Kind);
        var okRoute = "/" + new string('a', WebBridgeActiveContext.MaxRouteLength - 1);
        Assert.Equal(NativeBridgeMessageKind.ContextSync,
            V2Envelope("contextSync",
                $"{{\"route\":\"{okRoute}\",\"scopeKind\":\"global\"}}")!.Kind);

        var longSubpath = string.Join('/', Enumerable.Repeat(new string('a', 100), 6));
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync",
                $"{{\"route\":\"/\",\"scopeKind\":\"case\",\"refId\":1,\"subpath\":\"{longSubpath}\"}}")!.Kind);
        // route 缺失 / null / 非字符串都是失败，不是「空路由」。
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync", "{\"scopeKind\":\"global\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync", "{\"route\":null,\"scopeKind\":\"global\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync", "{\"route\":123,\"scopeKind\":\"global\"}")!.Kind);
    }

    [Theory]
    [InlineData("global", "5", false)]     // global + refId：自相矛盾
    [InlineData("global", "0", false)]
    [InlineData("case", "null", false)]    // case 必须带 refId
    [InlineData("case", "0", false)]
    [InlineData("case", "-3", false)]
    [InlineData("case", "1.5", false)]     // 小数不是整数 id
    [InlineData("case", "\"5\"", false)]   // 字符串 id 不认（服务端发的是数字）
    [InlineData("contract", "7", true)]
    [InlineData("CASE", "7", true)]
    [InlineData("user", "7", false)]       // 未知 scopeKind
    [InlineData("", "7", false)]
    public void Parse_ContextSync_ScopeAndRefIdRules(string scopeKind, string refIdJson, bool accepted)
    {
        var message = V2Envelope("contextSync",
            $"{{\"route\":\"/x\",\"scopeKind\":\"{scopeKind}\",\"refId\":{refIdJson}}}");
        Assert.Equal(accepted ? NativeBridgeMessageKind.ContextSync : NativeBridgeMessageKind.Invalid, message!.Kind);
        if (accepted) Assert.Equal(scopeKind.ToLowerInvariant(), message.Context!.ScopeKind);
    }

    [Theory]
    [InlineData("/abs/path")]       // 绝对路径
    [InlineData("a/../b")]          // 路径穿越
    [InlineData("..")]
    [InlineData(".")]
    [InlineData("../a")]
    [InlineData("a/./b")]
    [InlineData("a//b")]            // 空段
    [InlineData("a/b/")]            // 尾随斜杠 → 末段为空
    [InlineData("a\\b")]            // 反斜杠
    [InlineData("a\nb")]            // 控制字符
    [InlineData("a\u0000b")]
    [InlineData("a\u007Fb")]
    public void Parse_ContextSync_SubpathSanitize(string subpath)
    {
        var message = V2Envelope("contextSync",
            $"{{\"route\":\"/x\",\"scopeKind\":\"case\",\"refId\":1,\"subpath\":{JsonSerializer.Serialize(subpath)}}}");
        Assert.Equal(NativeBridgeMessageKind.Invalid, message!.Kind);
        Assert.Null(message.Context);
    }

    [Fact]
    public void Parse_ContextSync_TitleIsTrimmedAndClippedTo120Scalars()
    {
        var title = "  " + new string('标', 130) + "  ";
        var context = V2Envelope("contextSync",
            $"{{\"route\":\"/x\",\"scopeKind\":\"global\",\"title\":{JsonSerializer.Serialize(title)}}}")!.Context!;
        Assert.Equal(WebBridgeActiveContext.MaxTitleLength, context.Title.Length);
        Assert.DoesNotContain(" ", context.Title);

        // 截断按 Unicode scalar：200 个 emoji（400 个 UTF-16 单元）不会被剪成半个代理对。
        var emojiTitle = string.Concat(Enumerable.Repeat("😀", 200));
        var clippedTitle = V2Envelope("contextSync",
            $"{{\"route\":\"/x\",\"scopeKind\":\"global\",\"title\":\"{emojiTitle}\"}}")!.Context!.Title;
        Assert.Equal(WebBridgeActiveContext.MaxTitleLength, clippedTitle.EnumerateRunes().Count());
        Assert.False(char.IsHighSurrogate(clippedTitle[^1]));
    }

    [Fact]
    public void Parse_ContextSync_QuoteNormalizesCrLfAndClipsByScalar()
    {
        // CRLF / 单个 CR 都归一为 LF，首尾空白去掉。
        var quote = V2Envelope("contextSync",
            "{\"route\":\"/x\",\"scopeKind\":\"global\",\"selectionQuote\":\"  a\\r\\nb\\rc  \"}")!.Context!.SelectionQuote;
        Assert.Equal("a\nb\nc", quote);

        // 500 scalar 上限：600 个 emoji（1200 个 UTF-16 单元）截成 500 个完整 scalar。
        var emojiQuote = string.Concat(Enumerable.Repeat("😀", 600));
        var clipped = V2Envelope("contextSync",
            $"{{\"route\":\"/x\",\"scopeKind\":\"global\",\"selectionQuote\":\"{emojiQuote}\"}}")!.Context!.SelectionQuote!;
        Assert.Equal(WebBridgeActiveContext.MaxQuoteLength, clipped.EnumerateRunes().Count());
        Assert.False(char.IsHighSurrogate(clipped[^1]));
        using var doc = JsonDocument.Parse(JsonSerializer.Serialize(clipped));
        Assert.Equal(clipped, doc.RootElement.GetString()); // 仍是合法 UTF-16，无孤立代理项
    }

    // MARK: - onlyOfficeDirty

    [Fact]
    public void Parse_OnlyOfficeDirty_ValidAndDedupeKey()
    {
        var message = V2Envelope("onlyOfficeDirty",
            "{\"ownerKind\":\"contract\",\"ownerId\":9,\"subpath\":\"合同/正本.docx\",\"dirty\":true}");
        Assert.Equal(NativeBridgeMessageKind.OnlyOfficeDirty, message!.Kind);
        var dirty = message.OnlyOfficeDirty!;
        Assert.Equal("contract", dirty.OwnerKind);
        Assert.Equal(9, dirty.OwnerId);
        Assert.Equal("合同/正本.docx", dirty.Subpath);
        Assert.True(dirty.Dirty);
        Assert.Equal("contract:9:合同/正本.docx", dirty.DedupeKey);

        var clean = V2Envelope("onlyOfficeDirty",
            "{\"ownerKind\":\"CASE\",\"ownerId\":1,\"subpath\":\"a.docx\",\"dirty\":false}")!.OnlyOfficeDirty!;
        Assert.Equal("case", clean.OwnerKind);
        Assert.False(clean.Dirty);
    }

    [Theory]
    [InlineData("{\"ownerKind\":\"global\",\"ownerId\":1,\"subpath\":\"a.docx\",\"dirty\":true}")]  // global 无画布
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":0,\"subpath\":\"a.docx\",\"dirty\":true}")]    // id 必须为正
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":-1,\"subpath\":\"a.docx\",\"dirty\":true}")]
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"../a.docx\",\"dirty\":true}")] // 路径穿越
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"/a.docx\",\"dirty\":true}")]
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"a\\\\b.docx\",\"dirty\":true}")]
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"\",\"dirty\":true}")]          // 缺子路径
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"a.docx\",\"dirty\":\"true\"}")] // 非布尔
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"a.docx\",\"dirty\":1}")]
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"subpath\":\"a.docx\"}")]                  // dirty 缺失
    [InlineData("{\"ownerId\":1,\"subpath\":\"a.docx\",\"dirty\":true}")]                          // ownerKind 缺失
    [InlineData("{\"ownerKind\":\"case\",\"subpath\":\"a.docx\",\"dirty\":true}")]                 // ownerId 缺失
    [InlineData("{\"ownerKind\":\"case\",\"ownerId\":1,\"dirty\":true}")]                          // subpath 缺失
    public void Parse_OnlyOfficeDirty_InvalidPayloads(string payload)
    {
        var message = V2Envelope("onlyOfficeDirty", payload);
        Assert.Equal(NativeBridgeMessageKind.Invalid, message!.Kind);
        Assert.Null(message.OnlyOfficeDirty);
    }

    // MARK: - uiActionAck

    [Fact]
    public void Parse_UiActionAck_MinimalAndFull()
    {
        var minimal = V2Envelope("uiActionAck", "{\"callId\":\"c-1\",\"status\":\"OK\"}")!.Ack!;
        Assert.Equal("c-1", minimal.CallId);
        Assert.Equal("ok", minimal.Status);
        Assert.Equal("", minimal.Detail);
        Assert.Null(minimal.Code);
        Assert.Null(minimal.ObservedLocation);
        Assert.Equal("ok", minimal.Outcome);
        Assert.Equal("", minimal.NormalizedCode);

        var error = V2Envelope("uiActionAck",
            "{\"callId\":\" c-2 \",\"status\":\"error\",\"detail\":\"  页面没有该按钮 \",\"code\":\"not_found\"," +
            "\"observedLocation\":\"/cases/3?tab=files\"}")!.Ack!;
        Assert.Equal("c-2", error.CallId);
        Assert.Equal("页面没有该按钮", error.Detail);
        Assert.Equal("not_found", error.Code);
        Assert.Equal("/cases/3?tab=files", error.ObservedLocation);
        Assert.Equal("not_found", error.NormalizedCode);

        // 只有 error 才保留 code（与后端 UiActionResultIn 同口径）。
        var okWithCode = V2Envelope("uiActionAck",
            "{\"callId\":\"c-3\",\"status\":\"ok\",\"code\":\"ignored\"}")!.Ack!;
        Assert.Equal("", okWithCode.NormalizedCode);
    }

    [Fact]
    public void Parse_UiActionAck_RejectsBadStatusAndIds_DropsBadLocation()
    {
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiActionAck", "{\"callId\":\"c\",\"status\":\"done\"}")!.Kind); // 不在 ok/error/aborted
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiActionAck", "{\"callId\":\"   \",\"status\":\"ok\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiActionAck", "{\"status\":\"ok\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiActionAck", $"{{\"callId\":\"{new string('a', 129)}\",\"status\":\"ok\"}}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiActionAck", "{\"callId\":\"c\",\"status\":\"ok\",\"detail\":123}")!.Kind);

        // observedLocation 只是附加信息：非法就丢成 null，不回退整条回执。
        var ack = V2Envelope("uiActionAck",
            "{\"callId\":\"c\",\"status\":\"ok\",\"observedLocation\":\"//evil.example\"}")!.Ack!;
        Assert.Null(ack.ObservedLocation);
        Assert.Equal("aborted", V2Envelope("uiActionAck",
            "{\"callId\":\"c\",\"status\":\"aborted\"}")!.Ack!.Status);
    }

    // MARK: - uiSnapshotReply

    [Fact]
    public void Parse_UiSnapshotReply_MinimalAndFull()
    {
        var minimal = V2Envelope("uiSnapshotReply", "{\"requestId\":\"r-1\"}")!.Snapshot!;
        Assert.Equal("r-1", minimal.RequestId);
        Assert.Equal(JsonValueKind.Object, minimal.State.ValueKind);
        Assert.Empty(minimal.State.EnumerateObject());
        Assert.Equal("", minimal.Route);
        Assert.Null(minimal.Note);
        Assert.Empty(minimal.AvailableActions);
        Assert.Empty(minimal.BlockedActions);
        Assert.Empty(minimal.PrivateState.EnumerateObject());

        var full = V2Envelope("uiSnapshotReply",
            "{\"requestId\":\" r-2 \",\"state\":{\"tab\":\"files\",\"count\":3},\"route\":\"/cases/5\",\"note\":\"  文件列表  \"," +
            "\"availableActions\":[\"open\",\"open\",\" \",\"upload\"]," +
            "\"blockedActions\":[{\"name\":\"delete\",\"reason\":\"已归档\"}]," +
            "\"privateState\":{\"draft\":true}}")!.Snapshot!;
        Assert.Equal("r-2", full.RequestId);
        Assert.Equal("files", full.State.GetProperty("tab").GetString());
        Assert.Equal(3, full.State.GetProperty("count").GetInt32());
        Assert.Equal("/cases/5", full.Route);
        Assert.Equal("文件列表", full.Note);
        Assert.Equal(new[] { "open", "upload" }, full.AvailableActions);
        Assert.Single(full.BlockedActions);
        Assert.Equal("delete", full.BlockedActions[0].Name);
        Assert.Equal("已归档", full.BlockedActions[0].Reason);
        Assert.Equal(new[] { "delete" }, full.BlockedActionNames);
        Assert.True(full.PrivateState.GetProperty("draft").GetBoolean());
    }

    [Fact]
    public void Parse_UiSnapshotReply_RejectsMalformedAndCapsCollections()
    {
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", "{\"requestId\":\"\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", $"{{\"requestId\":\"{new string('r', 129)}\"}}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", "{\"requestId\":\"r\",\"state\":[]}")!.Kind);      // state 必须是对象
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", "{\"requestId\":\"r\",\"route\":\"//evil.example\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", "{\"requestId\":\"r\",\"availableActions\":[1]}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply",
                "{\"requestId\":\"r\",\"blockedActions\":[{\"name\":\"delete\"}]}")!.Kind);     // 缺 reason
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply",
                "{\"requestId\":\"r\",\"blockedActions\":[{\"name\":\"delete\",\"reason\":\"  \"}]}")!.Kind);

        var many = string.Join(',', Enumerable.Range(0, 15).Select(i => $"\"a{i}\""));
        var capped = V2Envelope("uiSnapshotReply",
            $"{{\"requestId\":\"r\",\"availableActions\":[{many}]}}")!.Snapshot!;
        Assert.Equal(NativeUiSnapshotReply.MaxActions, capped.AvailableActions.Count);

        var manyBlocked = string.Join(',',
            Enumerable.Range(0, 15).Select(i => $"{{\"name\":\"a{i}\",\"reason\":\"r\"}}"));
        var cappedBlocked = V2Envelope("uiSnapshotReply",
            $"{{\"requestId\":\"r\",\"blockedActions\":[{manyBlocked}]}}")!.Snapshot!;
        Assert.Equal(NativeUiSnapshotReply.MaxActions, cappedBlocked.BlockedActions.Count);

        var longNote = new string('n', 300);
        var clippedNote = V2Envelope("uiSnapshotReply",
            $"{{\"requestId\":\"r\",\"note\":\"{longNote}\"}}")!.Snapshot!.Note!;
        Assert.Equal(NativeUiSnapshotReply.MaxNoteLength, clippedNote.Length);
    }

    // MARK: - snake_case 宽容解析

    [Fact]
    public void Parse_SnakeCasePayloads_MatchCamelCase()
    {
        var context = V2Envelope("contextSync",
            "{\"route\":\"/cases/1\",\"scope_kind\":\"case\",\"ref_id\":1,\"title\":\"t\"," +
            "\"subpath\":\"a/b.txt\",\"selection_quote\":\"q\"}")!.Context!;
        var camel = V2Envelope("contextSync",
            "{\"route\":\"/cases/1\",\"scopeKind\":\"case\",\"refId\":1,\"title\":\"t\"," +
            "\"subpath\":\"a/b.txt\",\"selectionQuote\":\"q\"}")!.Context!;
        Assert.Equal(camel, context);

        var dirty = V2Envelope("onlyOfficeDirty",
            "{\"owner_kind\":\"case\",\"owner_id\":2,\"subpath\":\"a.docx\",\"dirty\":true}")!.OnlyOfficeDirty!;
        Assert.Equal("case:2:a.docx", dirty.DedupeKey);

        var ack = V2Envelope("uiActionAck",
            "{\"call_id\":\"c-7\",\"status\":\"error\",\"detail\":\"d\",\"code\":\"e\"," +
            "\"observed_location\":\"/cases/1\"}")!.Ack!;
        Assert.Equal("c-7", ack.CallId);
        Assert.Equal("/cases/1", ack.ObservedLocation);

        var snapshot = V2Envelope("uiSnapshotReply",
            "{\"request_id\":\"r-7\",\"state\":{\"k\":1},\"route\":\"/cases/1\",\"note\":\"n\"," +
            "\"available_actions\":[\"open\"]," +
            "\"blocked_actions\":[{\"name\":\"del\",\"reason\":\"locked\"}]," +
            "\"private_state\":{\"p\":1}}")!.Snapshot!;
        Assert.Equal("r-7", snapshot.RequestId);
        Assert.Equal(new[] { "open" }, snapshot.AvailableActions);
        Assert.Equal(new[] { "del" }, snapshot.BlockedActionNames);
        Assert.True(snapshot.PrivateState.GetProperty("p").GetInt32() == 1);

        // 键存在但类型不对 → 失败（不能静默当缺省，否则脏数据会被放行）。
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("contextSync", "{\"route\":\"/x\",\"scope_kind\":\"case\",\"ref_id\":\"1\"}")!.Kind);
        Assert.Equal(NativeBridgeMessageKind.Invalid,
            V2Envelope("uiSnapshotReply", "{\"request_id\":\"r\",\"state\":\"{}\"}")!.Kind);
    }

    [Fact]
    public void MessageTypeConstants_MatchFrontendBridgeNames()
    {
        // 常量与 frontend/src/features/copilot/nativeBridge.ts 的 postV2 type 字面量逐个同名：
        // 改错一个字母，前端消息就会静默落进 Unknown。
        Assert.Equal("contextSync", NativeBridgeProtocol.MessageType.ContextSync);
        Assert.Equal("onlyOfficeDirty", NativeBridgeProtocol.MessageType.OnlyOfficeDirty);
        Assert.Equal("uiActionAck", NativeBridgeProtocol.MessageType.UiActionAck);
        Assert.Equal("uiSnapshotReply", NativeBridgeProtocol.MessageType.UiSnapshotReply);
        Assert.Equal("dispatchUiAction", NativeBridgeProtocol.MessageType.DispatchUiAction);
        Assert.Equal("requestUiSnapshot", NativeBridgeProtocol.MessageType.RequestUiSnapshot);
        Assert.Equal(2, NativeBridgeProtocol.Version);
        Assert.Equal("__FACHUAN_NATIVE_SPLIT__", NativeBridgeProtocol.SplitLayoutFlag);
        Assert.Matches("^[A-Za-z_$][A-Za-z0-9_$]*$", NativeBridgeProtocol.SplitLayoutFlag);
    }
}
