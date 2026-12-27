package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.FolderEntryCandidate
import top.xlaw.fachuan.core.model.MentionCandidate
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SkillSummary
import top.xlaw.fachuan.core.stream.OutgoingBuilder

/** `@` 引用 / `/` 技能检测、替换、候选过滤与跨业务拒绝（X3，JVM 纯逻辑）。 */
class MentionDetectorTest {
    // ── detectToken ───────────────────────────────────────────────────────

    @Test
    fun detectsAtTokenAtStartAndAfterBoundary() {
        val atStart = MentionDetector.detectToken("@合同", 3)
        assertEquals(MentionDetector.MentionQuery(MentionDetector.Kind.At, 0, 3, "合同"), atStart)
        val text = "请结合 @起诉状 第3段"
        val caret = text.indexOf("起诉状") + 3
        val q = MentionDetector.detectToken(text, caret)
        assertNotNull(q)
        assertEquals(MentionDetector.Kind.At, q!!.kind)
        assertEquals(text.indexOf('@'), q.start)
        assertEquals(caret, q.end)
        assertEquals("起诉状", q.text)
    }

    @Test
    fun detectsSlashToken() {
        val q = MentionDetector.detectToken("/web", 4)
        assertEquals(MentionDetector.Kind.Slash, q!!.kind)
        assertEquals(0, q.start)
        assertEquals("web", q.text)
        val empty = MentionDetector.detectToken("/", 1)
        assertEquals(MentionDetector.Kind.Slash, empty!!.kind)
        assertEquals("", empty.text)
    }

    @Test
    fun completedSkillCommandDoesNotTriggerSlashMenu() {
        // N-R4-05：选中技能后写入的 `/skill:<name>` 是已完成的命令，不再当查询弹「没有匹配的技能」空浮层。
        assertNull(MentionDetector.detectToken("/skill:web-research", 20))
        // 删掉尾空格继续在命令后追加参数时同样不弹（token 仍以 /skill: 开头）。
        assertNull(MentionDetector.detectToken("/skill:web-research 查法条", 15))
        // 普通 `/` 查询不受影响。
        assertEquals(
            MentionDetector.Kind.Slash,
            MentionDetector.detectToken("/web", 4)!!.kind,
        )
    }

    @Test
    fun rejectsEmailUrlAndWhitespaceTokens() {
        // 邮箱里的 @ 不是引用触发
        assertNull(MentionDetector.detectToken("foo@bar", 7))
        // URL 里的 // 与 :/ 不是命令触发
        assertNull(MentionDetector.detectToken("https://x.com/a", 16))
        assertNull(MentionDetector.detectToken("https:/x", 8))
        // token 不跨空白
        assertNull(MentionDetector.detectToken("@合同 02", 5))
        // 非法光标
        assertNull(MentionDetector.detectToken("abc", -1))
        assertNull(MentionDetector.detectToken("abc", 4))
    }

    @Test
    fun detectsAfterChinesePunctuation() {
        val text = "看看，@被告"
        val q = MentionDetector.detectToken(text, text.length)
        assertEquals(MentionDetector.Kind.At, q!!.kind)
        assertEquals("被告", q.text)
    }

    // ── replaceToken ─────────────────────────────────────────────────────

    @Test
    fun replaceTokenKeepsSurroundingTextAndPlacesCursor() {
        val text = "请结合 @合同 第3段"
        val q = MentionDetector.detectToken(text, 7)!!
        val replaced = MentionDetector.replaceToken(text, q, "@某建设工程合同 ")
        assertEquals("请结合 @某建设工程合同  第3段", replaced.text)
        assertEquals("请结合 ".length + "@某建设工程合同 ".length, replaced.cursor)
    }

    @Test
    fun replaceSkillTokenInsertsBackendCommand() {
        val text = "/web 帮我查"
        val q = MentionDetector.detectToken(text, 4)!!
        val replaced = MentionDetector.replaceToken(text, q, "/skill:web-research ")
        assertEquals("/skill:web-research  帮我查", replaced.text)
        assertEquals("/skill:web-research ".length, replaced.cursor)
    }

    // ── filterMentionCandidates ───────────────────────────────────────────

    private val caseScope = SessionScope(SessionScope.Kind.Case, 42, "张三诉李四")
    private val contractScope = SessionScope(SessionScope.Kind.Contract, 7, "建设工程施工合同")
    private val entries = listOf(
        FolderEntryCandidate(name = "起诉状.pdf", subpath = "卷宗/起诉状.pdf", kind = "document"),
        FolderEntryCandidate(name = "证据目录", subpath = "卷宗/证据目录", kind = "folder"),
    )

