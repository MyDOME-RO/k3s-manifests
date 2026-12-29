import shutil

from backup_common import BACKUP_NAME, BACKUPS, FILES, STAGING, verify


def main():
    candidates = sorted(
        path for path in BACKUPS.iterdir()
        if not path.is_symlink() and path.is_dir() and BACKUP_NAME.fullmatch(path.name)
    )
    if not candidates:
        raise RuntimeError("No completed Vaultwarden backup found")
    source = candidates[-1]
    print(f"Selected backup: {source.name}", flush=True)
    for name in (*FILES, "checksums.json"):
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Invalid backup file: {name}")
        shutil.copyfile(path, STAGING / name)
    verify(STAGING)


if __name__ == "__main__":
    main()
