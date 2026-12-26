pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode = RepositoriesMode.FAIL_ON_PROJECT_REPOS
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
    }
}

rootProject.name = "FachuanAndroid"
enableFeaturePreview("TYPESAFE_PROJECT_ACCESSORS")

include(":core")
include(":app")
include(":baselineprofile")
include(":macrobenchmark")

check(JavaVersion.current().isCompatibleWith(JavaVersion.VERSION_17)) {
    "Fachuan Android requires JDK 17+ but is using JDK ${JavaVersion.current()} (${System.getProperty("java.home")})"
}
