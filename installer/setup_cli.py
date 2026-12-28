"""Portable CLI setup installer for Labha Sutra (stdlib only before venv exists)."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BANNER = "Labha Sutra — Portable Setup Installer"
MIN_PYTHON = (3, 11)
WINGET_COMMAND = "winget install Python.Python.3.12"
REQUIRED_PACKAGES = ("nh3", "pillow")
PACKAGE_IMPORTS = (
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("nh3", "nh3"),
    ("Pillow", "PIL"),
    ("pydantic", "pydantic"),
)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _configure_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def project_root(override: str | None = None) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _probe_python(cmd: list[str]) -> tuple[str, str] | None:
    code = (
        "import sys; "
        "print('%d.%d.%d' % sys.version_info[:3]); "
        "print(sys.executable); "
        "raise SystemExit(0 if sys.version_info >= (3, 11) else 3)"
    )
    try:
        result = subprocess.run(
            cmd + ["-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    version, executable = lines[-2], lines[-1]
    if not Path(executable).is_file():
        return None
    return version, executable


def find_system_python() -> tuple[str, str] | None:
    """Return (version, executable) for a host Python >= 3.11.

    When this script is frozen by PyInstaller, sys.executable is the setup .exe
    and sys.version_info is the bundled runtime, not a host Python installation.
    """
    if not getattr(sys, "frozen", False) and sys.version_info >= MIN_PYTHON:
        return "%d.%d.%d" % sys.version_info[:3], sys.executable

    candidates = [
        ["py", "-3.12"],
        ["py", "-3.11"],
        ["py", "-3.13"],
        ["py", "-3.14"],
        ["py", "-3"],
        ["python"],
        ["python3.12"],
        ["python3.11"],
        ["python3.13"],
        ["python3"],
        ["python"],
    ]
    seen: set[tuple[str, ...]] = set()
    for cmd in candidates:
        key = tuple(cmd)
        if key in seen:
            continue
        seen.add(key)
        found = _probe_python(cmd)
        if found:
            return found
    return None


def _missing_python_message() -> None:
    print("[ERROR] Python 3.11 or newer was not found on this PC.")
    print("Install Python with this exact command, then run setup again:")
    print(f"    {WINGET_COMMAND}")
    print("You can also download Python 3.12 from https://www.python.org/downloads/")


def requirement_packages(req_path: Path) -> set[str]:
    try:
        text = req_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    names: set[str] = set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9_.-]*)", line)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


def validate_project(root: Path) -> tuple[Path | None, str | None]:
    req_path = root / "apps" / "api" / "requirements.txt"
    main_py = root / "apps" / "api" / "app" / "main.py"
    if not req_path.is_file() or not main_py.is_file():
        return None, (
            f"Labha Sutra project files were not found under {root}.\n"
            "Keep LabhaSutraSetup.exe in the labha-sutra folder (next to run.bat and apps/)."
        )
    names = requirement_packages(req_path)
    missing = [pkg for pkg in REQUIRED_PACKAGES if pkg not in names]
    if missing:
        return None, (
            f"apps/api/requirements.txt is missing required package(s): {', '.join(missing)}."
        )
    return req_path, None


def venv_python_path(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def run_command(cmd: list[str], cwd: Path | None = None) -> int:
    display = " ".join(str(part) for part in cmd)
    print(f"  > {display}")
    try:
        return subprocess.call([str(part) for part in cmd], cwd=str(cwd) if cwd else None)
    except OSError as exc:
        print(f"[ERROR] Could not run command: {exc}")
        return 1


def check_imports(venv_python: Path) -> tuple[bool, str]:
    imports = ", ".join(imp for _, imp in PACKAGE_IMPORTS)
    code = f"import {imports}; print('Sanity imports OK: {imports}')"
    try:
        result = subprocess.run(
            [str(venv_python), "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if result.returncode == 0:
        print((result.stdout or "").strip() or "Sanity imports OK.")
        return True, ""
    detail = (result.stderr or result.stdout or "").strip()
    return False, detail


def ask_yes_no(prompt: str, default: bool = True) -> bool:
    while True:
        try:
            answer = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False
        if answer == "":
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print("Please answer y or n.")


def launch_app(root: Path, venv_python: Path) -> int:
    if os.name == "nt":
        run_bat = root / "run.bat"
        if run_bat.is_file():
            try:
                return subprocess.call(["cmd", "/c", str(run_bat)], cwd=str(root))
            except OSError as exc:
                print(f"[ERROR] Could not launch run.bat: {exc}")
                return 1
    else:
        run_sh = root / "run.sh"
        if run_sh.is_file():
            try:
                return subprocess.call(["bash", str(run_sh)], cwd=str(root))
            except OSError as exc:
                print(f"[ERROR] Could not launch run.sh: {exc}")
                return 1
    api_dir = root / "apps" / "api"
    return run_command(
        [str(venv_python), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=api_dir,
    )


def check_only_report(root: Path, req_path: Path, py_version: str, py_exe: str) -> int:
    print("\n--- Check only (no files will be changed) ---")
    print(f"Project root : {root}")
    print(f"Requirements : {req_path} ({', '.join(REQUIRED_PACKAGES)} listed)")
    print(f"System Python: {py_version} ({py_exe})")

    venv_dir = root / ".venv"
    venv_python = venv_python_path(venv_dir)
    ready = True
    if not venv_python.is_file():
        print(f"Virtual env  : MISSING ({venv_dir})")
        ready = False
    else:
        print(f"Virtual env  : OK ({venv_dir})")
        ok, detail = check_imports(venv_python)
        if ok:
            print("Dependencies : OK")
        else:
            print("Dependencies : MISSING or broken")
            if detail:
                for line in detail.splitlines()[-8:]:
                    print(f"  {line}")
            ready = False

    env_file = root / ".env"
    env_example = root / ".env.example"
    if env_file.exists():
        print(".env         : present (left untouched)")
    elif env_example.exists():
        print(".env         : missing (installer would copy .env.example; check-only left it untouched)")
    else:
        print(".env         : missing and .env.example not found")
    print("Database     : not touched")

    if ready:
        print("\nResult: READY - dependencies verified. Run without --check-only to install/launch.")
        return 0
    print("\nResult: NOT READY - run LabhaSutraSetup.exe normally to create .venv and install dependencies.")
    return 1


def main() -> int:
    _configure_output()
    parser = argparse.ArgumentParser(description="Portable setup installer for Labha Sutra.")
    parser.add_argument(
        "--check-only", "--dry-run", dest="check_only", action="store_true",
        help="Verify Python/venv/dependencies without installing, copying .env, or launching.",
    )
    parser.add_argument(
        "--root", default=None,
        help="Path to the labha-sutra project folder (defaults to the folder containing this exe/script).",
    )
    args = parser.parse_args()

    print("=" * 62)
    print(f"  {BANNER}")
    print("=" * 62)

    root = project_root(args.root)
    print(f"Project folder: {root}")
    req_path, error = validate_project(root)
    if error or req_path is None:
        print(f"[ERROR] {error}")
        return 1

    found = find_system_python()
    if not found:
        _missing_python_message()
        return 2
    py_version, py_exe = found

    if args.check_only:
        return check_only_report(root, req_path, py_version, py_exe)

    print(f"System Python: {py_version} ({py_exe})")
    venv_dir = root / ".venv"
    venv_python = venv_python_path(venv_dir)

    if not venv_python.is_file():
        print("\n[1/5] Creating virtual environment (.venv)...")
        rc = run_command([py_exe, "-m", "venv", str(venv_dir)], cwd=root)
        if rc != 0 or not venv_python.is_file():
            print("[ERROR] Could not create .venv. Make sure Python 3.11+ includes the venv module.")
            return 1
    else:
        print("\n[1/5] Virtual environment already exists (.venv) - reusing it.")

    print("\n[2/5] Upgrading pip...")
    rc = run_command([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"], cwd=root)
    if rc != 0:
        print("[ERROR] Could not upgrade pip. Check your internet connection and try again.")
        return 1

    print("\n[3/5] Installing dependencies from apps/api/requirements.txt...")
    rc = run_command(
        [str(venv_python), "-m", "pip", "install", "-r", str(req_path)],
        cwd=root,
    )
    if rc != 0:
        print("[ERROR] Dependency installation failed. Check the output above and your internet connection.")
        return 1

    print("\n[4/5] Preparing .env...")
    env_file = root / ".env"
    env_example = root / ".env.example"
    if env_file.exists():
        print("Existing .env kept unchanged.")
    elif env_example.exists():
        try:
            shutil.copyfile(env_example, env_file)
        except OSError as exc:
            print(f"[ERROR] Could not create .env from .env.example: {exc}")
            return 1
        print("Created .env from .env.example.")
        print("Reminder: fill in SMTP / WhatsApp credentials in .env later before live sending.")
    else:
        print("No .env or .env.example found - skipping .env creation (defaults will be used).")

    print("\n[5/5] Checking installed dependencies...")
    ok, detail = check_imports(venv_python)
    if not ok:
        print("[ERROR] Dependency sanity check failed.")
        if detail:
            for line in detail.splitlines()[-8:]:
                print(f"  {line}")
        return 1

    print("\nSetup complete.")
    if ask_yes_no("\nLaunch Labha Sutra now? [Y/n]: "):
        print("\nStarting Labha Sutra...")
        rc = launch_app(root, venv_python)
        if rc != 0:
            print(f"\n[INFO] Labha Sutra exited with code {rc}. If you stopped it yourself, that is normal.")
            print("Next time, start it with run.bat (Windows) or ./run.sh (Linux/macOS).")
    else:
        print("\nDone. Start later with run.bat (Windows) or ./run.sh (Linux/macOS).")
    return 0


def pause_before_exit() -> None:
    try:
        input("Press Enter to exit...")
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    _check_only_invoked = any(arg in ("--check-only", "--dry-run") for arg in sys.argv[1:])
    try:
        _exit_code = main()
    except KeyboardInterrupt:
        print("\nSetup cancelled.")
        _exit_code = 130
    except Exception as exc:  # keep double-click failures readable instead of crashing
        print(f"\n[ERROR] Unexpected setup failure: {exc}")
        _exit_code = 1
    if not _check_only_invoked and os.name == "nt":
        pause_before_exit()
    sys.exit(_exit_code)
