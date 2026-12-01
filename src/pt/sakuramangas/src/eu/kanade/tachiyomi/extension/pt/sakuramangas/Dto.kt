package eu.kanade.tachiyomi.extension.pt.sakuramangas

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
class PopularResponse(
    val data: List<PopularMangaDto>,
)

@Serializable
class PopularMangaDto(
    val titulo: String,
    val url: String,
    val thumb: String,
)

@Serializable
class LatestMangaDto(
    val titulo: String,
    @SerialName("url_manga") val url: String,
    val thumb: String,
)

@Serializable
class BrowserSnapshot(
    val captcha: Boolean = false,
    val turnstile: Boolean = false,
    val unauthorized: Boolean = false,
    val ready: Boolean = false,
    val error: String? = null,
    val html: String? = null,
    val urls: List<String> = emptyList(),
)
