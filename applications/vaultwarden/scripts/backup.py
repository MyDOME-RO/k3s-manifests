import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backup_common import (
    BACKUP_NAME, BACKUPS, FILES, STAGING, database_env, digest,
    validate_data_archive, validate_dump,
)


def main():
    os.umask(0o077)
    BACKUPS.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    name = now.strftime("vaultwarden-%Y%m%dT%H%M%SZ")
    temporary = None
    try:
        temporary = tempfile.mkdtemp(prefix=".vaultwarden-partial-", dir=BACKUPS)
        directory = Path(temporary)
        shutil.copyfile(STAGING / "data.tar.gz", directory / "data.tar.gz")
        validate_data_archive(directory / "data.tar.gz")
        subprocess.run(
            ["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file=" + str(directory / "database.dump")],
            env=database_env(), check=True, timeout=1800,
        )
        validate_dump(directory / "database.dump")
        (directory / "checksums.json").write_text(json.dumps({name: digest(directory / name) for name in FILES}) + "\n")
        directory.rename(BACKUPS / name)
        temporary = None
        print(f"Backup completed: {name}", flush=True)
    finally:
        if temporary is not None:
            shutil.rmtree(temporary)

    cutoff = now - timedelta(days=14)
    for path in BACKUPS.iterdir():
        if path.is_symlink() or not path.is_dir() or not BACKUP_NAME.fullmatch(path.name):
            continue
        try:
            timestamp = datetime.strptime(path.name, "vaultwarden-%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if timestamp < cutoff:
            shutil.rmtree(path)
            print(f"Deleted expired backup: {path.name}", flush=True)


if __name__ == "__main__":
    main()
