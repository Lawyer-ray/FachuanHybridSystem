package top.xlaw.fachuan.data.db

import android.content.Context
import androidx.room3.Database
import androidx.room3.Room
import androidx.room3.RoomDatabase
import top.xlaw.fachuan.data.cache.CachedMessageEntity
import top.xlaw.fachuan.data.cache.CachedSessionEntity
import top.xlaw.fachuan.data.cache.SessionCacheDao

/**
 * Room 3.0.3 数据库（REVIEW §2.3：`androidx.room3`，仅 KSP，仅协程 API，`exportSchema = true`）。
 *
 * version 2 新增字段级加密缓存表 `cached_sessions` / `cached_messages`（[CachedSessionEntity] /
 * [CachedMessageEntity]），明文只留索引列；1 → 2 升级走 [MIGRATION_1_2]。
 */
@Database(
    entities = [RecentSessionEntity::class, CachedSessionEntity::class, CachedMessageEntity::class],
    version = 2,
    exportSchema = true,
)
abstract class FachuanDatabase : RoomDatabase() {
    abstract fun recentSessionDao(): RecentSessionDao

    abstract fun sessionCacheDao(): SessionCacheDao

    companion object {
        private const val DATABASE_NAME = "fachuan.db"

        fun build(context: Context): FachuanDatabase = Room
            .databaseBuilder(
                context.applicationContext,
                FachuanDatabase::class.java,
                DATABASE_NAME,
            ).addMigrations(MIGRATION_1_2)
            .build()
    }
}
