"""
Build the release zip for Modrinth.

Usage:
    python tools/build.py                normal build
    python tools/build.py --allow-dirty  build even with uncommitted changes

Steps:
    1. Read the version from the pack.mcmeta description ("§av1.3.0" -> 1.3.0).
    2. Refuse to build if there are uncommitted changes: the zip is made from
       the last commit (HEAD), not from the files on disk.
    3. Run tools/check_refs.py and stop on errors.
    4. Create dist/SPM-RP-v<version>.zip with `git archive`.
       Dev files are excluded via `export-ignore` in .gitattributes.
"""

import json
import re
import subprocess
import sys
from pathlib import Path


PACK_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PACK_ROOT / "dist"
ARCHIVE_NAME = "SPM-RP-v{version}.zip"
VERSION_PATTERN = re.compile(r"v(\d+\.\d+\.\d+)")


def get_version():
    mcmeta = json.loads((PACK_ROOT / "pack.mcmeta").read_text(encoding="utf-8-sig"))
    match = VERSION_PATTERN.search(mcmeta["pack"]["description"])
    return match.group(1) if match else None


def get_uncommitted_changes():
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=PACK_ROOT, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def run_checks():
    checker = PACK_ROOT / "tools" / "check_refs.py"
    result = subprocess.run([sys.executable, str(checker), "--no-unused"], cwd=PACK_ROOT)
    return result.returncode == 0


def create_archive(archive_path):
    archive_path.parent.mkdir(exist_ok=True)
    subprocess.run(
        ["git", "archive", "--format=zip", "-o", str(archive_path), "HEAD"],
        cwd=PACK_ROOT, check=True,
    )


def main():
    version = get_version()
    if version is None:
        print("Cannot find a version (v1.2.3) in the pack.mcmeta description.")
        return 1
    print(f"Version: {version}")

    changes = get_uncommitted_changes()
    if changes and "--allow-dirty" not in sys.argv:
        print("\nUncommitted changes (they would NOT be in the zip):")
        print(changes)
        print("\nCommit them first, or pass --allow-dirty to build HEAD as is.")
        return 1

    if not run_checks():
        print("Build cancelled: fix the errors above.")
        return 1

    archive_path = OUTPUT_DIR / ARCHIVE_NAME.format(version=version)
    create_archive(archive_path)

    size_mb = archive_path.stat().st_size / 1024 / 1024
    print(f"Built {archive_path.relative_to(PACK_ROOT)} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
