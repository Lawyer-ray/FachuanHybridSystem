package top.xlaw.fachuan.data.db

import android.content.Context
import androidx.room3.Database
import androidx.room3.Room
import androidx.room3.RoomDatabase

/**
 * Room 3.0.3 数据库（REVIEW §2.3：`androidx.room3`，仅 KSP，仅协程 API）。
 *
 * Phase 0 只放 `recent_sessions` 一张表验证 KSP/AGP 9.4.1/Room 3 联合编译；
 * Phase 1–2 再扩 conversations/messages（字段级加密）与迁移。
 */
@Database(
    entities = [RecentSessionEntity::class],
    version = 1,
    exportSchema = true,
)
abstract class FachuanDatabase : RoomDatabase() {
    abstract fun recentSessionDao(): RecentSessionDao

    companion object {
        private const val DATABASE_NAME = "fachuan.db"

        fun build(context: Context): FachuanDatabase = Room
            .databaseBuilder(
                context.applicationContext,
                FachuanDatabase::class.java,
                DATABASE_NAME,
            ).build()
    }
}
