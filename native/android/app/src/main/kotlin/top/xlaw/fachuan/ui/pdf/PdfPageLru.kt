package top.xlaw.fachuan.ui.pdf

/**
 * 极简定长 LRU（按访问顺序淘汰最久未用项），纯 JVM 实现、无 Android/Compose 依赖，便于单测。
 *
 * 供 PDF 预览持有最近渲染的少数几页 [androidx.compose.ui.graphics.ImageBitmap]：被淘汰的旧值由
 * 调用方负责释放（Compose Android 实现下即解除引用交给 GC，避免在 Image 仍可能绘制时提前 recycle）。
 */
class PdfPageLru<K : Any, V : Any>(private val maxEntries: Int) {
    init {
        require(maxEntries > 0) { "maxEntries must be > 0" }
    }

    private val map = LinkedHashMap<K, V>(maxEntries, 0.75f, true)
    private val evicted = ArrayList<V>(1)

    val size: Int
        get() = map.size

    fun get(key: K): V? = map[key]

    /** 写入并返回因超出容量被淘汰的旧值；覆盖已有 key 不触发淘汰。 */
    fun put(key: K, value: V): List<V> {
        val overwriting = map.containsKey(key)
        map[key] = value
        if (overwriting || map.size <= maxEntries) return emptyList()
        evicted.clear()
        val iterator = map.entries.iterator()
        while (map.size > maxEntries && iterator.hasNext()) {
            val entry = iterator.next()
            if (entry.key != key) {
                evicted += entry.value
                iterator.remove()
            }
        }
        return evicted.toList()
    }

    fun remove(key: K): V? = map.remove(key)

    /** 清空并返回全部缓存值（供 DisposableEffect 释放引用）。 */
    fun clear(): List<V> {
        val values = map.values.toList()
        map.clear()
        return values
    }

    fun keys(): List<K> = map.keys.toList()
}
