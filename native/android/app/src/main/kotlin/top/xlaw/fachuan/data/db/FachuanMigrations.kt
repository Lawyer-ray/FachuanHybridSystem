package top.xlaw.fachuan.data.db

import androidx.room3.migration.Migration
import androidx.sqlite.SQLiteConnection
import androidx.sqlite.execSQL
import top.xlaw.fachuan.data.cache.LEGACY_CACHE_ACCOUNT_ID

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

/**
 * 2 → 3：新增字段级加密的法院短信本地队列表 `court_sms_queue` 及 `dedup_hash` 唯一索引。
 */
val MIGRATION_2_3: Migration = Migration(2, 3) { connection ->
    connection.execSQL(
        "CREATE TABLE IF NOT EXISTS `court_sms_queue` (" +
            "`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, " +
            "`dedup_hash` TEXT NOT NULL, " +
            "`system_sms_id` INTEGER NOT NULL, " +
            "`sender_cipher` TEXT NOT NULL, " +
            "`content_cipher` TEXT NOT NULL, " +
            "`match_reason` TEXT NOT NULL, " +
            "`received_at_ms` INTEGER NOT NULL, " +
            "`status` TEXT NOT NULL, " +
            "`remote_sms_id` INTEGER, " +
            "`retry_count` INTEGER NOT NULL, " +
            "`last_error` TEXT NOT NULL, " +
            "`created_at_ms` INTEGER NOT NULL, " +
            "`updated_at_ms` INTEGER NOT NULL)",
    )
    connection.execSQL(
        "CREATE UNIQUE INDEX IF NOT EXISTS `index_court_sms_queue_dedup_hash` " +
            "ON `court_sms_queue` (`dedup_hash`)",
    )
}

/**
 * 3 → 4：会话/历史缓存表加 `account_id` 账号命名空间列并进入主键（安全审计 C-01「换号后 Room 缓存串号」）。
 *
 * SQLite 不支持 `ALTER TABLE` 改主键，只能重建表 + 迁数据：
 * - 旧行（无账号归属）统一迁入保留命名空间 [LEGACY_CACHE_ACCOUNT_ID]（`__legacy__`），任何真实账号的
 *   `acct-<hash>` 命名空间都读不到，直到被 `clearAll()` / `clearAccount("__legacy__")` 清理；
 * - `cached_sessions` 主键改为 `(account_id, session_id)` 并补 `account_id` 索引；
 * - `cached_messages` 主键改为 `(account_id, session_id, message_id)`；
 * - 列顺序与 Room 3.0.3 KSP 由实体生成的建表语句逐列一致（`schemas/.../4.json` 为导出基线）。
 */
val MIGRATION_3_4: Migration = Migration(3, 4) { connection ->
    val legacy = "'$LEGACY_CACHE_ACCOUNT_ID'"
    connection.execSQL(
        "CREATE TABLE IF NOT EXISTS `cached_sessions_new` (" +
            "`account_id` TEXT NOT NULL, " +
            "`session_id` TEXT NOT NULL, " +
            "`title_cipher` TEXT NOT NULL, " +
            "`updated_at` TEXT NOT NULL, " +
            "PRIMARY KEY(`account_id`, `session_id`))",
    )
    connection.execSQL(
        "INSERT OR REPLACE INTO `cached_sessions_new` (`account_id`, `session_id`, `title_cipher`, `updated_at`) " +
            "SELECT $legacy, `session_id`, `title_cipher`, `updated_at` FROM `cached_sessions`",
    )
    connection.execSQL("DROP TABLE `cached_sessions`")
    connection.execSQL("ALTER TABLE `cached_sessions_new` RENAME TO `cached_sessions`")
    connection.execSQL(
        "CREATE INDEX IF NOT EXISTS `index_cached_sessions_account_id` " +
            "ON `cached_sessions` (`account_id`)",
    )

    connection.execSQL(
        "CREATE TABLE IF NOT EXISTS `cached_messages_new` (" +
            "`account_id` TEXT NOT NULL, " +
            "`session_id` TEXT NOT NULL, " +
            "`message_id` INTEGER NOT NULL, " +
            "`content_cipher` TEXT NOT NULL, " +
            "`role` TEXT NOT NULL, " +
            "`tool_name` TEXT NOT NULL, " +
            "`metadata_cipher` TEXT NOT NULL, " +
            "`created_at` TEXT NOT NULL, " +
            "PRIMARY KEY(`account_id`, `session_id`, `message_id`))",
    )
    connection.execSQL(
        "INSERT OR REPLACE INTO `cached_messages_new` " +
            "(`account_id`, `session_id`, `message_id`, `content_cipher`, `role`, `tool_name`, " +
            "`metadata_cipher`, `created_at`) " +
            "SELECT $legacy, `session_id`, `message_id`, `content_cipher`, `role`, `tool_name`, " +
            "`metadata_cipher`, `created_at` FROM `cached_messages`",
    )
    connection.execSQL("DROP TABLE `cached_messages`")
    connection.execSQL("ALTER TABLE `cached_messages_new` RENAME TO `cached_messages`")
}
