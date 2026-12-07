"""Create a consistent SQLite + uploads backup for PRO MASTER.

Run from the project root:
    python scripts/backup_promaster.py
Optional destination:
    python scripts/backup_promaster.py /backups
"""
import os
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = Path(os.getenv("PROMASTER_DATABASE", os.getenv("NAB_DATABASE", "promaster.db")))
UPLOADS = Path(os.getenv("PROMASTER_UPLOAD_FOLDER", "static/uploads"))
DESTINATION = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(os.getenv("PROMASTER_BACKUP_FOLDER", "backups"))


def main():
    source = DATABASE if DATABASE.is_absolute() else ROOT / DATABASE
    uploads = UPLOADS if UPLOADS.is_absolute() else ROOT / UPLOADS
    destination = DESTINATION if DESTINATION.is_absolute() else ROOT / DESTINATION
    if not source.is_file():
        raise SystemExit(f"Database file not found: {source}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = destination / f"pro-master-backup-{stamp}"
    target.mkdir(parents=True, exist_ok=False)

    backup_db = target / "promaster.db"
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src:
        with sqlite3.connect(backup_db) as dst:
            src.backup(dst)
            result = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise RuntimeError(f"SQLite integrity check failed: {result}")

    uploads_zip = target / "uploads.zip"
    with zipfile.ZipFile(uploads_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if uploads.exists():
            for path in uploads.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(uploads.parent))
    print(f"Backup created: {target}")
    print(f"Database: {backup_db}")
    print(f"Uploads archive: {uploads_zip}")


if __name__ == "__main__":
    main()
