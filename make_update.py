"""Build a Jarvis update package (.zip) to drop on the dashboard's Updates page.

    venv\\Scripts\\python.exe make_update.py 2.3.0 "Short title" --note "What changed" --note "..." \\
        [--stage update_packages\\staging\\2.3.0] [--file brain.py --file dashboard_ui\\index.html] [--delete old.py]

--stage DIR   every file under DIR goes in, at the same relative path (stage changed files here instead of editing
              the live ones, so Jarvis doesn't restart until the package is installed)
--file PATH   take this file from the live Jarvis folder as it is now
--delete PATH remove this file when the package is installed
Writes update_packages\\jarvis-update-<version>.zip and checks it with the same rules the dashboard uses.
"""
import argparse
import io
import json
import sys
import zipfile
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT_DIR = BASE / "update_packages"


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a Jarvis update package")
    ap.add_argument("version")
    ap.add_argument("title")
    ap.add_argument("--note", action="append", default=[])
    ap.add_argument("--stage")
    ap.add_argument("--file", action="append", default=[])
    ap.add_argument("--delete", action="append", default=[])
    a = ap.parse_args()

    files: dict[str, bytes] = {}
    if a.stage:
        stage = (BASE / a.stage).resolve() if not Path(a.stage).is_absolute() else Path(a.stage)
        for p in sorted(stage.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                files[p.relative_to(stage).as_posix()] = p.read_bytes()
    for f in a.file:
        p = BASE / f
        if not p.is_file():
            sys.exit(f"{f} doesn't exist")
        files[p.relative_to(BASE).as_posix()] = p.read_bytes()

    manifest = {"format": 1, "version": a.version, "title": a.title, "notes": a.note, "date": date.today().isoformat(),
                "files": sorted(files), "delete": [d.replace("\\", "/") for d in a.delete]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("update.json", json.dumps(manifest, indent=1))
        for rel, blob in files.items():
            z.writestr("files/" + rel, blob)
    data = buf.getvalue()

    sys.path.insert(0, str(BASE))
    import packages
    try:
        packages.read_package(data)  # same checks as the dashboard: paths, protected folders, Python syntax
    except ValueError as exc:
        sys.exit(f"Package rejected: {exc}")
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"jarvis-update-{a.version}.zip"
    out.write_bytes(data)
    print(f"Built {out} ({len(data) // 1024} KB): {len(files)} file(s), {len(a.delete)} deletion(s)")
    for rel in sorted(files):
        print("  +", rel)
    for rel in a.delete:
        print("  -", rel)


if __name__ == "__main__":
    main()
