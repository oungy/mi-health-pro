"""Collect redistributed dependency notices from the release build environment."""

from __future__ import annotations

import json
import sys
from importlib.metadata import distributions
from pathlib import Path


def is_notice(path: Path) -> bool:
    name = path.name.casefold()
    return name.startswith(("license", "licence", "copying", "notice", "copyright"))


def main(frontend: Path, output: Path) -> None:
    sections = ["Mi Health Pro desktop dependencies\n"]

    def append(label: str, paths: list[Path]) -> None:
        if paths:
            sections.append(f"\n{'=' * 72}\n{label}\n")
            for path in sorted(paths):
                sections.append(f"\n--- {path.name} ---\n{path.read_text(encoding='utf-8-sig')}\n")

    append(f"CPython {sys.version.split()[0]}", [Path(sys.base_prefix) / "LICENSE.txt"])
    for package in sorted(distributions(), key=lambda item: item.metadata["Name"].casefold()):
        name = package.metadata["Name"]
        if name == "mi-health-pro":
            continue
        files = []
        for file in package.files or ():
            if not (file.parts[0].endswith(".dist-info") and is_notice(file)):
                continue
            located = Path(package.locate_file(file))
            if located.is_file():
                files.append(located)
        append(f"{name} {package.version}", files)

    packages = json.loads((frontend / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name, metadata in sorted(packages.items()):
        if not name.startswith("node_modules/") or metadata.get("dev"):
            continue
        directory = frontend / name
        files = [path for path in directory.iterdir() if path.is_file() and is_notice(path)]
        append(f"{name.rsplit('node_modules/', 1)[-1]} {metadata['version']}", files)
    output.write_text("".join(sections), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
