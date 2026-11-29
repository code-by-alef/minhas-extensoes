import json
import os
import re
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path
from zipfile import ZipFile

APPLICATION_ICON_320_REGEX = re.compile(
    r"^application-icon-320:'([^']+)'", re.MULTILINE
)
LANGUAGE_REGEX = re.compile(r"tachiyomi-([^.]+)")
MODULE_REGEX = re.compile(r":src:(\w+):(\w+)")

SOURCE_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = Path.cwd()
REPO_APK_DIR = REPO_DIR / "apk"
REPO_ICON_DIR = REPO_DIR / "icon"


@cache
def aapt() -> Path:
    build_tools_dir = Path(os.environ["ANDROID_HOME"]) / "build-tools"
    build_tools = max(
        build_tools_dir.iterdir(),
        key=lambda path: [int(part) for part in re.findall(r"\d+", path.name)],
    )
    executable = "aapt.exe" if os.name == "nt" else "aapt"
    return build_tools / executable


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

    for module in to_delete:
        for apk in REPO_APK_DIR.glob(f"tachiyomi-{module}-v*.apk"):
            print(f"Removing {apk.name}")
            apk.unlink()
        icon = REPO_ICON_DIR / f"eu.kanade.tachiyomi.extension.{module}.png"
        if icon.exists():
            print(f"Removing {icon.name}")
            icon.unlink()

    new_extensions = []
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

        apk_name = apk.name.replace("-release.apk", ".apk")
        shutil.copy2(apk, REPO_APK_DIR / apk_name)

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

        sources = info["sources"]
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

    print(f"Published {len(new_extensions)} extensions; index has {len(all_extensions)}")


if __name__ == "__main__":
    main()
