"""Check the built wheel and sdist in ``dist/`` for the Apache-2.0 licence files and metadata.

Usage: ``python tools/check_dist_license.py [dist-dir]`` (run ``python -m build`` first). Exit status 1 on any problem.
"""

from __future__ import annotations

import sys
import tarfile
import zipfile
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check_metadata(label: str, text: str, problems: list[str]) -> None:
    meta = Parser().parsestr(text)
    if meta.get("License-Expression") != "Apache-2.0":
        problems.append(f"{label}: License-Expression is {meta.get('License-Expression')!r}, expected 'Apache-2.0'")
    if "LICENSE" not in (meta.get_all("License-File") or []):
        problems.append(f"{label}: no 'License-File: LICENSE' entry")


def main() -> int:
    dist = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    licence = (ROOT / "LICENSE").read_bytes()
    problems: list[str] = []
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected exactly one wheel and one sdist in {dist}, found {len(wheels)} and {len(sdists)}")
        return 1

    with zipfile.ZipFile(wheels[0]) as wheel:
        names = wheel.namelist()
        licences = [n for n in names if n.endswith(".dist-info/licenses/LICENSE")]
        if len(licences) != 1:
            problems.append(f"wheel: expected one dist-info/licenses/LICENSE, found {licences}")
        elif wheel.read(licences[0]) != licence:
            problems.append("wheel: LICENSE differs from the repository LICENSE")
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        check_metadata("wheel METADATA", wheel.read(metadata[0]).decode(), problems)

    with tarfile.open(sdists[0]) as sdist:
        members = {m.name: m for m in sdist.getmembers()}
        root = sdists[0].name.removesuffix(".tar.gz")
        for name, label in ((f"{root}/LICENSE", "sdist LICENSE"), (f"{root}/PKG-INFO", "sdist PKG-INFO")):
            if name not in members:
                problems.append(f"{label}: {name} missing")
        if f"{root}/LICENSE" in members and sdist.extractfile(members[f"{root}/LICENSE"]).read() != licence:
            problems.append("sdist: LICENSE differs from the repository LICENSE")
        if f"{root}/PKG-INFO" in members:
            check_metadata("sdist PKG-INFO", sdist.extractfile(members[f"{root}/PKG-INFO"]).read().decode(), problems)

    for problem in problems:
        print("FAIL", problem)
    if not problems:
        print(f"ok  {wheels[0].name}: LICENSE + License-Expression Apache-2.0")
        print(f"ok  {sdists[0].name}: LICENSE + License-Expression Apache-2.0")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
