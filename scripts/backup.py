"""Labha Sutra backup: SQLite (online backup API, WAL-safe) + uploads/ into a timestamped zip.

Run:  python scripts/backup.py        (keeps the newest 14 zips in backups/)
No secrets are included (.env is never copied).
"""
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = ROOT / "backups"
KEEP = 14


def find_db() -> Path:
    for cand in (ROOT / "labha_sutra.db", ROOT / "apps" / "api" / "labha_sutra.db"):
        if cand.is_file():
            return cand
    return ROOT / "labha_sutra.db"


def main() -> int:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    zip_path = BACKUP_DIR / f"labha-{stamp}.zip"
    tmp_db = BACKUP_DIR / f".tmp-{stamp}.db"

    db_path = find_db()
    if db_path.is_file():
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(tmp_db))
        try:
            with dst:
                src.backup(dst)
        finally:
            src.close(); dst.close()
    uploads = ROOT / "apps" / "api" / "uploads"

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        if tmp_db.is_file():
            z.write(tmp_db, "labha_sutra.db")
        if uploads.is_dir():
            for f in uploads.rglob("*"):
                if f.is_file():
                    z.write(f, str(Path("uploads") / f.relative_to(uploads)))
        z.writestr("BACKUP-INFO.txt",
                   f"Labha Sutra backup {stamp}\nDB: {db_path}\nRestore: stop the server, "
                   f"replace labha_sutra.db in the zip, restart. .env is NOT included (copy it separately/securely).\n")

    if tmp_db.exists():
        tmp_db.unlink()
    zips = sorted(BACKUP_DIR.glob("labha-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in zips[KEEP:]:
        old.unlink(missing_ok=True)
    print(f"Backup written: {zip_path} ({zip_path.stat().st_size // 1024} KB, keeping last {KEEP})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
