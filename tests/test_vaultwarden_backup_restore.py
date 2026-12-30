import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "applications/vaultwarden/scripts"))
import backup
import backup_common as common
import restore
import stage_restore


def archive(path, name="attachments/item", content=b"attachment", link=False):
    with tarfile.open(path, "w:gz") as stream:
        entry = tarfile.TarInfo(name)
        entry.uid = os.getuid()
        entry.gid = os.getgid()
        if link:
            entry.type = tarfile.SYMTYPE
            entry.linkname = "/etc"
            stream.addfile(entry)
        else:
            entry.size = len(content)
            stream.addfile(entry, io.BytesIO(content))


def backup_set(directory):
    directory.mkdir()
    (directory / "database.dump").write_bytes(b"database")
    archive(directory / "data.tar.gz")
    (directory / "checksums.json").write_text(json.dumps({
        name: common.digest(directory / name) for name in common.FILES
    }))


class BackupTests(unittest.TestCase):
    def test_archive_init_tolerates_only_root_directory_change(self):
        manifest_path = Path(__file__).resolve().parents[1] / "applications/vaultwarden/backup.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        init = manifest["spec"]["jobTemplate"]["spec"]["template"]["spec"]["initContainers"][0]
        script = init["command"][-1]
        warning = "tar: .: file changed as we read it"
        cases = (
            (0, "", True),
            (1, warning + "\n", True),
            (1, "tar: ./attachment: file changed as we read it\n", False),
            (1, warning + "\ntar: ./attachment: file changed as we read it\n", False),
            (2, warning + "\n", False),
        )
        for status, stderr, succeeds in cases:
            with self.subTest(status=status, stderr=stderr), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                binaries = root / "bin"
                binaries.mkdir()
                for name, body in (
                    ("tar", 'printf "%s" "$TAR_STDERR" >&2\nexit "$TAR_STATUS"\n'),
                    ("chown", ': > "$CHOWN_MARKER"\n'),
                ):
                    executable = binaries / name
                    executable.write_text("#!/bin/sh\n" + body)
                    executable.chmod(0o755)
                marker = root / "chown-called"
                env = os.environ.copy()
                env.update({
                    "PATH": str(binaries) + os.pathsep + env["PATH"],
                    "TAR_STATUS": str(status),
                    "TAR_STDERR": stderr,
                    "CHOWN_MARKER": str(marker),
                })
                result = subprocess.run(
                    ["/bin/sh", "-ec", script.replace("/staging/work", str(root / "work"))],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode == 0, succeeds)
                self.assertEqual(marker.exists(), succeeds)
                if status == 1 and succeeds:
                    self.assertIn("best-effort online backup", result.stderr)

    def test_database_url_uses_verified_tls_and_decodes_credentials(self):
        url = "postgresql://vaultwarden:p%40ss%3Aword@postgres-db-rw.postgresql.svc.cluster.local:5432/vaultwarden"
        with patch.object(Path, "read_text", return_value=url):
            env = common.database_env()
        self.assertEqual(env["PGPASSWORD"], "p@ss:word")
        self.assertEqual(env["PGSSLMODE"], "verify-full")
        self.assertEqual(env["PGDATABASE"], "vaultwarden")
        with patch.object(Path, "read_text", return_value=url.replace("/vaultwarden", "/other")):
            with self.assertRaises(ValueError):
                common.database_env()

    def test_backup_publishes_complete_set_and_prunes_only_old_matching_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staging = root / "staging"
            staging.mkdir()
            archive(staging / "data.tar.gz")
            backups = root / "backups"
            backups.mkdir()
            old = backups / "vaultwarden-20200101T000000Z"
            old.mkdir()
            unrelated = backups / "unrelated"
            unrelated.mkdir()

            def command(args, **kwargs):
                if args[0] == "pg_dump":
                    Path(next(arg[7:] for arg in args if arg.startswith("--file="))).write_bytes(b"database")
                return subprocess.CompletedProcess(args, 0)

            with patch.object(backup, "BACKUPS", backups), patch.object(backup, "STAGING", staging), \
                 patch.object(backup, "database_env", return_value={}), \
                 patch.object(common.subprocess, "run", side_effect=command):
                backup.main()
            completed = [path for path in backups.iterdir() if common.BACKUP_NAME.fullmatch(path.name)]
            self.assertEqual(len(completed), 1)
            common.verify(completed[0])
            self.assertFalse(old.exists())
            self.assertTrue(unrelated.exists())

    def test_failed_dump_never_publishes_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staging = root / "staging"
            staging.mkdir()
            archive(staging / "data.tar.gz")
            backups = root / "backups"
            with patch.object(backup, "BACKUPS", backups), patch.object(backup, "STAGING", staging), \
                 patch.object(backup, "database_env", return_value={}), \
                 patch.object(common.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "pg_dump")):
                with self.assertRaises(subprocess.CalledProcessError):
                    backup.main()
            self.assertEqual(list(backups.iterdir()), [])

    def test_stage_selects_latest_completed_and_detects_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backups = root / "backups"
            backups.mkdir()
            backup_set(backups / "vaultwarden-20260101T000000Z")
            newest = backups / "vaultwarden-20260102T000000Z"
            backup_set(newest)
            (backups / ".vaultwarden-partial-new").mkdir()
            staging = root / "staging"
            staging.mkdir()
            with patch.object(stage_restore, "BACKUPS", backups), patch.object(stage_restore, "STAGING", staging):
                stage_restore.main()
                common.verify(staging)
                (newest / "database.dump").write_bytes(b"corrupt")
                with self.assertRaisesRegex(ValueError, "checksum failed"):
                    stage_restore.main()

    def test_archive_rejects_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.tar.gz"
            for name, link in (("../outside", False), ("link", True), (common.PREVIOUS + "/file", False)):
                archive(path, name=name, link=link)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    common.validate_data_archive(path)


