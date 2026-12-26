package top.xlaw.fachuan.data.db

import androidx.room3.RoomOpenDelegate
import androidx.sqlite.SQLiteConnection
import androidx.sqlite.SQLiteStatement
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.data.cache.LEGACY_CACHE_ACCOUNT_ID
import java.io.File
import java.sql.Connection
import java.sql.DriverManager
import java.sql.PreparedStatement
import java.sql.ResultSet

/**
 * Room v3 → v4 迁移单测（安全审计 C-01「会话/历史缓存按账号命名空间隔离」）。
 *
 * 纯 JVM（`org.xerial:sqlite-jdbc` 仅 testImplementation，不新增 Android 运行时依赖、不依赖 Robolectric
 * 的 android-all 离线包）：用真实 SQLite 按 `schemas/.../3.json` 的建表语句造 v3 库并塞入旧缓存行，
 * 通过最小 [SQLiteConnection] 适配器把 JDBC 连接交给 Room 的 `Migration`，执行 [MIGRATION_3_4] 后核对：
 * 1. 旧会话/历史行全部保留并迁入保留命名空间 [LEGACY_CACHE_ACCOUNT_ID]（不丢数据、不被任何真实账号读到）；
 * 2. 新表结构列/主键/索引与 Room v4 实体一致（用 KSP 生成的 `FachuanDatabase_Impl` 的
 *    `RoomOpenDelegate.onValidateSchema` 做权威校验，等价于 `MigrationTestHelper.runMigrationsAndValidate`
 *    的 schema 校验部分，不需要 `android-all`）；
 * 3. 同 `session_id` 在两个真实账号下可并存不冲突（`INSERT OR REPLACE` 不互相覆盖），
 *    `account_id` 过滤查询只返回本账号行。
 *
 * 说明：`sqlite-jdbc`（3.50.3.0，与本机 Gradle 缓存里 Room 编译器所用同版本）是 test-only 依赖，
 * 让迁移在无模拟器/无 Robolectric 离线包的单测门禁里也能被真实 SQLite 执行验证。
 */
class FachuanMigration3To4Test {
    /** 与 `app/schemas/top.xlaw.fachuan.data.db.FachuanDatabase/3.json` 的 `createSql` 同构的 v3 基线。 */
    private val schema3 = listOf(
        "CREATE TABLE IF NOT EXISTS `recent_sessions` (`session_id` TEXT NOT NULL, " +
            "`title_cipher` TEXT NOT NULL, `updated_at` INTEGER NOT NULL, `sort_key` TEXT NOT NULL, " +
            "PRIMARY KEY(`session_id`))",
        "CREATE TABLE IF NOT EXISTS `cached_sessions` (`session_id` TEXT NOT NULL, " +
            "`title_cipher` TEXT NOT NULL, `updated_at` TEXT NOT NULL, PRIMARY KEY(`session_id`))",
        "CREATE TABLE IF NOT EXISTS `cached_messages` (`session_id` TEXT NOT NULL, " +
            "`message_id` INTEGER NOT NULL, `content_cipher` TEXT NOT NULL, `role` TEXT NOT NULL, " +
            "`tool_name` TEXT NOT NULL, `metadata_cipher` TEXT NOT NULL, `created_at` TEXT NOT NULL, " +
            "PRIMARY KEY(`session_id`, `message_id`))",
        "CREATE TABLE IF NOT EXISTS `court_sms_queue` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, " +
            "`dedup_hash` TEXT NOT NULL, `system_sms_id` INTEGER NOT NULL, `sender_cipher` TEXT NOT NULL, " +
            "`content_cipher` TEXT NOT NULL, `match_reason` TEXT NOT NULL, `received_at_ms` INTEGER NOT NULL, " +
            "`status` TEXT NOT NULL, `remote_sms_id` INTEGER, `retry_count` INTEGER NOT NULL, " +
            "`last_error` TEXT NOT NULL, `created_at_ms` INTEGER NOT NULL, `updated_at_ms` INTEGER NOT NULL)",
        "CREATE UNIQUE INDEX IF NOT EXISTS `index_court_sms_queue_dedup_hash` " +
            "ON `court_sms_queue` (`dedup_hash`)",
    )

    /**
     * JDBC [Connection] → `androidx.sqlite.SQLiteConnection` 最小适配器（覆盖 Room `Migration` /
     * `RoomOpenDelegate.onValidateSchema` 用到的全部调用：`execSQL`、`TableInfo.read` 的 PRAGMA 查询）。
     */
    private class JdbcSQLiteConnection(val jdbc: Connection) : SQLiteConnection {
        override fun inTransaction(): Boolean = !jdbc.autoCommit

