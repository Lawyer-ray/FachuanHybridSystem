package top.xlaw.fachuan.di

import org.koin.android.ext.koin.androidContext
import org.koin.core.module.dsl.viewModelOf
import org.koin.dsl.module
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import top.xlaw.fachuan.data.db.FachuanDatabase
import top.xlaw.fachuan.data.db.RecentSessionDao
import top.xlaw.fachuan.data.db.RecentSessionRepository
import top.xlaw.fachuan.ui.auth.LoginViewModel

/**
 * Koin 根模块（REVIEW §3：AppModule / NetworkModule / DataModule / ViewModelModule 按阶段拆）。
 * Phase 0 只装最小可运行项：配置、Room3 数据库、Keystore 加密与仓库。
 */
val appModule =
    module {
        single { AppConfig.fromBuildConfig() }
        single<CryptoProvider> { KeystoreCryptoProvider(androidContext()) }
        single { FachuanDatabase.build(androidContext()) }
        single<RecentSessionDao> { get<FachuanDatabase>().recentSessionDao() }
        single { RecentSessionRepository(get(), get()) }
        viewModelOf(::LoginViewModel)
    }
