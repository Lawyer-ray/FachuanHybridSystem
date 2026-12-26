package top.xlaw.fachuan.di

import org.koin.android.ext.koin.androidContext
import org.koin.dsl.module
import top.xlaw.fachuan.core.auth.TokenStore
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.data.auth.TokenStoreKeystore
import top.xlaw.fachuan.data.cache.SessionCacheRepository
import top.xlaw.fachuan.data.db.FachuanDatabase
import top.xlaw.fachuan.data.draft.EncryptedDraftStorage
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.sms.CourtSmsRepository

/**
 * 数据层 Koin 模块（REVIEW §2.3 存储/加密/DI；§3 `di/` 按 AppModule / NetworkModule / DataModule /
 * ViewModelModule 拆分）。
 *
 * 装配 4 个 single，`CryptoProvider` 与 `FachuanDatabase` 复用现有 `appModule` 的注册（不重复声明）：
 * - [TokenStore] → [TokenStoreKeystore]（Keystore AES-GCM 加密原子文件）
 * - [DraftStorage] → [EncryptedDraftStorage]（按账号隔离的加密草稿文件）
 * - [SettingsStore]（DataStore Preferences 1.3.0 轻量偏好）
 * - [SessionCacheRepository]（Room 3 字段级加密会话/历史缓存）
 */
val dataModule =
    module {
        single<TokenStore> { TokenStoreKeystore(androidContext(), get<CryptoProvider>()) }
        single<DraftStorage> { EncryptedDraftStorage(androidContext(), get<CryptoProvider>()) }
        single { SettingsStore(androidContext()) }
        single { SessionCacheRepository(get<FachuanDatabase>().sessionCacheDao(), get<CryptoProvider>()) }
        single { CourtSmsRepository(get<FachuanDatabase>().courtSmsQueueDao(), get<CryptoProvider>()) }
    }
