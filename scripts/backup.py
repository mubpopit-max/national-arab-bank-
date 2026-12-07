#!/usr/bin/env python3
"""Create a consistent SQLite backup and a separate archive of customer uploads."""
import os
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

database = Path(os.getenv("PROMASTER_DATABASE", "/data/promaster.db"))
uploads = Path(os.getenv("PROMASTER_UPLOAD_FOLDER", "/data/uploads"))
backup_root = Path(os.getenv("PROMASTER_BACKUP_FOLDER", "/data/backups"))
backup_root.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

if not database.is_file():
    raise SystemExit(f"Database not found: {database}")

db_target = backup_root / f"promaster-{stamp}.sqlite3"
with sqlite3.connect(database) as source, sqlite3.connect(db_target) as target:
    source.backup(target)
    result = target.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        db_target.unlink(missing_ok=True)
        raise SystemExit(f"Database integrity check failed: {result}")

archive = backup_root / f"promaster-uploads-{stamp}.zip"
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
    if uploads.exists():
        for item in uploads.rglob("*"):
            if item.is_file():
                bundle.write(item, item.relative_to(uploads.parent))

print(f"Database backup: {db_target}")
print(f"Uploads backup: {archive}")
