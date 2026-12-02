import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from workspace.handoff import verify_ticket
from workspace.remote import import_on_host, import_remote
from workspace.store import WorkspaceStore


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://detector.example.test:8843"


class RemoteSyncTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config_file = self.root / "workspace.remote.json"
        self.config = {"ssh_host": "configured-alias", "repository": "/srv/draft 'owner'/app",
                       "storage": "/srv/draft owner/data", "origin": ORIGIN, "admin_port": 8767}
        self.raw = b"\xef\xbb\xbf" + (ROOT / "examples/home-recording-list/dataset.json").read_bytes()

    def write_config(self):
        self.config_file.write_text(json.dumps(self.config), encoding="utf-8")

    def test_configured_ssh_carries_exact_bytes_and_quotes_paths(self):
        self.write_config()
        digest = hashlib.sha256(self.raw).hexdigest()
        response = {"sha": digest, "url": f"{ORIGIN}/?open={digest}.100.{'a' * 64}#dataset={digest}"}
        filename = "draft'01.json"
        with patch("workspace.remote.subprocess.run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(response).encode(), stderr=b"")) as run:
            self.assertEqual(import_remote(self.raw, filename, self.config_file), response)
            args = run.call_args.args[0]
            self.assertIn("StrictHostKeyChecking=yes", args)
            self.assertEqual(args[-2], self.config["ssh_host"])
            self.assertEqual(shlex.split(args[-1]), [
                "python3", "/srv/draft 'owner'/app/run.py", "remote-inspect", "--storage",
                "/srv/draft owner/data", "--port", "8767", "--workspace-url", ORIGIN,
                f"--filename={filename}",
            ])
            self.assertEqual(run.call_args.kwargs["input"], self.raw)

    def test_invalid_config_and_changed_version_do_not_yield_links(self):
        self.config["ssh_host"] = "-oProxyCommand=ignored"
        self.write_config()
        with patch("workspace.remote.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "SSH"):
                import_remote(self.raw, "dataset.json", self.config_file)
            run.assert_not_called()
        self.config["ssh_host"] = "configured-alias"
        self.write_config()
        with patch("workspace.remote.subprocess.run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=b'{"sha":"other","url":"https://elsewhere.example/"}', stderr=b"")):
            with self.assertRaisesRegex(ValueError, "不一致"):
                import_remote(self.raw, "dataset.json", self.config_file)

    def test_host_requires_live_store_and_signs_the_imported_version(self):
        storage = self.root / "data"
        secret = "1a" * 32
        with patch("workspace.remote.verified_secret", return_value=None):
            with self.assertRaisesRegex(ValueError, "尚未启动"):
                import_on_host(self.raw, "dataset.json", storage, 8767, ORIGIN)
            self.assertFalse(storage.exists())
        with patch("workspace.remote.verified_secret", return_value=secret) as proof:
            report = import_on_host(self.raw, "dataset.json", storage, 8767, ORIGIN)
            proof.assert_called_once_with(storage.resolve(), 8767)
        sha = hashlib.sha256(self.raw).hexdigest()
        self.assertEqual(WorkspaceStore(storage).list_history()[0]["sha"], sha)
        link = urlsplit(report["url"])
        self.assertEqual(link.netloc, "detector.example.test:8843")
        self.assertEqual(link.fragment, f"dataset={sha}")
        self.assertEqual(verify_ticket(secret, parse_qs(link.query)["open"][0]), sha)
