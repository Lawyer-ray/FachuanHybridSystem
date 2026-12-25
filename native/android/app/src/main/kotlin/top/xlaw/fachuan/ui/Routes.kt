package top.xlaw.fachuan.ui

import androidx.navigation3.runtime.NavKey
import kotlinx.serialization.Serializable

/** Navigation 3 路由（REVIEW §2.2：Nav3 1.2.2，`@Serializable` data object : NavKey）。 */
@Serializable
data object LoginRoute : NavKey

@Serializable
data object ShellRoute : NavKey
