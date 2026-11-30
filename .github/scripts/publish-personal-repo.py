import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path
from zipfile import ZipFile

import index_pb2
from google.protobuf import json_format

APPLICATION_ICON_320_REGEX = re.compile(
    r"^application-icon-320:'([^']+)'", re.MULTILINE
)
APPLICATION_ICON_640_REGEX = re.compile(
    r"^application-icon-640:'([^']+)'", re.MULTILINE
)
CERTIFICATE_SHA256_REGEX = re.compile(
    r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})",
)
LANGUAGE_REGEX = re.compile(r"tachiyomi-([^.]+)")
MODULE_REGEX = re.compile(r":src:(\w+):(\w+)")

REPOSITORY_WEBSITE = "https://github.com/code-by-alef/minhas-extensoes"
REPO_RAW_BASE_URL = "https://github.com/code-by-alef/minhas-extensoes/raw/repo"
INDEX_V2_URL = f"{REPO_RAW_BASE_URL}/index.pb"
REPOSITORY_ICON_FILE = "android-chrome-192x192.png"
REPOSITORY_ICON_URL = (
    "https://raw.githubusercontent.com/code-by-alef/minhas-extensoes/repo/"
    f"{REPOSITORY_ICON_FILE}"
)
SOURCE_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = Path.cwd()
REPO_APK_DIR = REPO_DIR / "apk"
REPO_ICON_DIR = REPO_DIR / "icon"
REPO_JAR_DIR = REPO_DIR / "jar"


@cache
def android_build_tool(executable: str) -> Path:
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        sdk_root = os.getenv(variable)
        if not sdk_root:
            continue
        candidates = list((Path(sdk_root) / "build-tools").glob(f"*/{executable}"))
        if candidates:
            return max(
                candidates,
                key=lambda path: [
                    int(part) for part in re.findall(r"\d+", path.parent.name)
                ],
            )

    executable_on_path = shutil.which(executable)
    if executable_on_path:
        return Path(executable_on_path)

    raise FileNotFoundError(
        f"{executable} not found in ANDROID_HOME, ANDROID_SDK_ROOT, or PATH"
    )


def aapt() -> Path:
    return android_build_tool("aapt.exe" if os.name == "nt" else "aapt")


def apksigner() -> Path:
    return android_build_tool("apksigner.bat" if os.name == "nt" else "apksigner")


