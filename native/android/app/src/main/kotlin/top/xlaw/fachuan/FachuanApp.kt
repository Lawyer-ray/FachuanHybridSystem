package top.xlaw.fachuan

import android.app.Application
import org.koin.android.ext.koin.androidContext
import org.koin.android.ext.koin.androidLogger
import org.koin.core.context.startKoin
import org.koin.core.logger.Level
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.di.appModule

/** Application 入口：启动 Koin（REVIEW §2.3：Koin 4.2.2，无字节码插件）。 */
class FachuanApp : Application() {
    override fun onCreate() {
        super.onCreate()
        startKoin {
            androidLogger(if (BuildConfig.DEBUG) Level.ERROR else Level.NONE)
            androidContext(this@FachuanApp)
            modules(appModule)
        }
        appDebugBridge.onApplicationCreate(this)
    }
}
