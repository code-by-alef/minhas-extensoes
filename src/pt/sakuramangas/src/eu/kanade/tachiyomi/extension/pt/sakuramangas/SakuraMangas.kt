package eu.kanade.tachiyomi.extension.pt.sakuramangas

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
import keiyoushi.utils.TURNSTILE_AREA
import keiyoushi.utils.asJsoup
import keiyoushi.utils.parseAs
import keiyoushi.utils.runWebView
import keiyoushi.utils.toJsonString
import keiyoushi.utils.tryParseDateTime
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.jsoup.nodes.Document
import java.io.IOException
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Calendar
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Duration.Companion.seconds

@Source
abstract class SakuraMangas : KeiSource() {

    override suspend fun getPopularManga(page: Int): MangasPage {
        if (page != 1) return MangasPage(emptyList(), false)
        val result = client.get("$baseUrl/dist/sakura/models/home/__.home_maislidos.php", Fetch.XHR)
            .parseAs<PopularResponse>()
        return MangasPage(result.data.map { it.toSManga() }, false)
    }

    override suspend fun getLatestUpdates(page: Int): MangasPage {
        if (page != 1) return MangasPage(emptyList(), false)
        val result = client.get("$baseUrl/dist/sakura/models/home/__.home_ultimo.php", Fetch.XHR)
            .parseAs<List<LatestMangaDto>>()
        return MangasPage(result.map { it.toSManga() }, false)
    }

    override suspend fun getSearchMangaList(page: Int, query: String, filters: FilterList): MangasPage {
        if (page != 1) return MangasPage(emptyList(), false)
        if (query.isBlank()) return getPopularManga(page)
        val browser = runBrowser("$baseUrl/obras/", CATALOG_SCRIPT.replace("__QUERY__", query.toJsonString()))
        val document = browser.html!!.asJsoup("$baseUrl/obras/")
        val mangas = document.select("a.card-img-wrapper").map { element ->
            SManga.create().apply {
                title = element.attr("title").ifBlank { element.selectFirst(".card-title-overlay")!!.text() }
                setUrlWithoutDomain(element.absUrl("href"))
                thumbnail_url = element.selectFirst("img")?.absUrl("src")
            }
        }
        return MangasPage(mangas, false)
    }

    override suspend fun getMangaByUrl(url: HttpUrl): SManga? {
        if (url.host != baseUrl.toHttpUrl().host) return null
        val slug = url.pathSegments.getOrNull(1) ?: return null
        if (url.pathSegments.firstOrNull() != "obras") return null
        return SManga.create().apply {
            this.url = "/obras/$slug"
            title = slug.replace('-', ' ')
        }
    }

    override fun getMangaUrl(manga: SManga): String = "$baseUrl${manga.url}"

    override fun getChapterUrl(chapter: SChapter): String = "$baseUrl${chapter.url}"

    override suspend fun fetchMangaUpdate(
        manga: SManga,
        chapters: List<SChapter>,
        fetchDetails: Boolean,
        fetchChapters: Boolean,
    ): SMangaUpdate {
        val browser = runBrowser(getMangaUrl(manga), DETAILS_SCRIPT)
        val document = browser.html!!.asJsoup(getMangaUrl(manga))
        val details = document.toSManga(manga)
        val chapterList = document.select(".chapter-list .capitulo-item").map { element ->
            SChapter.create().apply {
                setUrlWithoutDomain(element.selectFirst("a")!!.absUrl("href"))
                val number = element.selectFirst(".num-capitulo")!!
                name = buildString {
                    append(number.text())
                    element.selectFirst(".cap-titulo")?.text()?.takeIf(String::isNotBlank)?.let { append(" - $it") }
                }
                chapter_number = number.attr("data-chapter").toFloatOrNull()
                    ?: number.text().replace(",", ".").filter { it.isDigit() || it == '.' }.toFloatOrNull()
                    ?: 0F
                date_upload = element.selectFirst(".cap-data")?.text()?.let(::parseChapterDate) ?: 0L
                scanlator = element.selectFirst(".scan-nome")?.text()
            }
        }
        return SMangaUpdate(details, chapterList)
    }

    override suspend fun getPageList(chapter: SChapter): List<Page> {
        val browser = runBrowser(getChapterUrl(chapter), READER_SCRIPT)
        return browser.urls.mapIndexed { index, url -> Page(index, imageUrl = absolutize(url)) }
    }

    private fun PopularMangaDto.toSManga() = SManga.create().apply {
        title = titulo
        setUrlWithoutDomain(url)
        thumbnail_url = absolutize(thumb)
    }

    private fun LatestMangaDto.toSManga() = SManga.create().apply {
        title = titulo
        setUrlWithoutDomain(url)
        thumbnail_url = absolutize(thumb)
    }

    private fun Document.toSManga(manga: SManga) = SManga.create().apply {
        url = manga.url
        title = selectFirst(".h1-titulo")?.text().takeUnless { it.isNullOrBlank() }
            ?: selectFirst(".h1-titulo-mobile")?.text().takeUnless { it.isNullOrBlank() }
            ?: manga.title
        thumbnail_url = selectFirst("img.capa")?.absUrl("src") ?: manga.thumbnail_url
        author = selectFirst(".autor-nome, .manga-autor, .autor")?.text()
        genre = select(".genero-badge").joinToString { it.text() }.ifBlank { null }
        description = selectFirst(".p-sinopse, .sinopse, #sinopse")?.text()
        val siteStatus = selectFirst(".manga-status, .status")?.text()?.lowercase().orEmpty()
        status = when {
            "concluído" in siteStatus || "completo" in siteStatus || "finalizado" in siteStatus -> SManga.COMPLETED
            "andamento" in siteStatus || "ativo" in siteStatus || "lançamento" in siteStatus -> SManga.ONGOING
            "pausado" in siteStatus || "hiato" in siteStatus -> SManga.ON_HIATUS
            "cancelado" in siteStatus || "descontinuado" in siteStatus -> SManga.CANCELLED
            else -> SManga.UNKNOWN
        }
    }

