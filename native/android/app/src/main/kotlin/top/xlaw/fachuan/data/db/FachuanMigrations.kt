package top.xlaw.fachuan.data.db

import androidx.room3.migration.Migration
import androidx.sqlite.SQLiteConnection
import androidx.sqlite.execSQL

/**
 * Room 3 数据库迁移（REVIEW §2.3：Room 3.0.3 + 字段级 Keystore AES-GCM 加密；§3 `data/db`）。
 *
 * 1 → 2：新增会话/历史缓存两张表，密文列与 Room KSP 生成的实体建表语句逐列一致（`exportSchema = true`）。
 * `androidx.sqlite` 2.7.1 的 [SQLiteConnection] 只有 `prepare(sql)` / `inTransaction()` / `close()`；
 * 建表用其 Kotlin 扩展 `androidx.sqlite.execSQL`（与 Room 生成的 `*_Impl` 同一 API，无 `createStatement`）。
 */
val MIGRATION_1_2: Migration = Migration(1, 2) { connection ->
    connection.execSQL(
        "CREATE TABLE IF NOT EXISTS `cached_sessions` (" +
            "`session_id` TEXT NOT NULL, " +
            "`title_cipher` TEXT NOT NULL, " +
            "`updated_at` TEXT NOT NULL, " +
            "PRIMARY KEY(`session_id`))",
    )
    connection.execSQL(
        "CREATE TABLE IF NOT EXISTS `cached_messages` (" +
            "`session_id` TEXT NOT NULL, " +
            "`message_id` INTEGER NOT NULL, " +
            "`content_cipher` TEXT NOT NULL, " +
            "`role` TEXT NOT NULL, " +
            "`tool_name` TEXT NOT NULL, " +
            "`metadata_cipher` TEXT NOT NULL, " +
            "`created_at` TEXT NOT NULL, " +
            "PRIMARY KEY(`session_id`, `message_id`))",
    )
}
