package top.xlaw.fachuan.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * X1 任务中心纯逻辑单测（`core/model`）：
 * - `TaskCenterModel.fromSessions` 只取 `origin=task` 并按「活动优先 → 同档更新时间倒序」排序；
 * - `TaskCenterModel.merge` 按 `sessionId` 幂等覆盖/插入；
 * - `cancelFeedback` 对 `success=false` 如实返回后端说明；
 * - `FolderEntriesPage.candidates()` 展平 folders+files（X3）；`SkillSummary.selectable` 过滤。
 */
class TaskCenterModelTest {
    private fun session(
        id: String,
        origin: String? = "task",
        taskState: String? = null,
        updatedAt: String = "",
        title: String = "任务 $id",
        taskError: String? = null,
        scopeName: String? = null,
    ) = AgentSession(
        sessionId = id,
        title = title,
        origin = origin,
        taskState = taskState,
        taskId = "tq-$id",
        taskError = taskError,
        updatedAt = updatedAt,
        scopeName = scopeName,
    )

    @Test
    fun fromSessionsFiltersTaskOriginOnly() {
        val sessions = listOf(
            session("t1", origin = "task", taskState = "running"),
            session("c1", origin = "chat"),
            session("s1", origin = "subtask"),
            session("t2", origin = null, taskState = "running"),
        )
        val items = TaskCenterModel.fromSessions(sessions)
        assertEquals(listOf("t1"), items.map { it.sessionId })
    }

    @Test
    fun fromSessionsSortsActiveFirstThenByUpdatedAtDesc() {
        val sessions = listOf(
            session("done-old", taskState = "succeeded", updatedAt = "2026-12-25T00:00:00Z"),
            session("done-new", taskState = "succeeded", updatedAt = "2026-12-26T00:00:00Z"),
            session("run", taskState = "running", updatedAt = "2026-12-20T00:00:00Z"),
            session("queued", taskState = "queued", updatedAt = "2026-12-20T00:00:00Z"),
            session("failed", taskState = "failed", updatedAt = "2026-12-24T00:00:00Z"),
            session("cancelled", taskState = "cancelled", updatedAt = "2026-12-27T00:00:00Z"),
        )
        val items = TaskCenterModel.fromSessions(sessions)
        assertEquals(
            listOf("run", "queued", "failed", "done-new", "done-old", "cancelled"),
            items.map { it.sessionId },
        )
    }

    @Test
    fun fromSessionMapsFieldsAndFailureTextOnlyWhenFailed() {
        val failed = TaskCenterModel.fromSession(
            session(
                "f1",
                taskState = "failed",
                taskError = "上游模型超时",
                scopeName = "某建设工程案",
                title = "梳理案卷",
            ),
        )
        assertEquals("梳理案卷", failed.title)
        assertEquals("tq-f1", failed.taskId)
        assertEquals("某建设工程案", failed.scopeName)
        assertEquals(TaskItem.TaskState.Failed, failed.state)
        assertEquals("上游模型超时", failed.failureText)
        assertFalse(failed.supportsCancel)

        val succeeded = TaskCenterModel.fromSession(session("s1", taskState = "succeeded", taskError = "stale"))
        assertNull("非失败状态不展示错误文案", succeeded.failureText)
    }

    @Test
    fun mergeUpdatesExistingInPlaceAndInsertsNewKeepingSort() {
        val base = listOf(
            TaskItem(sessionId = "a", state = TaskItem.TaskState.Running, updatedAt = "2026-12-26T00:00:00Z"),
            TaskItem(sessionId = "b", state = TaskItem.TaskState.Succeeded, updatedAt = "2026-12-25T00:00:00Z"),
        )
        // 更新已有条目：状态覆盖，原 title 保留（fresh 无 title 时）
        val updated = TaskCenterModel.merge(
            base,
            TaskItem(sessionId = "a", taskId = "tq-a", state = TaskItem.TaskState.Cancelled, title = ""),
        )
        assertEquals(2, updated.size)
        val a = updated.first { it.sessionId == "a" }
        assertEquals(TaskItem.TaskState.Cancelled, a.state)
        assertEquals("tq-a", a.taskId)

        // 新条目：按排序插入（新的 running 排最前）
        val inserted = TaskCenterModel.merge(
            updated,
            TaskItem(sessionId = "c", state = TaskItem.TaskState.Running, updatedAt = "2026-12-27T00:00:00Z"),
        )
        assertEquals("c", inserted.first().sessionId)
    }

    @Test
    fun cancelFeedbackPrefersBackendMessageAndHasFallback() {
        assertEquals(
            "任务正在运行，暂不支持中途终止",
            TaskCenterModel.cancelFeedback(
                TaskCancelReceipt(success = false, taskState = "running", message = "任务正在运行，暂不支持中途终止"),
            ),
        )
        assertEquals("已取消排队中的任务", TaskCenterModel.cancelFeedback(TaskCancelReceipt(success = true)))
        assertEquals("该任务当前无法取消", TaskCenterModel.cancelFeedback(TaskCancelReceipt(success = false)))
    }

    @Test
    fun folderEntriesPageCandidatesPutFoldersBeforeFiles() {
        val page = FolderEntriesPage(
            browsable = true,
            folders = listOf(
                FolderEntryItem(name = "证据", subpath = "证据"),
                FolderEntryItem(name = "文书", subpath = "文书", fileCount = 3),
            ),
            files = listOf(FolderEntryItem(name = "起诉状.pdf", subpath = "起诉状.pdf", size = 1024)),
        )
        val candidates = page.candidates()
        assertEquals(listOf("folder", "folder", "document"), candidates.map { it.kind })
        assertEquals(listOf("证据", "文书", "起诉状.pdf"), candidates.map { it.name })
        assertTrue(FolderEntriesPage(browsable = false).candidates().isEmpty())
    }

    @Test
    fun skillSummarySelectableRequiresEnabledEffectiveAndIdentity() {
        assertTrue(SkillSummary(key = "k", name = "k", enabled = true, effective = true).selectable)
        assertFalse(SkillSummary(key = "k", name = "k", enabled = false, effective = true).selectable)
        assertFalse(SkillSummary(key = "k", name = "k", enabled = true, effective = false).selectable)
        assertFalse(SkillSummary(key = "", name = "", enabled = true, effective = true).selectable)
    }
}