        override fun prepare(sql: String): SQLiteStatement = JdbcSQLiteStatement(jdbc.prepareStatement(sql))

        override fun close() = jdbc.close()
    }

    private class JdbcSQLiteStatement(private val stmt: PreparedStatement) : SQLiteStatement {
        private var executed = false
        private var resultSet: ResultSet? = null

        override fun bindBlob(index: Int, value: ByteArray) = stmt.setBytes(index, value)
        override fun bindDouble(index: Int, value: Double) = stmt.setDouble(index, value)
        override fun bindLong(index: Int, value: Long) = stmt.setLong(index, value)
        override fun bindText(index: Int, value: String) = stmt.setString(index, value)
        override fun bindNull(index: Int) = stmt.setObject(index, null)

        override fun getBlob(index: Int): ByteArray = rs().getBytes(index + 1) ?: ByteArray(0)
        override fun getDouble(index: Int): Double = rs().getDouble(index + 1)
        override fun getLong(index: Int): Long = rs().getLong(index + 1)
        override fun getText(index: Int): String = rs().getString(index + 1).orEmpty()
        override fun isNull(index: Int): Boolean = rs().getObject(index + 1) == null
        override fun getColumnCount(): Int = rs().metaData.columnCount
        override fun getColumnName(index: Int): String = rs().metaData.getColumnName(index + 1)
        override fun getColumnType(index: Int): Int {
            val value = rs().getObject(index + 1) ?: return 5
            return when (value) {
                is Long, is Int -> 1
                is Double, is Float -> 2
                is ByteArray -> 4
                else -> 3
            }
        }

        override fun step(): Boolean {
            if (!executed) {
                executed = true
                if (stmt.execute()) resultSet = stmt.resultSet
            }
            val set = resultSet ?: return false
            return set.next()
        }

        private fun ensureExecuted() {
            if (executed) return
            executed = true
            if (stmt.execute()) resultSet = stmt.resultSet
        }

        override fun reset() {
            resultSet?.close()
            resultSet = null
            executed = false
        }

        override fun clearBindings() = stmt.clearParameters()

        override fun close() {
            resultSet?.close()
            stmt.close()
        }

        private fun rs(): ResultSet {
            ensureExecuted()
            return resultSet ?: error("statement 不是查询")
        }
    }

    private fun withV3Database(block: (Connection, SQLiteConnection) -> Unit) {
        val file = File.createTempFile("fachuan-migration-3-4-", ".db")
        file.delete()
        val jdbc = DriverManager.getConnection("jdbc:sqlite:${file.absolutePath}")
        try {
            jdbc.createStatement().use { stmt ->
                for (sql in schema3) stmt.execute(sql)
            }
            block(jdbc, JdbcSQLiteConnection(jdbc))
        } finally {
            try {
                jdbc.close()
            } catch (_: Exception) {
            }
            file.delete()
            File("${file.absolutePath}-journal").delete()
        }
    }

    private fun Connection.execute(sql: String) {
        createStatement().use { it.execute(sql) }
    }

    private fun Connection.tableSql(table: String): String? = createStatement().use { stmt ->
        stmt.executeQuery("SELECT sql FROM sqlite_master WHERE type='table' AND name='$table'").use { rs ->
            if (rs.next()) rs.getString(1) else null
        }
    }

    private fun Connection.indexNames(table: String): Set<String> = createStatement().use { stmt ->
        stmt.executeQuery(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='$table' AND sql IS NOT NULL",
        ).use { rs ->
            val names = LinkedHashSet<String>()
            while (rs.next()) names.add(rs.getString(1))
            names
        }
    }

    private fun Connection.queryRows(sql: String): List<List<Any?>> = createStatement().use { stmt ->
        stmt.executeQuery(sql).use { rs ->
            val cols = rs.metaData.columnCount
            val rows = ArrayList<List<Any?>>()
            while (rs.next()) rows.add((1..cols).map { rs.getObject(it) })
            rows
        }
    }

