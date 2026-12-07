"""Module identities shared by the local preflight and GitHub Actions."""
import re
from pathlib import Path

MODULE = re.compile(r"src/[a-zA-Z0-9_]+/[a-zA-Z0-9_]+")
PREFIX = "eu.kanade.tachiyomi.extension."


def records(text):
    for raw in text.splitlines():
        line = raw.partition("#")[0].strip()
        if line:
            yield line


def dependencies(build):
    roots = set(re.findall(r'project\(\s*["\']:(lib(?:-multisrc)?):([\w-]+)["\']\s*\)', build))
    roots.update(("lib-multisrc", theme) for theme in re.findall(r'\btheme\s*=\s*"([\w-]+)"', build))
    return {f"{group}/{name}" for group, name in roots}


def module_roots(root, module):
    seen = set()
    todo = [module]
    while todo:
        item = todo.pop()
        if item in seen:
            continue
        seen.add(item)
        build = root / item / "build.gradle.kts"
        if not build.is_file() or build.resolve() != root.resolve() / item / build.name:
            raise ValueError(f"Arquivo de build ausente ou caminho inválido em {item}")
        todo.extend(dependencies(build.read_text(encoding="utf-8")) - seen)
    return seen


def package(root, module):
    build = (Path(root) / module / "build.gradle.kts").read_text(encoding="utf-8")
    override = re.search(r'\bpkgName\s*=\s*"([\w.]+)"', build)
    return PREFIX + (override[1] if override else module[4:].replace("/", "."))
