package top.xlaw.fachuan.data.db

import android.content.Context
import androidx.room3.Database
import androidx.room3.Room
import androidx.room3.RoomDatabase
import top.xlaw.fachuan.data.cache.CachedMessageEntity
import top.xlaw.fachuan.data.cache.CachedSessionEntity
import top.xlaw.fachuan.data.cache.SessionCacheDao
import top.xlaw.fachuan.sms.CourtSmsQueueDao
import top.xlaw.fachuan.sms.CourtSmsQueueEntity

/**
 * Room 3.0.3 数据库（REVIEW §2.3：`androidx.room3`，仅 KSP，仅协程 API，`exportSchema = true`）。
 *
 * - version 2：字段级加密缓存表 `cached_sessions` / `cached_messages`（[MIGRATION_1_2]）；
 * - version 3：字段级加密法院短信队列表 `court_sms_queue`（[MIGRATION_2_3]）；
 * - version 4：会话/历史缓存表加 `account_id` 账号命名空间列并进入主键（[MIGRATION_3_4]，安全审计 C-01）。
 */
@Database(
    entities = [
        RecentSessionEntity::class,
        CachedSessionEntity::class,
        CachedMessageEntity::class,
        CourtSmsQueueEntity::class,
    ],
    version = 4,
    exportSchema = true,
)
abstract class FachuanDatabase : RoomDatabase() {
    abstract fun recentSessionDao(): RecentSessionDao

    abstract fun sessionCacheDao(): SessionCacheDao

    abstract fun courtSmsQueueDao(): CourtSmsQueueDao

    companion object {
        private const val DATABASE_NAME = "fachuan.db"

        fun build(context: Context): FachuanDatabase = Room
            .databaseBuilder(
                context.applicationContext,
                FachuanDatabase::class.java,
                DATABASE_NAME,
            ).addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4)
            .build()
    }
}
