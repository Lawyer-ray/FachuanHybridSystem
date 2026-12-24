package top.xlaw.fachuan

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.core.view.WindowCompat
import top.xlaw.fachuan.ui.FachuanRoot

/** 单 Activity 壳（REVIEW §3 / §4）：Compose + Nav3，禁止 onBackPressed。 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.enableEdgeToEdge(window)
        setContent { FachuanRoot() }
    }
}
