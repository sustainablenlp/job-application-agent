"""Prepare a version-only release commit; publishing is handled by CI."""
import argparse
from pathlib import Path
import re
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[1]
METADATA = ROOT / "pyproject.toml"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def version():
    value = tomllib.loads(METADATA.read_text())["project"]["version"]
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value):
        raise ValueError("Expected a semantic X.Y.Z version")
    return value


def bump(value, kind):
    parts = list(map(int, value.split(".")))
    index = ("major", "minor", "patch").index(kind)
    parts[index] += 1
    parts[index + 1:] = [0] * (2 - index)
    return ".".join(map(str, parts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--auto-patch", action="store_true")
    group.add_argument("--print-version", action="store_true")
    args = parser.parse_args()
    current = version()
    if args.print_version:
        print(current)
        return
    if git("status", "--porcelain"):
        raise SystemExit("Release preparation requires a clean working tree")
    kind = "patch" if args.auto_patch else input("Bump [major/minor/patch]: ").strip()
    if kind not in ("major", "minor", "patch"):
        raise SystemExit("Release cancelled: invalid bump")
    target = bump(current, kind)
    if git("tag", "--list", f"v{target}"):
        raise SystemExit(f"Tag v{target} already exists")
    message = f"chore(release): v{target}"
    if not args.auto_patch:
        message = input(f"Commit message [{message}]: ").strip() or message
        if input(f"Commit {current} -> {target}? [y/N] ").lower() != "y":
            return
    original = METADATA.read_text()
    updated, count = re.subn(
        r'(?m)^version\s*=\s*"' + re.escape(current) + r'"\s*$',
        f'version = "{target}"', original,
    )
    if count != 1:
        raise SystemExit("Expected exactly one version declaration")
    try:
        METADATA.write_text(updated)
        if version() != target:
            raise ValueError("Version verification failed")
        git("commit", "-m", message, "--", "pyproject.toml")
    except Exception:
        METADATA.write_text(original)
        raise


if __name__ == "__main__":
    main()
