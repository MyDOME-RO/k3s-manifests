import hashlib
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


BACKUPS = Path("/backups/k3s-applications/vaultwarden")
STAGING = Path("/staging/work")
DATA = Path("/data")
PREVIOUS = ".vaultwarden-restore-previous"
BACKUP_NAME = re.compile(r"vaultwarden-[0-9]{8}T[0-9]{6}Z")
FILES = ("database.dump", "data.tar.gz")
DB_HOST = "postgres-db-rw.postgresql.svc.cluster.local"
DB_HOSTS = {
    "postgres-db-rw",
    "postgres-db-rw.postgresql",
    "postgres-db-rw.postgresql.svc",
    DB_HOST,
}


def database_env():
    url = urlsplit(Path("/run/secrets/vaultwarden/database-url").read_text().strip())
    if (
        url.scheme not in ("postgres", "postgresql")
        or url.hostname not in DB_HOSTS
        or url.port not in (None, 5432)
        or url.path != "/vaultwarden"
        or not url.username
        or not url.password
    ):
        raise ValueError("Vaultwarden database URL does not match the expected database")
    env = os.environ.copy()
    env.update({
        "PGHOST": DB_HOST,
        "PGPORT": "5432",
        "PGDATABASE": "vaultwarden",
        "PGUSER": unquote(url.username),
        "PGPASSWORD": unquote(url.password),
        "PGSSLMODE": "verify-full",
        "PGSSLROOTCERT": "/etc/postgresql-ca/ca.crt",
        "PGCONNECT_TIMEOUT": "15",
    })
    return env


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def verify(directory):
    checksums = json.loads((directory / "checksums.json").read_text())
    if not isinstance(checksums, dict) or set(checksums) != set(FILES):
        raise ValueError("Invalid backup checksum manifest")
    for name in FILES:
        path = directory / name
        if path.is_symlink() or not path.is_file() or digest(path) != checksums[name]:
            raise ValueError(f"Backup checksum failed: {name}")


def validate_data_archive(path):
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts
            if (
                member.name.startswith("/")
                or ".." in parts
                or PREVIOUS in parts
                or not (member.isfile() or member.isdir())
            ):
                raise ValueError(f"Unsafe data archive entry: {member.name!r}")
            if member.isfile():
                with archive.extractfile(member) as content:
                    for _ in iter(lambda: content.read(1024 * 1024), b""):
                        pass


def validate_dump(path):
    subprocess.run(["pg_restore", "--file=/dev/null", str(path)], check=True, timeout=1800)
