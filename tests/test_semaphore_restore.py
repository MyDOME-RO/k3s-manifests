import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "semaphore_restore",
    Path(__file__).resolve().parents[1] / "infrastructure/semaphoreui/restore.py",
)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


class RestoreTests(unittest.TestCase):
    def recovery(self):
        recovery = restore.Recovery.__new__(restore.Recovery)
        recovery.states = []
        self.calls = []

        def api(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET":
                if "/deployments/" in path:
                    return {"spec": {"replicas": 1, "selector": {"matchLabels": {"app": "semaphore"}}},
                            "metadata": {"generation": 1},
                            "status": {"availableReplicas": 1, "observedGeneration": 1}}
                if "/pods?" in path or path.endswith("/jobs"):
                    return {"items": []}
                return {"spec": {}}
            return {}

        recovery.api = api
        return recovery

    def run_restore(self, failure=None, connections="0"):
        recovery = self.recovery()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            archives = [directory / filename for filename in (
                "semaphoreui-20261218T003000Z.dump",
                "semaphoreui-20261219T003000Z.dump",
                "semaphoreui-20261220T003000Z.dump.partial",
                "unrelated.dump",
            )]
            for archive in archives:
                archive.write_text("test")
            commands = []

            def command(args, **kwargs):
                commands.append(args)
                if failure and (("--dbname=semaphoreui" in args) if failure == "restore" else args[0] == "pg_restore"):
                    raise subprocess.CalledProcessError(1, args)
                return subprocess.CompletedProcess(args, 0, stdout=connections)

            with patch.object(restore.Path, "iterdir", return_value=iter(archives)), \
                 patch.object(restore.subprocess, "run", side_effect=command), \
                 patch.dict(os.environ, {"PGDATABASE": "semaphoreui", "HOSTNAME": "test"}):
                if failure or connections != "0":
                    with self.assertRaises((subprocess.CalledProcessError, RuntimeError)):
                        recovery.run()
                else:
                    recovery.run()
        return recovery, commands

    def test_latest_completed_archive_and_successful_resumption(self):
        recovery, commands = self.run_restore()
        self.assertTrue(commands[0][-1].endswith("20261219T003000Z.dump"))
        transaction = next(command for command in commands if "--dbname=semaphoreui" in command)
        self.assertIn("--single-transaction", transaction)
        self.assertIn("--clean", transaction)
        self.assertEqual(self.calls[-1][0], "DELETE")
        self.assertEqual(len(recovery.states), 5)
        self.assertTrue(any(body == {"spec": {"replicas": 1}} for _, _, body in self.calls))

    def test_invalid_archive_does_not_pause_services(self):
        self.run_restore(failure="archive")
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.calls))
        self.assertEqual(self.calls[-1][0], "DELETE")

    def test_restore_failure_resumes_and_remains_failed(self):
        self.run_restore(failure="restore")
        self.assertTrue(any(body == {"spec": {"replicas": 1}} for _, _, body in self.calls))
        self.assertEqual(self.calls[-2][2], {"spec": {"suspend": False}})

    def test_connected_clients_block_restore_and_resume_services(self):
        _, commands = self.run_restore(connections="1")
        self.assertFalse(any("--dbname=semaphoreui" in command for command in commands))
        self.assertTrue(any(body == {"spec": {"replicas": 1}} for _, _, body in self.calls))

    def test_missing_backup_does_not_pause_services(self):
        recovery = self.recovery()
        with patch.object(restore.Path, "iterdir", return_value=iter([])), \
             patch.dict(os.environ, {"HOSTNAME": "test"}):
            with self.assertRaisesRegex(RuntimeError, "No completed backup"):
                recovery.run()
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.calls))

    def test_resumption_continues_after_one_api_failure(self):
        recovery = self.recovery()
        recovery.states = [("/first", {"spec": {"suspend": False}}),
                           ("/second", {"spec": {"suspend": False}})]
        calls = []

        def api(method, path, body=None):
            calls.append(path)
            if path == "/second":
                raise OSError("API unavailable")
            return {}

        recovery.api = api
        with self.assertRaisesRegex(RuntimeError, "Could not resume"):
            recovery.resume()
        self.assertEqual(calls, ["/second", "/first"])

    def test_previously_suspended_resource_stays_suspended(self):
        recovery = self.recovery()
        calls = []

        def api(method, path, body=None):
            calls.append((method, body))
            return {"spec": {"suspend": True}}

        recovery.api = api
        recovery.pause("/cronjobs/backup")
        recovery.resume()
        self.assertEqual(calls[-1], ("PATCH", {"spec": {"suspend": True}}))

    def test_existing_restore_lock_does_not_modify_resources(self):
        recovery = self.recovery()
        calls = []

        def api(method, path, body=None):
            calls.append(method)
            raise OSError("Lease already exists")

        recovery.api = api
        with patch.dict(os.environ, {"HOSTNAME": "test"}):
            with self.assertRaisesRegex(OSError, "Lease already exists"):
                recovery.run()
        self.assertEqual(calls, ["POST"])
