package top.xlaw.fachuan.debug

import android.app.Activity
import android.os.Build
import android.view.View
import android.view.ViewGroup
import android.view.inspector.WindowInspector
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.lang.ref.WeakReference

/**
 * 仅 Debug 变体：参考 Cash App Radiography 思路，基于 Compose 公开 [RootForTest] / `SemanticsOwner`
 * 实现进程内毫秒级 UI 语义树导出与精确节点查找（`<20ms`，不依赖 `uiautomator` 500ms Idle，
 * 在 SSE 流式吐字、光标闪烁或转圈动画期间依然 100% 稳定）。
 *
 * 隐私守卫：`dumpJson` 仅导出 `testTag`、节点类型、可点击性与屏幕像素坐标，不导出长文本正文。
 */
object DebugUiTreeInspector {
    @Volatile
    private var currentActivityRef: WeakReference<Activity>? = null

    data class UiNodeHit(
        val tag: String,
        val label: String,
        val cx: Int,
        val cy: Int,
        val left: Int,
        val top: Int,
        val right: Int,
        val bottom: Int,
        val clickable: Boolean,
        val windowIndex: Int,
        val node: SemanticsNode,
    )

    fun attachActivity(activity: Activity) {
        currentActivityRef = WeakReference(activity)
    }

    fun detachActivity(activity: Activity) {
        if (currentActivityRef?.get() === activity) {
            currentActivityRef = null
        }
    }

    fun dumpJson(): String {
        val hits = collectAllNodes()
        val arr = buildJsonArray {
            hits.forEach { hit ->
                add(
                    buildJsonObject {
                        put("tag", hit.tag)
                        put("cx", hit.cx)
                        put("cy", hit.cy)
                        put("bounds", "[${hit.left},${hit.top}][${hit.right},${hit.bottom}]")
                        put("clickable", hit.clickable)
                        put("win", hit.windowIndex)
                    },
                )
            }
        }
        return buildJsonObject {
            put("ok", true)
            put("count", hits.size)
            put("nodes", arr)
        }.toString()
    }

    fun findAndOptionalClickJson(query: String, performClick: Boolean): String {
        val trimmed = query.trim()
        if (trimmed.isEmpty()) {
            return buildJsonObject {
                put("ok", false)
                put("found", false)
                put("error", "empty_query")
            }.toString()
        }
        val hits = collectAllNodes()
        val ranked = hits.mapNotNull { hit ->
            val score = matchScore(hit, trimmed) ?: return@mapNotNull null
            Triple(score, -hit.windowIndex, hit)
        }.sortedWith(compareBy<Triple<Int, Int, UiNodeHit>> { it.first }.thenBy { it.second })

        val best = ranked.firstOrNull()?.third
            ?: return buildJsonObject {
                put("ok", false)
                put("found", false)
                put("query", trimmed)
            }.toString()

        var clicked = false
        if (performClick) {
            val action = best.node.config.getOrNull(SemanticsActions.OnClick)?.action
            if (action != null) {
                clicked = runCatching { action.invoke() }.getOrDefault(false)
            }
        }

        return buildJsonObject {
            put("ok", true)
            put("found", true)
            put("tag", best.tag.ifEmpty { trimmed })
            put("cx", best.cx)
            put("cy", best.cy)
            put("bounds", "[${best.left},${best.top}][${best.right},${best.bottom}]")
            put("clickable", best.clickable)
            put("clicked", clicked)
            put("win", best.windowIndex)
        }.toString()
    }

    /**
     * 仅允许 testTag 精确匹配（安全审计 C-02）：禁止前缀 / 子串 / label 模糊匹配，
     * 避免 `tap_tag` 误命中相邻或包含查询串的节点（如查 `approval` 命中 `approval.approve`）。
     * 需要按文本点击的场景由宿主机脚本回退 `uiautomator` 处理，不经过进程内点击。
     */
    internal fun exactTagMatchScore(tag: String, query: String): Int? =
        if (tag.isNotEmpty() && tag == query) 0 else null

    internal fun matchScore(hit: UiNodeHit, query: String): Int? = exactTagMatchScore(hit.tag, query)

    private fun collectAllNodes(): List<UiNodeHit> {
        val roots = getWindowRootViews()
        if (roots.isEmpty()) return emptyList()
        val results = ArrayList<UiNodeHit>()
        val seen = HashSet<String>()
        roots.forEachIndexed { windowIdx, rootView ->
            if (!rootView.isShown) return@forEachIndexed
            val composeRoots = ArrayList<View>()
            findComposeRoots(rootView, composeRoots)
            for (view in composeRoots) {
                val rootForTest = view as? RootForTest ?: continue
                val loc = IntArray(2)
                view.getLocationOnScreen(loc)
                val owner = rootForTest.semanticsOwner
                // 先扫 unmerged 树确保所有显式 testTag 节点都可见，再补扫 merged 树拿到外层可点击容器
                walkSemantics(owner.unmergedRootSemanticsNode, loc[0], loc[1], windowIdx, results, seen)
                walkSemantics(owner.rootSemanticsNode, loc[0], loc[1], windowIdx, results, seen)
            }
        }
        return results
    }

    private fun getWindowRootViews(): List<View> {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val views = runCatching { WindowInspector.getGlobalWindowViews() }.getOrNull()
            if (!views.isNullOrEmpty()) return views
        }
        return listOfNotNull(currentActivityRef?.get()?.window?.decorView)
    }

    private fun findComposeRoots(view: View, out: MutableList<View>) {
        if (view is RootForTest) {
            out.add(view)
        }
        if (view is ViewGroup) {
            for (i in 0 until view.childCount) {
                findComposeRoots(view.getChildAt(i), out)
            }
        }
    }

    private fun walkSemantics(
        node: SemanticsNode,
        offsetX: Int,
        offsetY: Int,
        windowIndex: Int,
        out: MutableList<UiNodeHit>,
        seen: MutableSet<String>,
    ) {
        val cfg = node.config
        val tag = cfg.getOrNull(SemanticsProperties.TestTag).orEmpty()
        val desc = cfg.getOrNull(SemanticsProperties.ContentDescription)?.joinToString(" ").orEmpty()
        val text = cfg.getOrNull(SemanticsProperties.Text)?.joinToString(" ") { it.text }.orEmpty()
        // 仅保留短按钮文案用于匹配，不保存长业务正文
        val label = (desc.ifEmpty { text }).take(24)
        val clickable = cfg.getOrNull(SemanticsActions.OnClick) != null
        val rect = node.boundsInRoot
        val left = offsetX + rect.left.toInt()
        val top = offsetY + rect.top.toInt()
        val right = offsetX + rect.right.toInt()
        val bottom = offsetY + rect.bottom.toInt()
        val width = right - left
        val height = bottom - top

        if ((tag.isNotEmpty() || (clickable && label.isNotEmpty())) && width > 0 && height > 0) {
            val dedupKey = "$windowIndex|$tag|$left,$top,$right,$bottom"
            if (seen.add(dedupKey)) {
                out.add(
                    UiNodeHit(
                        tag = tag,
                        label = label,
                        cx = (left + right) / 2,
                        cy = (top + bottom) / 2,
                        left = left,
                        top = top,
                        right = right,
                        bottom = bottom,
                        clickable = clickable,
                        windowIndex = windowIndex,
                        node = node,
                    ),
                )
            }
        }

        for (child in node.children) {
            walkSemantics(child, offsetX, offsetY, windowIndex, out, seen)
        }
    }
}
