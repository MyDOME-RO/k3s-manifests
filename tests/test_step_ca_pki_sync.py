import base64
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "infrastructure/step-ca/scripts/pki-sync.sh"

FAKE_KUBECTL = """\
#!/bin/sh
echo "$*" >> "$FAKE/calls"
case "$*" in
  *"get secret intermediate-ca-2-secret"*) cat "$FAKE/source" ;;
  *"create configmap"*|*"create secret"*) echo "kind: Fake" ;;
  *"get statefulset"*"-o name"*) cat "$FAKE/exists" ;;
  *"get statefulset"*) cat "$FAKE/checksum" ;;
  *"patch statefulset"*) printf '%s' "$*" | sed 's/.*checksum":"\\([0-9a-f]*\\)".*/\\1/' > "$FAKE/checksum" ;;
esac
"""


def pem(label):
    return base64.b64encode(f"-----BEGIN {label}-----\n".encode()).decode()


class StepCaPkiSyncTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fake = Path(temp.name)
        kubectl = self.fake / "kubectl"
        kubectl.write_text(textwrap.dedent(FAKE_KUBECTL))
        kubectl.chmod(0o755)
        self.write_source(pem("CERT"), pem("KEY"), pem("ROOT"))
        (self.fake / "exists").write_text("statefulset.apps/step-ca-step-certificates\n")
        (self.fake / "checksum").write_text("")

    def write_source(self, *fields):
        (self.fake / "source").write_text(" ".join(fields))

    def sync(self):
        (self.fake / "calls").write_text("")
        env = {**os.environ, "FAKE": str(self.fake), "PATH": f"{self.fake}{os.pathsep}{os.environ['PATH']}"}
        result = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        return result.returncode, (self.fake / "calls").read_text()

    def test_restarts_only_when_the_intermediate_changes(self):
        code, calls = self.sync()
        self.assertEqual(code, 0)
        self.assertEqual(calls.count("apply --server-side"), 2)
        self.assertIn("patch statefulset", calls)

        self.assertNotIn("patch statefulset", self.sync()[1])

        self.write_source(pem("RENEWED"), pem("KEY"), pem("ROOT"))
        self.assertIn("patch statefulset", self.sync()[1])

    def test_publishes_before_the_statefulset_exists(self):
        (self.fake / "exists").write_text("")
        code, calls = self.sync()
        self.assertEqual(code, 0)
        self.assertEqual(calls.count("apply --server-side"), 2)
        self.assertNotIn("patch statefulset", calls)

    def test_incomplete_source_changes_nothing(self):
        self.write_source(pem("CERT"), pem("KEY"), "<no value>")
        code, calls = self.sync()
        self.assertNotEqual(code, 0)
        self.assertNotIn("apply", calls)
        self.assertNotIn("patch", calls)


if __name__ == "__main__":
    unittest.main()