    private fun absolutize(url: String): String = when {
        url.startsWith("http://") || url.startsWith("https://") -> url
        else -> "$baseUrl/${url.trimStart('/')}"
    }

    private fun parseChapterDate(text: String): Long {
        DATE_FORMAT.tryParseDateTime(text, ZONE).takeIf { it > 0 }?.let { return it }
        val match = RELATIVE_DATE.find(text) ?: return 0L
        val amount = match.groupValues[1].toIntOrNull() ?: return 0L
        val unit = when (match.groupValues[2].lowercase()) {
            "ano", "anos" -> Calendar.YEAR
            "mês", "meses" -> Calendar.MONTH
            "semana", "semanas" -> Calendar.WEEK_OF_YEAR
            "dia", "dias" -> Calendar.DAY_OF_YEAR
            "hora", "horas" -> Calendar.HOUR
            "minuto", "minutos" -> Calendar.MINUTE
            "segundo", "segundos" -> Calendar.SECOND
            else -> return 0L
        }
        return Calendar.getInstance().apply { add(unit, -amount) }.timeInMillis
    }

    private suspend fun runBrowser(url: String, script: String): BrowserSnapshot = runWebView<BrowserSnapshot>(timeout = 3.minutes) {
        userAgent = headers["User-Agent"]!!
        if (originMatchedHeaderSupported) {
            setOriginMatchedHeader("X-Requested-With", "", setOf(baseUrl))
        }
        var shown = false
        poll(1.seconds) {
            evaluateJs(script) { output ->
                val snapshot = output.parseAs<String>().parseAs<BrowserSnapshot>()
                when {
                    snapshot.captcha || snapshot.turnstile -> {
                        if (!shown) shown = showToUser(if (snapshot.captcha) "#captcha-container" else TURNSTILE_AREA)
                    }
                    else -> {
                        if (shown) {
                            hideFromUser()
                            shown = false
                        }
                        when {
                            snapshot.ready -> resolve(snapshot)
                            snapshot.error != null -> reject(IOException(snapshot.error))
                        }
                    }
                }
            }
        }
        loadUrl(url)
    }

    companion object {
        private val ZONE = ZoneId.of("America/Sao_Paulo")
        private val DATE_FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
        private val RELATIVE_DATE = Regex("""Há\s+(\d+)\s+(\w+)""")

        private const val BROWSER_STATE = """
            const captcha = !!document.querySelector('#captcha-container');
            const turnstile = !!window._cf_chl_opt || !!document.querySelector('iframe[src*="challenges.cloudflare.com"]');
        """

        private val CATALOG_SCRIPT = """
            JSON.stringify((() => {
                $BROWSER_STATE
                const query = __QUERY__;
                const input = document.querySelector('#main-search-input');
                if (query && input && !window.__mihonSearchAt) {
                    window.__mihonSearchAt = Date.now();
                    input.value = query;
                    ['input', 'keyup', 'change'].forEach(type => input.dispatchEvent(new Event(type, { bubbles: true })));
                    return { captcha, turnstile, ready: false, urls: [] };
                }
                const cards = [...document.querySelectorAll('a.card-img-wrapper')];
                const waited = !query || (window.__mihonSearchAt && Date.now() - window.__mihonSearchAt > 4000);
                return {
                    captcha,
                    turnstile,
                    ready: waited && (cards.length > 0 || !!input),
                    html: document.documentElement.outerHTML,
                    urls: [],
                };
            })())
        """

        private const val DETAILS_SCRIPT = """
            JSON.stringify((() => {
                $BROWSER_STATE
                window.__mihonDetailsAt = window.__mihonDetailsAt || Date.now();
                const title = document.querySelector('.h1-titulo')?.textContent.trim() || '';
                const chapters = document.querySelectorAll('.chapter-list .capitulo-item');
                const siteError = document.querySelector('.chapter-list .text-danger')?.textContent.trim() || null;
                return {
                    captcha,
                    turnstile,
                    ready: !!title && chapters.length > 0,
                    error: !title && siteError && Date.now() - window.__mihonDetailsAt > 10000 ? siteError : null,
                    html: document.documentElement.outerHTML,
                    urls: [],
                };
            })())
        """

        private const val READER_SCRIPT = """
            JSON.stringify((() => {
                $BROWSER_STATE
                const selector = '#readerarea img, #reader-area img, .reading-content img, .reader-content img, ' +
                    '#chapter-images img, .chapter-images img, .reader-page img, .manga-page img, ' +
                    '.page-image img, .page-break img, #images img, #area-images img, #area-leitura img, ' +
                    'img[data-page], img[data-src]';
                const urls = [...document.querySelectorAll(selector)].map(img =>
                    img.currentSrc || img.src || img.getAttribute('data-src') || ''
                ).filter(url => url && !/logo|avatar|stickers|dist\/global|dist\/sakura|favicon|a-ads/i.test(url));
                window.__mihonStable = window.__mihonLastCount === urls.length ? (window.__mihonStable || 0) + 1 : 0;
                window.__mihonLastCount = urls.length;
                return {
                    captcha,
                    turnstile,
                    ready: urls.length > 0 && window.__mihonStable >= 2,
                    html: null,
                    urls,
                };
            })())
        """
    }
}
