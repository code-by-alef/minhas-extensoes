#!/usr/bin/env python3
"""Add or update Mihon extensions from site URLs without external AI services."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None

ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/149.0.0.0 Mobile Safari/537.36"
)
LIST_FILE = ROOT / "personal-extensions.txt"
CUSTOM_FILE = ROOT / "scripts" / "last_custom_site.txt"
LANG_SOURCES = {"pt-BR": "pt", "en": "en", "es": "es", "ja": "ja"}
ICON_SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
THEME_SIGNATURES = (
    ("madara", ("wp-content/themes/madara", "madara-core", "page-item-detail")),
    ("mangathemesia", ("ts_reader", "themesia", "mangastream", "listupd")),
    ("zeistmanga", ("zeistmanga", "feeds/posts/default", "blogspot.", "data:blog")),
    ("zmanga", ("zmanga", "flexbox2-item", "advanced-search")),
    ("foolslide", ("foolslide", "foolz", "/directory/", "/latest/")),
    ("heancms", ("heancms", "hean-cms", "data-hean")),
)


@dataclass
class FetchResult:
    status: int
    url: str
    content: bytes
    text: str


@dataclass
class ThemeInfo:
    package: str
    class_name: str


@dataclass
class SiteResult:
    url: str
    module: str | None = None
    changed: bool = False
    built: bool = False
    custom: bool = False
    error: str | None = None


def log(message: str) -> None:
    print(message, flush=True)


def fetch(url: str, *, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8") -> FetchResult:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }
    if requests is not None:
        response = requests.get(url, headers=headers, timeout=35, allow_redirects=True)
        encoding = response.encoding or response.apparent_encoding or "utf-8"
        text = response.content.decode(encoding, errors="replace")
        return FetchResult(response.status_code, response.url, response.content, text)

    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            content = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            return FetchResult(response.status, response.url, content, content.decode(charset, errors="replace"))
    except urllib.error.HTTPError as error:
        content = error.read()
        charset = error.headers.get_content_charset() or "utf-8"
        return FetchResult(error.code, error.url, content, content.decode(charset, errors="replace"))


def normalize_url(value: str) -> tuple[str, str, str]:
    value = value.strip()
    if not value:
        raise ValueError("URL vazia")
    if "://" not in value:
        value = "https://" + value.lstrip("/")
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"URL inválida: {value}")
    host = parsed.hostname.lower().removeprefix("www.")
    origin = f"https://{host}".rstrip("/")
    labels = host.split(".")
    index = -3 if len(labels) >= 3 and labels[-2] in {"com", "co", "net", "org"} else -2
    base = labels[index] if len(labels) >= 2 else labels[0]
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()).strip("-")
    if not slug:
        raise ValueError(f"Não foi possível derivar o slug de {host}")
    return origin, host, slug


def read_build_files() -> list[Path]:
    return sorted(path for path in (ROOT / "src").glob("*/*/build.gradle.kts") if path.is_file())


def find_existing(host: str, slug: str, lang: str) -> tuple[Path, str] | None:
    direct = []
    domain_matches = []
    for build_file in read_build_files():
        relative = build_file.parent.relative_to(ROOT).as_posix()
        direct.append((build_file, relative))
        content = build_file.read_text(encoding="utf-8", errors="replace").lower()
        if host in content:
            domain_matches.append((build_file, relative))
    if domain_matches:
        build_file, relative = domain_matches[0]
        return build_file, relative
    if lang != "auto":
        expected = f"src/{LANG_SOURCES[lang]}/{slug}"
        for build_file, relative in direct:
            if relative == expected:
                return build_file, relative
    if len(direct) == 1:
        return direct[0]
    exact_slug = [(file, relative) for file, relative in direct if relative.rsplit("/", 1)[-1] == slug]
    if len(exact_slug) == 1:
        return exact_slug[0]
    if lang != "auto":
        for build_file, relative in exact_slug:
            if relative == f"src/{LANG_SOURCES[lang]}/{slug}":
                return build_file, relative
    return None


def current_base_url(build_file: Path) -> str | None:
    content = build_file.read_text(encoding="utf-8", errors="replace")
    match = re.search(r'baseUrl\s*=\s*"([^"]+)"', content)
    if match:
        return match.group(1)
    match = re.search(r'custom\("([^"]+)"\)', content)
    if match:
        return match.group(1)
    match = re.search(r'mirrors\(\s*"([^"]+)"', content)
    return match.group(1) if match else None


def update_existing(build_file: Path, origin: str, dry_run: bool) -> bool:
    content = build_file.read_text(encoding="utf-8")
    old_url = current_base_url(build_file)
    if old_url is None:
        raise ValueError(f"baseUrl não está declarado em {build_file.relative_to(ROOT)}")
    old_host = urllib.parse.urlparse(old_url).hostname
    old_host = old_host.lower().removeprefix("www.") if old_host else old_host
    new_host = urllib.parse.urlparse(origin).hostname
    if old_host == new_host:
        log(f"  baseUrl já está atualizado: {old_url}")
        return False

    new_content, count = re.subn(r'baseUrl\s*=\s*"[^"]+"', f'baseUrl = "{origin}"', content, count=1)
    if count == 0:
        new_content, count = re.subn(r'custom\("[^"]+"\)', f'custom("{origin}")', content, count=1)
    if count == 0:
        new_content, count = re.subn(r'(mirrors\(\s*)("[^"]+")', rf'\1"{origin}"', content, count=1)
    if count == 0:
        raise ValueError(f"Não foi possível atualizar baseUrl em {build_file.relative_to(ROOT)}")

    new_content, version_count = re.subn(r"(?m)^(\s*(?:versionCode|overrideVersionCode|extVersionCode)\s*=\s*)(\d+)", lambda m: f"{m.group(1)}{int(m.group(2)) + 1}", new_content, count=1)
    if version_count == 0:
        raise ValueError(f"versionCode não encontrado em {build_file.relative_to(ROOT)}")
    log(f"  Domínio alterado: {old_url} -> {origin}; versionCode incrementado")
    if not dry_run:
        build_file.write_text(new_content, encoding="utf-8")
    return True


def html_lang(html: str, host: str, requested: str) -> str:
    if requested != "auto":
        return requested
    match = re.search(r'<html[^>]+lang=["\']([^"\']+)', html, re.I)
    value = (match.group(1).lower() if match else "")
    if value.startswith("pt"):
        return "pt-BR"
    if value.startswith("es"):
        return "es"
    if value.startswith("ja") or host.startswith("raw"):
        return "ja"
    if host.startswith("es."):
        return "es"
    if host.startswith("pt."):
        return "pt-BR"
    return "en"


def meta_content(html: str, key: str) -> str:
    patterns = (
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(key)}["\'][^>]+content=["\']([^"\']*)',
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']{re.escape(key)}["\']',
    )
    for pattern in patterns:
        match = re.search(pattern, html, re.I)
        if match:
            return match.group(1).strip()
    return ""


def site_name(html: str, slug: str) -> str:
    name = meta_content(html, "og:site_name")
    if not name:
        match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        name = re.sub(r"<[^>]+>", "", match.group(1)).strip() if match else ""
    name = re.sub(r"\s+", " ", name).strip()
    for separator in (" | ", " — ", " – "):
        if separator in name:
            name = name.split(separator, 1)[0].strip()
    return name or slug.replace("-", " ").title()


def available_themes() -> dict[str, ThemeInfo]:
    themes = {}
    root = ROOT / "lib-multisrc"
    if not root.is_dir():
        return themes
    for directory in sorted(root.iterdir()):
        source_dir = directory / "src" / "eu" / "kanade" / "tachiyomi" / "multisrc" / directory.name
        if not source_dir.is_dir():
            continue
        for kotlin in sorted(source_dir.glob("*.kt")):
            content = kotlin.read_text(encoding="utf-8", errors="replace")
            match = re.search(r"abstract\s+class\s+(\w+)", content)
            if match:
                themes[directory.name] = ThemeInfo(directory.name, match.group(1))
                break
    return themes


def detect_theme(html: str, themes: dict[str, ThemeInfo]) -> str | None:
    lowered = html.lower()
    for theme, signatures in THEME_SIGNATURES:
        if theme in themes and any(signature in lowered for signature in signatures):
            return theme
    for theme in themes:
        if re.search(rf"(?:^|[^a-z0-9]){re.escape(theme)}(?:[^a-z0-9]|$)", lowered):
            return theme
    return None


def inspect_examples(theme: str) -> None:
    count = 0
    for build_file in read_build_files():
        content = build_file.read_text(encoding="utf-8", errors="replace")
        if f'theme = "{theme}"' not in content:
            continue
        module = build_file.parent.relative_to(ROOT)
        log(f"  Exemplo de theme={theme}: {module}")
        count += 1
        if count == 3:
            break


def class_name(slug: str) -> str:
    value = "".join(part.capitalize() for part in re.split(r"[^a-zA-Z0-9]+", slug) if part)
    return f"Source{value}" if value[:1].isdigit() else value


def gradle_text(name: str, theme: str | None, warning: str, lang: str, origin: str) -> str:
    theme_line = f'    theme = "{theme}"\n' if theme else ""
    return f'''import io.github.keiyoushi.gradle.api.ContentWarning

plugins {{
    alias(kei.plugins.extension)
}}

keiyoushi {{
    name = {json.dumps(name, ensure_ascii=False)}
    versionCode = 1
    contentWarning = ContentWarning.{warning}
    libVersion = "1.6"
{theme_line}
    source {{
        lang = "{lang}"
        baseUrl = "{origin}"
    }}
}}
'''


def source_text(lang_folder: str, slug: str, theme: ThemeInfo) -> str:
    return f'''package eu.kanade.tachiyomi.extension.{lang_folder}.{slug}

import eu.kanade.tachiyomi.multisrc.{theme.package}.{theme.class_name}
import keiyoushi.annotation.Source

@Source
abstract class {class_name(slug)} : {theme.class_name}()
'''


def fallback_png(path: Path, size: int) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            border = 12 if size >= 96 else 4
            if border <= x < size - border and border <= y < size - border:
                row.extend((80, 45, 130, 255) if (x + y) % 3 else (235, 235, 245, 255))
            else:
                row.extend((20, 20, 28, 255))
        rows.append(bytes(row))
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def create_icons(origin: str, html: str, destination: Path) -> None:
    candidates = []
    for match in re.finditer(r"<link[^>]+>", html, re.I):
        tag = match.group(0)
        href = re.search(r'href=["\']([^"\']+)', tag, re.I)
        rel = re.search(r'rel=["\']([^"\']+)', tag, re.I)
        if not href or not rel or "icon" not in rel.group(1).lower():
            continue
        sizes = re.search(r'sizes=["\'](\d+)x\d+', tag, re.I)
        score = int(sizes.group(1)) if sizes else (180 if "apple-touch-icon" in rel.group(1).lower() else 16)
        candidates.append((score, href.group(1)))
    candidates.append((0, "/favicon.ico"))
    candidates.sort(key=lambda item: item[0], reverse=True)

    source = None
    for _, href in candidates:
        url = urllib.parse.urljoin(origin + "/", href)
        try:
            result = fetch(url, accept="image/avif,image/webp,image/png,image/*,*/*;q=0.8")
            if result.status == 200 and result.content:
                source = result.content
                break
        except Exception:
            continue

    try:
        from io import BytesIO
        from PIL import Image

        if source is None:
            raise ValueError("Nenhum ícone baixado")
        image = Image.open(BytesIO(source)).convert("RGBA")
        for density, size in ICON_SIZES.items():
            target = destination / f"mipmap-{density}" / "ic_launcher.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            image.resize((size, size), Image.Resampling.LANCZOS).save(target, "PNG")
        log("  Ícones gerados a partir do site")
    except Exception as error:
        log(f"  Fallback de ícone: {error}")
        for density, size in ICON_SIZES.items():
            fallback_png(destination / f"mipmap-{density}" / "ic_launcher.png", size)


def run_gradle(lang_folder: str, slug: str, dry_run: bool) -> bool:
    task = f":src:{lang_folder}:{slug}:assembleRelease"
    executable = "gradlew.bat" if os.name == "nt" else "./gradlew"
    command = [str(ROOT / executable), task]
    log(f"  Build: {' '.join(command)}")
    if dry_run:
        return True

    env = os.environ.copy()
    if os.name == "nt":
        java_home = Path(env.get("JAVA_HOME", ""))
        if not (java_home / "bin" / "java.exe").is_file():
            candidates = sorted(Path("C:/Program Files/Java").glob("jdk-*"), reverse=True)
            candidates += [Path("C:/Program Files/Java/jdk-25")]
            for candidate in candidates:
                if (candidate / "bin" / "java.exe").is_file():
                    env["JAVA_HOME"] = str(candidate)
                    break
        if not env.get("ANDROID_HOME") and Path("C:/Android").is_dir():
            env["ANDROID_HOME"] = "C:/Android"
        if not env.get("ANDROID_SDK_ROOT") and Path("C:/Android").is_dir():
            env["ANDROID_SDK_ROOT"] = "C:/Android"

    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
    assert process.stdout is not None
    for line in process.stdout:
        log(f"    {line.rstrip()}")
    return process.wait() == 0


def register_module(relative: str, dry_run: bool) -> bool:
    if dry_run:
        return False
    lines = LIST_FILE.read_text(encoding="utf-8").splitlines() if LIST_FILE.exists() else []
    if relative in lines:
        return False
    with LIST_FILE.open("a", encoding="utf-8", newline="\n") as output:
        if lines and not LIST_FILE.read_text(encoding="utf-8").endswith("\n"):
            output.write("\n")
        output.write(relative + "\n")
    log(f"  Registrado em personal-extensions.txt: {relative}")
    return True


def custom_diagnostic(url: str, result: FetchResult, html: str, reason: str, dry_run: bool) -> None:
    scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)', html, re.I)[:6]
    classes = []
    for value in re.findall(r'class=["\']([^"\']+)', html, re.I)[:20]:
        classes.extend(value.split())
    classes = list(dict.fromkeys(classes))[:12]
    text = f"URL: {url}\nHTTP: {result.status}\nMotivo: {reason}\nScripts: {', '.join(scripts) or 'nenhum'}\nClasses: {', '.join(classes) or 'nenhuma'}\n"
    log(f"  Site customizado: criação manual necessária via AGENT.md ({reason})")
    if not dry_run:
        CUSTOM_FILE.write_text(text, encoding="utf-8")


def process_url(url: str, lang: str, nsfw: str, dry_run: bool, themes: dict[str, ThemeInfo]) -> SiteResult:
    result = SiteResult(url)
    origin, host, slug = normalize_url(url)
    log(f"\n== {origin} (slug={slug}) ==")
    existing = find_existing(host, slug, lang)
    if existing:
        build_file, relative = existing
        lang_folder = build_file.parent.parent.name
        result.module = relative
        log(f"  Extensão existente: {relative}")
        original_content = build_file.read_text(encoding="utf-8")
        changed = update_existing(build_file, origin, dry_run)
        if run_gradle(lang_folder, slug, dry_run):
            result.built = True
            result.changed = register_module(relative, dry_run) or changed
        else:
            result.error = "Build falhou"
            if changed and not dry_run:
                build_file.write_text(original_content, encoding="utf-8")
        return result

    log("  Nenhuma extensão existente encontrada; inspecionando HTML")
    response = fetch(origin + "/", accept="text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8")
    html = response.text
    if response.status >= 400:
        result.custom = True
        custom_diagnostic(origin, response, html, f"HTTP {response.status}", dry_run)
        return result

    detected_lang = html_lang(html, host, lang)
    lang_folder = LANG_SOURCES[detected_lang]
    name = site_name(html, slug)
    theme_name = detect_theme(html, themes)
    log(f"  Idioma={detected_lang}; nome={name}; tema={theme_name or 'customizado'}")
    if theme_name is None:
        result.custom = True
        custom_diagnostic(origin, response, html, "nenhum tema suportado detectado", dry_run)
        return result

    theme = themes[theme_name]
    inspect_examples(theme_name)
    warning = "NSFW" if nsfw == "true" or (nsfw == "auto" and re.search(r"nsfw|hentai|porn|xxx|adult|18\+", html, re.I)) else "SAFE"
    relative = f"src/{lang_folder}/{slug}"
    module_dir = ROOT / relative
    if module_dir.exists():
        raise ValueError(f"O diretório {relative} existe, mas não possui build.gradle.kts; revise manualmente")

    result.module = relative
    if dry_run:
        result.built = True
        log(f"  Seria criado {relative} com {theme.class_name}; build validado apenas fora de --dry-run")
        return result

    command = [sys.executable, str(ROOT / "ext-bootstrap.py"), "-n", class_name(slug), "--source-name", name, "-l", detected_lang, "-u", origin, "-c", warning, "-m", theme_name]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if completed.returncode != 0:
        result.error = completed.stdout + completed.stderr
        return result

    (module_dir / "build.gradle.kts").write_text(gradle_text(name, theme_name, warning, detected_lang, origin), encoding="utf-8")
    class_file = module_dir / "src" / "eu" / "kanade" / "tachiyomi" / "extension" / lang_folder / slug / f"{class_name(slug)}.kt"
    for generated in class_file.parent.glob("*.kt"):
        generated.unlink()
    class_file.write_text(source_text(lang_folder, slug, theme), encoding="utf-8")
    create_icons(origin, html, module_dir / "res")

    if run_gradle(lang_folder, slug, dry_run=False):
        result.built = True
        result.changed = register_module(relative, dry_run=False) or True
    else:
        result.error = "Build falhou; módulo novo removido"
        if module_dir.exists():
            shutil.rmtree(module_dir)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Uma URL ou várias separadas por vírgula")
    parser.add_argument("--lang", choices=("auto", "pt-BR", "en", "es", "ja"), default="auto")
    parser.add_argument("--nsfw", choices=("auto", "true", "false"), default="auto")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.url:
        parser.error("--url é obrigatório")

    results = []
    for url in (item.strip() for item in args.url.split(",")):
        if not url:
            continue
        try:
            results.append(process_url(url, args.lang, args.nsfw, args.dry_run, available_themes()))
        except Exception as error:
            log(f"  ERRO: {error}")
            results.append(SiteResult(url, error=str(error)))

    summary = {
        "changed": any(result.changed for result in results),
        "built": [result.module for result in results if result.built and result.module],
        "custom": [result.url for result in results if result.custom],
        "errors": [{"url": result.url, "error": result.error} for result in results if result.error],
        "dryRun": args.dry_run,
    }
    print("AUTO_ADD_RESULT=" + json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
