import io.github.keiyoushi.gradle.api.ContentWarning

plugins {
    alias(kei.plugins.extension)
}

keiyoushi {
    name = "TuManga"
    versionCode = 1
    contentWarning = ContentWarning.MIXED
    libVersion = "1.6"

    source {
        name = "TuManga"
        baseUrl = "https://tumanga.org"
        lang = "es"
    }

    deeplink {
        path("/..*")
    }
}