    @Test
    fun mentionCandidatesIncludeRootThenFolderEntries() {
        val all = MentionDetector.filterMentionCandidates("", caseScope, entries)
        assertEquals(3, all.size)
        assertEquals("case", all[0].kind)
        assertEquals("张三诉李四", all[0].label)
        assertEquals(".", all[0].subpath)
        assertEquals(42, all[0].refId)
        assertEquals("case", all[0].ownerKind)
        assertEquals(42, all[0].ownerId)
        assertEquals("document", all[1].kind)
        assertEquals("卷宗/起诉状.pdf", all[1].subpath)
        assertEquals("folder", all[2].kind)
        // 全部候选必须能生成非空引用块（对应 OutgoingBuilder.validateMention 的通过条件，不造必败选项）
        for (c in all) {
            assertTrue(
                "候选 ${c.kind}/${c.label} 必须能生成非空引用块",
                top.xlaw.fachuan.core.stream.Transcript.mentionRefBlock(c).isNotEmpty(),
            )
        }
    }

    @Test
    fun mentionFilterIsCaseInsensitiveAndMatchesSubpath() {
        val hit = MentionDetector.filterMentionCandidates("起诉", caseScope, entries)
        assertEquals(listOf("起诉状.pdf"), hit.map { it.label })
        val all = MentionDetector.filterMentionCandidates("", contractScope, entries)
        assertTrue(all.all { it.ownerKind == "contract" && it.ownerId == 7 })
        assertEquals("contract", all[0].kind)
    }

    @Test
    fun chatScopeGivesNoBusinessCandidates() {
        val all = MentionDetector.filterMentionCandidates("", SessionScope.chat, entries)
        assertTrue(all.isEmpty())
        assertNull(MentionDetector.rootCandidate(SessionScope.chat, 1))
    }

    @Test
    fun crossScopeCandidateRejectedByOutgoingBuilder() {
        val foreign = MentionCandidate(
            kind = "document",
            label = "别案文书",
            subpath = "卷宗/a.pdf",
            ownerKind = "case",
            ownerId = 99,
        )
        val e = runCatching {
            OutgoingBuilder.validate(
                top.xlaw.fachuan.core.model.ComposerDraft(
                    key = top.xlaw.fachuan.core.model.DraftKey.local("acct", caseScope, "l1"),
                    text = "问题",
                    editorId = "e",
                    mentions = listOf(foreign),
                ),
                top.xlaw.fachuan.core.model.SendMode.Message,
                caseScope,
            )
        }.exceptionOrNull()
        assertTrue("跨业务引用必须被拒绝", e is OutgoingBuilder.ValidationException)
        assertTrue(e!!.message!!.contains("跨业务") || e.message!!.contains("来源"))
    }

    @Test
    fun mentionInsertTextAndSkillCommand() {
        val root = MentionDetector.rootCandidate(caseScope, 42)!!
        assertEquals("@张三诉李四 ", MentionDetector.mentionInsertText(root))
        val skill = SkillSummary(key = "builtin:web-research", name = "web-research", title = "联网检索")
        assertEquals("/skill:web-research ", MentionDetector.skillInsertText(skill))
        // 空名根候选退回带编号的文案，不致于只显示 @
        val unnamed = MentionDetector.rootCandidate(SessionScope(SessionScope.Kind.Contract, 5, ""), 5)!!
        assertEquals("本委托 #5", unnamed.label)
        assertEquals("@本委托 #5 ", MentionDetector.mentionInsertText(unnamed))
    }

    // ── filterSkills ─────────────────────────────────────────────────────

    private val skills = listOf(
        SkillSummary(key = "builtin:web-research", name = "web-research", title = "联网检索", description = "检索法条"),
        SkillSummary(key = "lawyer:contract-review", name = "contract-review", title = "合同审查", description = "审合同"),
        SkillSummary(key = "team:deadline", name = "deadline", title = "期限计算", enabled = false),
        SkillSummary(key = "team:shadowed", name = "shadowed", title = "被遮蔽", effective = false),
    )

    @Test
    fun skillsFilterByKeyNameTitleAndHideUnavailable() {
        val all = MentionDetector.filterSkills("", skills)
        assertEquals(listOf("web-research", "contract-review"), all.map { it.name })
        assertEquals(listOf("contract-review"), MentionDetector.filterSkills("审查", skills).map { it.name })
        assertEquals(listOf("web-research"), MentionDetector.filterSkills("WEB", skills).map { it.name })
        assertEquals(listOf("contract-review"), MentionDetector.filterSkills("lawyer:", skills).map { it.name })
        assertTrue(MentionDetector.filterSkills("deadline", skills).isEmpty())
        assertTrue(MentionDetector.filterSkills("shadowed", skills).isEmpty())
    }
}
