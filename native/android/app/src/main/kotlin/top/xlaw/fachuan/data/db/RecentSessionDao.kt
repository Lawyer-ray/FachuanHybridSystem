package top.xlaw.fachuan.data.db

import androidx.room3.Dao
import androidx.room3.Insert
import androidx.room3.OnConflictStrategy
import androidx.room3.Query
import kotlinx.coroutines.flow.Flow

@Dao
interface RecentSessionDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(session: RecentSessionEntity)

    @Query("SELECT * FROM recent_sessions ORDER BY sort_key ASC LIMIT :limit")
    suspend fun latest(limit: Int): List<RecentSessionEntity>

    @Query("SELECT * FROM recent_sessions ORDER BY sort_key ASC LIMIT :limit")
    fun observe(limit: Int): Flow<List<RecentSessionEntity>>

    @Query("DELETE FROM recent_sessions WHERE session_id = :sessionId")
    suspend fun deleteById(sessionId: String)

    @Query("DELETE FROM recent_sessions")
    suspend fun clear()
}