def get_certificate_sha256(apk: Path) -> str:
    result = subprocess.run(
        [str(apksigner()), "verify", "--print-certs", str(apk)],
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode != 0:
        raise ValueError(f"apksigner failed for {apk.name}:\n{output.strip()}")

    match = CERTIFICATE_SHA256_REGEX.search(output)
    if match is None:
        raise ValueError(
            f"{apk.name}: APK signing certificate not found in apksigner output:\n"
            f"{output.strip()}"
        )
    return match.group(1).lower()


def get_legacy_lang(apk_name: str, sources: list[dict]) -> str:
    lang = LANGUAGE_REGEX.search(apk_name).group(1)
    if len(sources) == 1:
        source_language = sources[0]["lang"]
        if (
            source_language != lang
            and source_language not in {"all", "other"}
            and lang not in {"all", "other"}
        ):
            lang = source_language
    return lang


def main() -> None:
    to_delete: list[str] = json.loads(sys.argv[1])
    modules = sys.argv[2].split()

    REPO_APK_DIR.mkdir(parents=True, exist_ok=True)
    REPO_ICON_DIR.mkdir(parents=True, exist_ok=True)
    REPO_JAR_DIR.mkdir(parents=True, exist_ok=True)

    for module in to_delete:
        for apk in REPO_APK_DIR.glob(f"tachiyomi-{module}-v*.apk"):
            print(f"Removing {apk.name}")
            apk.unlink()
        for jar in REPO_JAR_DIR.glob(f"tachiyomi-{module}-v*.jar"):
            print(f"Removing {jar.name}")
            jar.unlink()
        icon = REPO_ICON_DIR / f"eu.kanade.tachiyomi.extension.{module}.png"
        if icon.exists():
            print(f"Removing {icon.name}")
            icon.unlink()

    new_extensions = []
    new_extensions_v2 = []
    signing_key_fingerprint = None
    repository_icon_written = False
    for module in modules:
        match = MODULE_REGEX.fullmatch(module)
        if match is None:
            raise ValueError(f"Invalid module: {module}")
        lang, extension = match.groups()
        build_dir = SOURCE_DIR / "src" / lang / extension / "build"
        info_file = build_dir / "keiyoushi-source-info.json"
        with info_file.open(encoding="utf-8") as file:
            info = json.load(file)

        package_name = info["packageName"]
        apk = next((build_dir / "outputs/apk/release").glob("*.apk"), None)
        if apk is None:
            raise FileNotFoundError(f"{package_name}: release APK not found")
        jar = next((build_dir / "outputs/jar/release").glob("*.jar"), None)
        if jar is None:
            raise FileNotFoundError(f"{package_name}: release JAR not found")

        fingerprint = get_certificate_sha256(apk)
        if signing_key_fingerprint is None:
            signing_key_fingerprint = fingerprint
        elif fingerprint != signing_key_fingerprint:
            raise ValueError(f"{package_name}: APK uses a different signing certificate")

        apk_name = apk.name.replace("-release.apk", ".apk")
        shutil.copy2(apk, REPO_APK_DIR / apk_name)
        jar_name = jar.name.replace("-release.jar", ".jar")
        shutil.copy2(jar, REPO_JAR_DIR / jar_name)

        badging = subprocess.check_output(
            [aapt(), "dump", "--include-meta-data", "badging", apk],
            text=True,
        )
        icon_match = APPLICATION_ICON_320_REGEX.search(badging)
        if icon_match is None:
            raise ValueError(f"{package_name}: 320 dpi application icon not found")
        with (
            ZipFile(apk) as archive,
            archive.open(icon_match.group(1)) as source,
            (REPO_ICON_DIR / f"{package_name}.png").open("wb") as destination,
        ):
            shutil.copyfileobj(source, destination)

        if not repository_icon_written:
            repository_icon_match = APPLICATION_ICON_640_REGEX.search(badging)
            if repository_icon_match is None:
                raise ValueError(f"{package_name}: 640 dpi repository icon not found")
            with (
                ZipFile(apk) as archive,
                archive.open(repository_icon_match.group(1)) as source,
                (REPO_DIR / REPOSITORY_ICON_FILE).open("wb") as destination,
            ):
                shutil.copyfileobj(source, destination)
            repository_icon_written = True

        sources = info["sources"]
        new_extensions_v2.append(
            index_pb2.Extension(
                name=info["name"],
                packageName=package_name,
                resources=index_pb2.Resources(
                    apkUrl=f"{REPO_RAW_BASE_URL}/apk/{apk_name}",
                    iconUrl=f"{REPO_RAW_BASE_URL}/icon/{package_name}.png",
                    jarUrl=f"{REPO_RAW_BASE_URL}/jar/{jar_name}",
                ),
                extensionLib=info["extensionLib"],
                versionCode=info["versionCode"],
                versionName=info["versionName"],
                contentWarning=info["contentWarning"],
                sources=[
                    index_pb2.Source(
                        id=int(source["id"]),
                        name=source["name"],
                        language=source["lang"],
                        homeUrl=source["baseUrl"],
                        mirrorUrls=source.get("mirrorUrls", []),
                    )
                    for source in sources
                ],
            )
        )
        new_extensions.append(
            {
                "name": f"Tachiyomi: {info['name']}",
                "pkg": package_name,
                "apk": apk_name,
                "lang": get_legacy_lang(apk_name, sources),
                "code": info["versionCode"],
                "version": info["versionName"],
                "nsfw": 1 if info["contentWarning"] > 2 else 0,
                "sources": [
                    {
                        "name": source["name"],
                        "lang": source["lang"],
                        "id": str(source["id"]),
                        "baseUrl": source["baseUrl"],
                    }
                    for source in sources
                ],
            }
        )

    if signing_key_fingerprint is None:
        raise ValueError("No signed APKs found")

    index_file = REPO_DIR / "index.min.json"
    if index_file.exists():
        with index_file.open(encoding="utf-8") as file:
            remote_extensions = json.load(file)
    else:
        remote_extensions = []

    all_extensions = [
        extension
        for extension in remote_extensions
        if not any(
            extension["pkg"].endswith(f".{module}") for module in to_delete
        )
    ]
    all_extensions.extend(new_extensions)
    all_extensions.sort(key=lambda extension: extension["pkg"])

    with index_file.open("w", encoding="utf-8") as file:
        json.dump(all_extensions, file, ensure_ascii=False, separators=(",", ":"))

    index_pb_file = REPO_DIR / "index.pb"
    remote_proto = index_pb2.Index()
    if index_pb_file.exists():
        remote_proto.ParseFromString(gzip.decompress(index_pb_file.read_bytes()))

    all_extensions_v2 = [
        extension
        for extension in remote_proto.extensionList.extensions
        if not any(
            extension.packageName.endswith(f".{module}") for module in to_delete
        )
    ]
    all_extensions_v2.extend(new_extensions_v2)
    all_extensions_v2.sort(key=lambda extension: extension.packageName)

    index = index_pb2.Index(
        name="Minhas Extensoes",
        badgeLabel="ME",
        signingKey=signing_key_fingerprint,
        contact=index_pb2.Contact(website=REPOSITORY_WEBSITE),
        iconUrl=REPOSITORY_ICON_URL,
        extensionList=index_pb2.ExtensionList(extensions=all_extensions_v2),
    )

    with (REPO_DIR / "index.json").open("w", encoding="utf-8") as file:
        file.write(
            json_format.MessageToJson(
                index,
                always_print_fields_with_no_presence=False,
                preserving_proto_field_name=True,
            )
        )

    with index_pb_file.open("wb") as file:
        file.write(gzip.compress(index.SerializeToString(deterministic=True), mtime=0))

    repo_metadata = {
        "index_v2": INDEX_V2_URL,
        "meta": {
            "name": "Minhas Extensoes",
            "website": REPOSITORY_WEBSITE,
            "signingKeyFingerprint": signing_key_fingerprint,
        }
    }
    with (REPO_DIR / "repo.json").open("w", encoding="utf-8") as file:
        json.dump(repo_metadata, file, ensure_ascii=False, indent=2)
        file.write("\n")

    print(f"Published {len(new_extensions)} extensions; index has {len(all_extensions)}")
    print(f"Signing key SHA-256: {signing_key_fingerprint}")


if __name__ == "__main__":
    main()