class RestoreTests(unittest.TestCase):
    def recovery(self):
        recovery = restore.Recovery.__new__(restore.Recovery)
        recovery.states = []
        recovery.maintenance_started = False
        self.calls = []

        def api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET":
                if "/deployments/" in path:
                    return {"spec": {"replicas": 1}, "metadata": {"generation": 1},
                            "status": {"observedGeneration": 1, "availableReplicas": 1}}
                if "/pods?" in path or path.endswith("/jobs"):
                    return {"items": []}
                return {"spec": {}}
            return {}

        recovery.api = api
        return recovery

    def test_invalid_archive_does_not_enter_maintenance(self):
        recovery = self.recovery()
        with patch.object(restore, "verify", side_effect=ValueError("invalid")), \
             patch.dict(os.environ, {"HOSTNAME": "test"}):
            with self.assertRaises(ValueError):
                recovery.run()
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.calls))
        self.assertEqual(self.calls[-1][0], "DELETE")

    def test_failure_after_maintenance_retains_lock_and_stays_paused(self):
        recovery = self.recovery()
        with patch.object(restore, "verify"), patch.object(restore, "validate_dump"), \
             patch.object(restore, "validate_data_archive"), patch.object(restore, "database_env", return_value={}), \
             patch.object(recovery, "backups_finished", return_value=True), \
             patch.object(restore.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "psql")), \
             patch.dict(os.environ, {"HOSTNAME": "test"}), tempfile.TemporaryDirectory() as tmp, \
             patch.object(restore, "DATA", Path(tmp)):
            with self.assertRaises(subprocess.CalledProcessError):
                recovery.run()
        self.assertTrue(any(body == {"spec": {"replicas": 0}} for _, _, body in self.calls))
        self.assertFalse(any(method == "DELETE" for method, _, _ in self.calls))
        self.assertFalse(any(body == {"spec": {"replicas": 1}} for _, _, body in self.calls))

    def test_previous_data_blocks_restore_before_maintenance(self):
        recovery = self.recovery()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / common.PREVIOUS).mkdir()
            with patch.object(restore, "DATA", Path(tmp)), patch.object(restore, "verify"), \
                 patch.object(restore, "validate_dump"), patch.object(restore, "validate_data_archive"), \
                 patch.dict(os.environ, {"HOSTNAME": "test"}):
                with self.assertRaisesRegex(RuntimeError, "Previous restore data"):
                    recovery.run()
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.calls))

    def test_success_restores_data_and_resumes_original_states(self):
        recovery = self.recovery()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir()
            staging = root / "staging"
            backup_set(staging)
            (data / "old").write_text("old")
            real_run = subprocess.run

            def command(args, **kwargs):
                if args[0] == "psql":
                    return subprocess.CompletedProcess(args, 0, stdout="0")
                if args[0] == "tar":
                    return real_run(args, **kwargs)
                return subprocess.CompletedProcess(args, 0)

            with patch.object(restore, "DATA", data), patch.object(restore, "STAGING", staging), \
                 patch.object(restore, "validate_dump"), \
                 patch.object(restore, "database_env", return_value={}), \
                 patch.object(restore.subprocess, "run", side_effect=command), \
                 patch.dict(os.environ, {"HOSTNAME": "test"}):
                recovery.run()
            self.assertEqual((data / common.PREVIOUS / "old").read_text(), "old")
            self.assertEqual((data / "attachments/item").read_bytes(), b"attachment")
        self.assertTrue(any(body == {"spec": {"replicas": 1}} for _, _, body in self.calls))
        self.assertEqual(self.calls[-1][0], "DELETE")
        backup_check = next(i for i, (method, path, _) in enumerate(self.calls) if method == "GET" and path.endswith("/jobs"))
        scale_down = next(i for i, (_, _, body) in enumerate(self.calls) if body == {"spec": {"replicas": 0}})
        self.assertLess(backup_check, scale_down)


if __name__ == "__main__":
    unittest.main()
