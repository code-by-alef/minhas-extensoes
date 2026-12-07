package eu.kanade.tachiyomi.extension.es.tumanga

import eu.kanade.tachiyomi.source.model.FilterList
import eu.kanade.tachiyomi.source.model.MangasPage
import eu.kanade.tachiyomi.source.model.Page
import eu.kanade.tachiyomi.source.model.SChapter
import eu.kanade.tachiyomi.source.model.SManga
import keiyoushi.annotation.Source
import keiyoushi.network.Fetch
import keiyoushi.network.get
import keiyoushi.source.KeiSource
import keiyoushi.source.SMangaUpdate
import keiyoushi.utils.WebViewTimeoutException
import keiyoushi.utils.asJsoup
import keiyoushi.utils.parseAs
import keiyoushi.utils.runWebView
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import org.jsoup.nodes.Element
import java.io.IOException

@Source
abstract class TuManga : KeiSource() {

    override suspend fun getPopularManga(page: Int) = catalog(page, "", popular = true)

    override suspend fun getLatestUpdates(page: Int): MangasPage {
        val document = client.get(baseUrl, Fetch.DOCUMENT).asJsoup()
        val section = document.selectFirst("main section:has(h2:contains(Últimas actualizaciones))")
        return MangasPage(section?.select("a[href^=/online/]:has(img)").orEmpty().mapNotNull(::mangaCard), false)
    }

    override suspend fun getSearchMangaList(page: Int, query: String, filters: FilterList) = catalog(page, query)

    private suspend fun catalog(page: Int, query: String, popular: Boolean = false): MangasPage {
        val url = "$baseUrl/biblioteca".toHttpUrl().newBuilder().apply {
            if (query.isNotBlank()) addQueryParameter("title", query)
            if (popular) {
                addQueryParameter("order_by", "g_reads")
                addQueryParameter("order_mode", "desc")
            }
            if (page > 1) addQueryParameter("page", (page - 1).toString())
        }.build()
        val document = client.get(url, Fetch.DOCUMENT).asJsoup()
        val manga = document.select("main a[href^=/online/]:has(img)").mapNotNull(::mangaCard).distinctBy { it.url }
        return MangasPage(manga, document.select("main a[href*=page=]").any { it.text().equals("Siguiente", true) })
    }

    private fun mangaCard(card: Element): SManga? {
        val image = card.selectFirst("img") ?: return null
        val displayTitle = image.attr("alt").removePrefix("Portada de ").trim()
        if (displayTitle.isEmpty()) return null
        return SManga.create().apply {
            setUrlWithoutDomain(card.absUrl("href"))
            title = displayTitle
            thumbnail_url = image.absUrl("data-src").ifBlank { image.absUrl("src") }
        }
    }

    override suspend fun getMangaByUrl(url: HttpUrl): SManga? {
        if (url.pathSegments.firstOrNull() != "online") return null
        return fetchMangaUpdate(SManga.create().apply { setUrlWithoutDomain(url.toString()) }, emptyList(), true, false).manga()
    }

    override fun getMangaUrl(manga: SManga) = "$baseUrl${manga.url}"

    override suspend fun fetchMangaUpdate(
        manga: SManga,
        chapters: List<SChapter>,
        fetchDetails: Boolean,
        fetchChapters: Boolean,
    ): SMangaUpdate {
        val document = client.get(getMangaUrl(manga), Fetch.DOCUMENT).asJsoup()
        val details = if (fetchDetails) {
            SManga.create().apply {
                url = manga.url
                title = document.selectFirst("h1")?.text() ?: throw IOException("No se encontró el título")
                thumbnail_url = document.selectFirst("meta[property=og:image]")?.attr("content")
                description = document.selectFirst("main p.whitespace-pre-line")?.text()
                genre = document.select("main a[href^=/biblioteca?c]").map { it.text() }.distinct().joinToString()
            }
        } else {
            manga
        }
        val updatedChapters = if (fetchChapters) {
            document.select("#chapterList .ori-chl-row").mapNotNull { row ->
                val link = row.select("a[href^=/leer/]").lastOrNull() ?: return@mapNotNull null
                SChapter.create().apply {
                    setUrlWithoutDomain(link.absUrl("href"))
                    name = link.text()
                    chapter_number = row.attr("data-num").toFloatOrNull() ?: -1F
                }
            }.distinctBy { it.url }
        } else {
            chapters
        }
        return SMangaUpdate(details, updatedChapters)
    }

    override suspend fun getPageList(chapter: SChapter): List<Page> {
        val chapterUrl = getChapterUrl(chapter)
        val images = try {
            runWebView<String> {
                javaScriptEnabled = true
                domStorageEnabled = true
                poll {
                    evaluateJs(PAGES_SCRIPT) { value ->
                        if (value != "null") resolve(value)
                    }
                }
                loadUrl(chapterUrl)
            }.parseAs<List<String>>()
        } catch (error: WebViewTimeoutException) {
            throw IOException("El lector de TuManga no pudo cargar todas las páginas del capítulo.", error)
        }
        return images.mapIndexed { index, url -> Page(index, imageUrl = url, url = chapterUrl) }
    }

    override fun getImageRequest(page: Page): Request = super.getImageRequest(page).newBuilder()
        .removeHeader("Referer")
        .build()

    companion object {
        // Read image URLs after the site's public reader has initialized.
        private val PAGES_SCRIPT = """
            (() => {
                const images = Array.from(document.querySelectorAll('#imagesContainer img'));
                const urls = images.map(image => image.getAttribute('data-src') || image.getAttribute('src'));
                if (!urls.length || urls.some(url => !url || url.endsWith('/loader.svg'))) return null;
                const absolute = urls.map(url => new URL(url, location.href).href);
                return absolute.every(url => /^https?:/.test(url)) ? absolute : null;
            })()
        """.trimIndent()
    }
}
