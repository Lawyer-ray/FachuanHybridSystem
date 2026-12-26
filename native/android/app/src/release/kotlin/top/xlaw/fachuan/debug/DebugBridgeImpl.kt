package top.xlaw.fachuan.debug

/** Release 变体空实现：编译期完全剥离调试命令、面板、模拟注入与网络记录器。 */
internal fun createDebugBridge(): DebugBridge = object : DebugBridge {}
