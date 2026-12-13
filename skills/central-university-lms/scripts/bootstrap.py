#!/usr/bin/env python3
"""Create or reuse an optional Playwright venv for interactive LMS login and DOM diagnostics.

Standard LMS API commands run directly with Python >= 3.10 stdlib and do not require this venv.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent


def pinned_version(package: str) -> str:
    prefix = f"{package}=="
    for line in (SCRIPT_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return line.removeprefix(prefix).strip()
    raise RuntimeError(f"Missing exact {package} pin in scripts/requirements.txt")


PLAYWRIGHT_VERSION = pinned_version("playwright")


def _cache_root() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    if not cache_home:
        cache_home = os.environ.get("LOCALAPPDATA") if os.name == "nt" else str(Path.home() / ".cache")
    return Path(cache_home).expanduser()


def default_venv() -> Path:
    root = _cache_root()
    primary = root / "central-university-lms" / "venv"
    if primary.exists():
        return primary
    legacy = root / "yuzuru-codex-skills" / "central-university-lms" / "venv"
    return legacy if legacy.exists() else primary


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(command: list[str]) -> None:
    subprocess.run(command, check=True, stdout=sys.stderr, stderr=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create or reuse an optional Playwright venv for interactive login and DOM fallback."
    )
    parser.add_argument(
        "--venv",
        type=Path,
        default=Path(os.environ.get("CENTRAL_UNIVERSITY_LMS_VENV", default_venv())),
        help="venv path (default: CENTRAL_UNIVERSITY_LMS_VENV or an OS cache directory)",
    )
    parser.add_argument(
        "--python",
        default=os.environ.get("PYTHON_BIN", sys.executable),
        help="Python used only to create a missing venv",
    )
    args = parser.parse_args()

    python = venv_python(args.venv)
    created = False
    if not python.exists():
        print(f"Creating virtual environment at {args.venv}", file=sys.stderr)
        run([args.python, "-m", "venv", str(args.venv)])
        created = True

    version_check = subprocess.run(
        [str(python), "-c", "import sys; raise SystemExit(sys.version_info < (3, 10))"],
        capture_output=True,
    )
    if version_check.returncode:
        print("Python 3.10 or newer is required by lms.py", file=sys.stderr)
        return 1

    package_check = subprocess.run(
        [
            str(python),
            "-c",
            (
                "from importlib.metadata import version; "
                f"raise SystemExit(version('playwright') != '{PLAYWRIGHT_VERSION}')"
            ),
        ],
        capture_output=True,
    )
    if package_check.returncode:
        print(f"Installing Playwright {PLAYWRIGHT_VERSION} into {args.venv}", file=sys.stderr)
        run([str(python), "-m", "pip", "install", "--requirement", str(SCRIPT_DIR / "requirements.txt")])

    print("Ensuring Chromium is installed", file=sys.stderr)
    run([str(python), "-m", "playwright", "install", "chromium"])
    print(json.dumps({"venv": str(args.venv), "python": str(python), "created": created}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
