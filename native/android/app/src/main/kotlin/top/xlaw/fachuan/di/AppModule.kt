package top.xlaw.fachuan.di

import org.koin.android.ext.koin.androidContext
import org.koin.core.module.dsl.viewModelOf
import org.koin.dsl.module
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.TokenStore
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import top.xlaw.fachuan.data.db.FachuanDatabase
import top.xlaw.fachuan.data.db.RecentSessionDao
import top.xlaw.fachuan.data.db.RecentSessionRepository
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.auth.LoginViewModel

/**
 * Koin 根模块（REVIEW §3：AppModule / NetworkModule / DataModule / ViewModelModule 按阶段拆）。
 *
 * Phase 1 装配：配置、Room3（v2 字段级加密缓存）、Keystore 加密、TokenStore/DraftStorage（dataModule）、
 * AuthManager（单飞 refresh + epoch）、ApiClient（OkHttp + SSE）、AppSessionStore（ViewModel）。
 */
val appModule =
    module {
        includes(dataModule)

        single { AppConfig.fromBuildConfig() }
        single<CryptoProvider> { KeystoreCryptoProvider(androidContext()) }
        single { FachuanDatabase.build(androidContext()) }
        single<RecentSessionDao> { get<FachuanDatabase>().recentSessionDao() }
        single { RecentSessionRepository(get(), get()) }

        single { AuthManager(store = get<TokenStore>(), baseUrl = get<AppConfig>().apiBaseUrl) }
        single { ApiClient(baseUrl = get<AppConfig>().apiBaseUrl, auth = get<AuthManager>()) }

        single {
            AppSessionStore(
                auth = get<AuthManager>(),
                api = get<ApiClient>(),
                draftStorage = get<DraftStorage>(),
            )
        }

        viewModelOf(::LoginViewModel)
    }
