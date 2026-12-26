package top.xlaw.fachuan.data.settings

/**
 * Bot 页「后端引擎 / 模型 / 思考强度」选择与 [AppSettings] 默认值之间的纯同步规则（F-08 / X8）。
 *
 * `AppSessionStore` 的 `selectedBackend/selectedModel/selectedThinkingLevel` 只活在内存里，
 * 进程重启即回到后端默认值。设置页与 Bot 页通过 [SettingsStore] 的 `defaultAgentKind /
 * defaultModel / defaultThinkingLevel` 记住用户上次选择：启动时回填到 store，用户改动时写回设置。
 *
 * 两条纯规则：
 * - [DefaultsSync.computeApply]：设置 → store 的初始选择（只回填与当前值不同的字段，不覆盖用户已选值）；
 * - [DefaultsSync.computeWriteBack]：store 选择变化 → 设置补丁（区分「用户选择」与 `loadBackends` 的自动填充）。
 */
data class ModelSelectionSnapshot(
    val backend: String? = null,
    val model: String? = null,
    val thinkingLevel: String = "",
)

/** 设置里存储的默认选择。 */
data class StoredDefaults(val agentKind: String, val model: String?, val thinkingLevel: String)

/** 一次需要回填到 store 的初始选择（字段为 null 表示无需改动该维度）。 */
data class DefaultsApply(val backend: String? = null, val model: String? = null, val thinkingLevel: String? = null) {
    val isEmpty: Boolean get() = backend == null && model == null && thinkingLevel == null
}

/** 写回 [SettingsStore] 的计算结果。 */
data class DefaultsWriteBack(val agentKind: String, val model: String?, val thinkingLevel: String)

object DefaultsSync {
    /**
     * 决定启动时要把哪些设置默认值回填到 store。
     *
     * @param stored 设置里保存的默认值
     * @param current 当前 store 的内存选择
     * @param availableBackends 已加载的后端 kind 列表（空表示 `loadBackends` 尚未返回，不回填后端）
     */
    fun computeApply(
        stored: StoredDefaults,
        current: ModelSelectionSnapshot,
        availableBackends: List<String>,
    ): DefaultsApply {
        val storedModel = stored.model?.takeIf { it.isNotBlank() }
        val storedThinking = stored.thinkingLevel.takeIf { it.isNotEmpty() }
        val switchBackend = stored.agentKind.isNotBlank() &&
            stored.agentKind in availableBackends &&
            stored.agentKind != current.backend
        if (switchBackend) {
            // 切后端会重置模型/思考为后端默认，必须把记住的 model/thinking 一并回填（哪怕与旧值相同）。
            return DefaultsApply(
                backend = stored.agentKind,
                model = storedModel,
                thinkingLevel = storedThinking,
            )
        }
        val model = storedModel?.takeIf { it != current.model }
        val thinking = storedThinking?.takeIf { it != current.thinkingLevel }
        return DefaultsApply(backend = null, model = model, thinkingLevel = thinking)
    }

    /**
     * 比较相邻两次 store 选择快照，算出要写回设置的默认值；无变化返回 null。
     *
     * 区分自动填充与用户选择的规则：
     * - `backend`：仅在之前已有后端且这次切换了时写回（首次 `loadBackends` 自动选中不回写）；
     * - `model`：`previous.backend == null` 时的 `null → 非空` 是 `loadBackends` 自动填默认模型，不回写；
     *   后端已确定后的任何模型变化（含用户选「默认模型」清空、或「默认模型→具体模型」）都回写；
     * - `thinkingLevel`：变化即回写（后端不会自动填充思考等级）。
     */
    fun computeWriteBack(
        previous: ModelSelectionSnapshot,
        current: ModelSelectionSnapshot,
        stored: StoredDefaults,
    ): DefaultsWriteBack? {
        val backendChanged = previous.backend != null &&
            current.backend != null &&
            current.backend != previous.backend
        val prevModel = previous.model?.takeIf { it.isNotBlank() }
        val curModel = current.model?.takeIf { it.isNotBlank() }
        // 首次 loadBackends 自动选中后端并填默认模型：这不是用户选择，不能写回设置。
        val modelAutoFilled = previous.backend == null && prevModel == null && curModel != null
        val modelChanged = curModel != prevModel && !modelAutoFilled
        val thinkingChanged = current.thinkingLevel != previous.thinkingLevel
        if (!backendChanged && !modelChanged && !thinkingChanged) return null
        val next = DefaultsWriteBack(
            agentKind = if (backendChanged) current.backend ?: stored.agentKind else stored.agentKind,
            model = if (modelChanged) curModel else stored.model,
            thinkingLevel = if (thinkingChanged) current.thinkingLevel else stored.thinkingLevel,
        )
        val unchanged = next.agentKind == stored.agentKind &&
            next.model == stored.model &&
            next.thinkingLevel == stored.thinkingLevel
        return if (unchanged) null else next
    }

    /** 设置里保存的默认值 → 可读展示文案（设置页只读摘要）。 */
    fun summary(stored: StoredDefaults): String {
        val model = stored.model?.takeIf { it.isNotBlank() } ?: "跟随后端默认"
        val thinking = stored.thinkingLevel.ifBlank { "默认" }
        return "$model · 思考强度 $thinking"
    }
}