    @Test
    fun migration3To4PreservesLegacyRowsUnderReservedNamespace() = withV3Database { jdbc, connection ->
        jdbc.execute(
            "INSERT INTO cached_sessions (session_id, title_cipher, updated_at) " +
                "VALUES ('sess-old', 'cipher-title-old', '2026-12-26T10:00:00Z')",
        )
        jdbc.execute(
            "INSERT INTO cached_messages (session_id, message_id, content_cipher, role, tool_name, " +
                "metadata_cipher, created_at) VALUES " +
                "('sess-old', 1, 'cipher-content-1', '', '', 'cipher-meta-1', ''), " +
                "('sess-old', 2, 'cipher-content-2', '', '', 'cipher-meta-2', '')",
        )

        runBlocking { MIGRATION_3_4.migrate(connection) }

        assertEquals(
            listOf(listOf(LEGACY_CACHE_ACCOUNT_ID, "sess-old", "cipher-title-old", "2026-12-26T10:00:00Z")),
            jdbc.queryRows("SELECT account_id, session_id, title_cipher, updated_at FROM cached_sessions"),
        )
        assertEquals(
            listOf(
                listOf(LEGACY_CACHE_ACCOUNT_ID, "sess-old", 1),
                listOf(LEGACY_CACHE_ACCOUNT_ID, "sess-old", 2),
            ),
            jdbc.queryRows("SELECT account_id, session_id, message_id FROM cached_messages ORDER BY message_id"),
        )
        // 其它表（法院短信队列 / 最近会话）不受影响
        assertEquals(0, jdbc.queryRows("SELECT COUNT(*) FROM court_sms_queue").single().single())
        assertEquals(0, jdbc.queryRows("SELECT COUNT(*) FROM recent_sessions").single().single())
        assertNotNull(jdbc.tableSql("recent_sessions"))
        assertNotNull(jdbc.tableSql("court_sms_queue"))
    }

    @Test
    fun migration3To4ProducesSchemaMatchingRoomV4EntityValidation() = withV3Database { jdbc, connection ->
        runBlocking { MIGRATION_3_4.migrate(connection) }

        // 临时表不残留；account_id 查询索引存在
        assertEquals(setOf("index_cached_sessions_account_id"), jdbc.indexNames("cached_sessions"))
        assertTrue(jdbc.tableSql("cached_sessions_new") == null)
        assertTrue(jdbc.tableSql("cached_messages_new") == null)

        // 用 Room KSP 生成的 v4 RoomOpenDelegate 做权威 schema 校验（列/主键位置/索引与实体逐项一致）。
        val implClass = Class.forName("top.xlaw.fachuan.data.db.FachuanDatabase_Impl")
        val impl = implClass.getDeclaredConstructor().newInstance()
        val createDelegate = implClass.getDeclaredMethod("createOpenDelegate")
        createDelegate.isAccessible = true
        val delegate = createDelegate.invoke(impl) as RoomOpenDelegate
        val result = runBlocking { delegate.onValidateSchema(connection) }
        assertTrue("迁移后的表结构应与 Room v4 实体一致:\n${result.expectedFoundMsg}", result.isValid)
    }

    @Test
    fun migratedDatabaseAcceptsPerAccountRowsWithoutOverwritingEachOther() = withV3Database { jdbc, connection ->
        jdbc.execute(
            "INSERT INTO cached_sessions (session_id, title_cipher, updated_at) " +
                "VALUES ('shared', 'legacy-cipher', '2026-12-26T10:00:00Z')",
        )

        runBlocking { MIGRATION_3_4.migrate(connection) }

        val accountA = "acct-aaaaaaaaaaaaaaaa"
        val accountB = "acct-bbbbbbbbbbbbbbbb"
        jdbc.execute(
            "INSERT OR REPLACE INTO cached_sessions (account_id, session_id, title_cipher, updated_at) " +
                "VALUES ('$accountA', 'shared', 'cipher-a', '2026-12-26T11:00:00Z')",
        )
        jdbc.execute(
            "INSERT OR REPLACE INTO cached_sessions (account_id, session_id, title_cipher, updated_at) " +
                "VALUES ('$accountB', 'shared', 'cipher-b', '2026-12-26T12:00:00Z')",
        )
        // 同 session_id 属不同账号：三行并存（legacy + A + B），互不覆盖
        val rows = jdbc.queryRows("SELECT account_id, title_cipher FROM cached_sessions ORDER BY account_id")
            .associate { it[0] as String to it[1] as String }
        assertEquals(3, rows.size)
        assertEquals("legacy-cipher", rows[LEGACY_CACHE_ACCOUNT_ID])
        assertEquals("cipher-a", rows[accountA])
        assertEquals("cipher-b", rows[accountB])
        // 按账号过滤只返回本账号行（跨账号读不到 legacy 或对方）
        assertEquals(
            1,
            jdbc.queryRows(
                "SELECT COUNT(*) FROM cached_sessions WHERE account_id = '$accountA' AND session_id = 'shared'",
            ).single().single(),
        )
        assertEquals(
            0,
            jdbc.queryRows(
                "SELECT COUNT(*) FROM cached_sessions WHERE account_id = 'acct-unknown' AND session_id = 'shared'",
            ).single().single(),
        )
    }
}
