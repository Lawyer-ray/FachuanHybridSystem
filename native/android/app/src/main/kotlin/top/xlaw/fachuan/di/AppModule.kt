package top.xlaw.fachuan.di

import android.app.NotificationManager
import android.webkit.CookieManager
import android.webkit.WebStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.koin.android.ext.koin.androidContext
import org.koin.core.module.dsl.viewModelOf
import org.koin.dsl.module
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.TokenStore
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.cache.SessionCacheRepository
import top.xlaw.fachuan.data.crypto.KeystoreCryptoProvider
import top.xlaw.fachuan.data.db.FachuanDatabase
import top.xlaw.fachuan.data.db.RecentSessionDao
import top.xlaw.fachuan.data.db.RecentSessionRepository
import top.xlaw.fachuan.data.net.WebViewCookieJar
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.notify.PendingNotifier
import top.xlaw.fachuan.push.PushRegistry
import top.xlaw.fachuan.sms.CourtSmsRepository
import top.xlaw.fachuan.sms.CourtSmsScheduler
import top.xlaw.fachuan.sms.CourtSmsSyncEngine
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.auth.LoginViewModel
import top.xlaw.fachuan.ui.shell.ShellViewModel

/**
 * Koin 根模块（REVIEW §3：AppModule / NetworkModule / DataModule / ViewModelModule 按阶段拆）。
 *
 * [AppSessionStore] 为进程级状态容器（不再继承 ViewModel，避免 Activity 重建触发 onCleared 取消协程作用域）；
 * 界面输入状态（[LoginViewModel]、[ShellViewModel]）走标准 `viewModelOf`。
 */
val appModule =
    module {
        includes(dataModule)

        single { appDebugBridge.resolveConfig(androidContext()) }
        single { WebViewCookieJar(get<AppConfig>().webOrigin) }
        single<CryptoProvider> { KeystoreCryptoProvider(androidContext()) }
        single { FachuanDatabase.build(androidContext()) }
        single<RecentSessionDao> { get<FachuanDatabase>().recentSessionDao() }
        single { RecentSessionRepository(get(), get()) }
        single {
            val ctx = androidContext()
            // 通知开关经 SettingsStore 的进程内镜像同步读取（非阻塞主线程）：用户关掉设置开关后
            // 本地通知/远程推送都不再弹出（NotifyPolicy.shouldNotify，审计 D-22 / S-06）。
            val settingsStore = get<SettingsStore>()
            PendingNotifier(ctx, ctx.getSystemService(NotificationManager::class.java)) {
                settingsStore.latest.notificationsEnabled
            }
        }

        single {
            val interceptors = appDebugBridge.networkInterceptors()
            val eventListenerFactory = appDebugBridge.eventListenerFactory()
            ApiClient.defaultClient().newBuilder().apply {
                cookieJar(get<WebViewCookieJar>())
                interceptors.forEach { addInterceptor(it) }
                eventListenerFactory?.let { eventListenerFactory(it) }
            }.build()
        }
        single {
            AuthManager(
                store = get<TokenStore>(),
                baseUrl = get<AppConfig>().apiBaseUrl,
                client = get(),
            )
        }
        single {
            ApiClient(
                baseUrl = get<AppConfig>().apiBaseUrl,
                auth = get<AuthManager>(),
                client = get(),
            )
        }
        single {
            CourtSmsSyncEngine(
                context = androidContext(),
                settingsStore = get(),
                repository = get(),
                auth = get(),
                api = get(),
                notifier = get(),
            )
        }

        single {
            val ctx = androidContext()
            val cleanupScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
            AppSessionStore(
                auth = get<AuthManager>(),
                api = get<ApiClient>(),
                draftStorage = get<DraftStorage>(),
                sessionCache = get<SessionCacheRepository>(),
                onAccountBound = { accountId -> PushRegistry.saveAccountId(ctx, accountId) },
                onCleanupPlatformState = {
                    PushRegistry.clear(ctx)
                    runCatching { CourtSmsScheduler.syncSchedule(ctx, enabled = false) }.getOrNull()
                    cleanupScope.launch {
                        runCatching { get<CourtSmsRepository>().clearAll() }
                    }
                    runCatching { get<PendingNotifier>().cancelAll() }.getOrNull()
                    runCatching {
                        CookieManager.getInstance().removeAllCookies(null)
                        CookieManager.getInstance().flush()
                        WebStorage.getInstance().deleteAllData()
                    }.getOrNull()
                },
            )
        }

        viewModelOf(::LoginViewModel)
        viewModelOf(::ShellViewModel)
    }
