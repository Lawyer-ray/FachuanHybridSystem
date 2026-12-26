package top.xlaw.fachuan.ui.pdf

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** [PdfPageLru] 的 JVM 单测：容量上限、LRU 淘汰顺序、覆盖不淘汰、清空。 */
class PdfPageLruTest {
    @Test
    fun evictsLeastRecentlyUsedBeyondCapacity() {
        val lru = PdfPageLru<Int, String>(maxEntries = 3)
        assertTrue(lru.put(1, "a").isEmpty())
        assertTrue(lru.put(2, "b").isEmpty())
        assertTrue(lru.put(3, "c").isEmpty())
        // 访问 1 使其变最近
        assertEquals("a", lru.get(1))
        val evicted = lru.put(4, "d")
        assertEquals(listOf("b"), evicted)
        assertEquals(3, lru.size)
        assertEquals(listOf(3, 1, 4), lru.keys())
        assertNull(lru.get(2))
    }

    @Test
    fun overwritingExistingKeyDoesNotEvict() {
        val lru = PdfPageLru<Int, String>(maxEntries = 2)
        lru.put(1, "a")
        lru.put(2, "b")
        val evicted = lru.put(1, "a2")
        assertTrue(evicted.isEmpty())
        assertEquals(2, lru.size)
        assertEquals("a2", lru.get(1))
        assertEquals("b", lru.get(2))
    }

    @Test
    fun evictionReturnsAllOverflowWhenCapacityIsOne() {
        val lru = PdfPageLru<Int, String>(maxEntries = 1)
        lru.put(1, "a")
        assertEquals(listOf("a"), lru.put(2, "b"))
        assertEquals(1, lru.size)
    }

    @Test
    fun clearReturnsAllValuesAndResets() {
        val lru = PdfPageLru<Int, String>(maxEntries = 3)
        lru.put(1, "a")
        lru.put(2, "b")
        val cleared = lru.clear()
        assertEquals(setOf("a", "b"), cleared.toSet())
        assertEquals(0, lru.size)
        assertNull(lru.get(1))
    }

    @Test
    fun removeReturnsValueAndAllowsSubsequentInsert() {
        val lru = PdfPageLru<Int, String>(maxEntries = 2)
        lru.put(1, "a")
        lru.put(2, "b")
        assertEquals("a", lru.remove(1))
        assertNull(lru.remove(1))
        assertEquals(1, lru.size)
        assertTrue(lru.put(3, "c").isEmpty())
        assertEquals(listOf(2, 3), lru.keys())
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsNonPositiveCapacity() {
        PdfPageLru<Int, String>(0)
    }
}
