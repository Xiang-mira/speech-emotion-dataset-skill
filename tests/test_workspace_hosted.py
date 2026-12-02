"""Exercise hosted route handling with the headers of a loopback HTTPS proxy."""

from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlencode, urlsplit

from workspace.handoff import PROOF_PATH, signature, url_for_dataset
from workspace.server import AdminHandler, RoleHandler, Workspace, https_origin, read_admin_secret
from test_workflow_http import ROOT, listener


ORIGIN = "https://review.internal.test:8843"
HOST = urlsplit(ORIGIN).netloc
SECRET = "test" + "1" * 32


class HostedWorkspaceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = Workspace(self.root, ORIGIN, ORIGIN, SECRET)
        self.admin = self.start(AdminHandler)
        self.review = self.start(RoleHandler)

    def start(self, handler):
        server, _ = listener(handler, self.workspace)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def request(self, port, path, *, data=None, headers=None, host=HOST):
        method = "GET" if data is None else "POST"
        request_headers = {"Host": host, **(headers or {})}
        connection = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request(method, path, body=data, headers=request_headers)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_hosted_workspace_login_and_dataset_upload(self):
        status, headers, page = self.request(self.admin, "/")
        self.assertEqual(status, 200)
        self.assertIn(b'method="post"', page)
        self.assertIn("form-action 'self'", headers["Content-Security-Policy"])
        self.assertNotIn(SECRET.encode(), page)
        self.assertEqual(self.request(self.admin, "/", host="other.test")[0], 403)
        self.assertEqual(self.request(self.admin, "/?key=" + SECRET)[0], 401)
        form = urlencode({"password": SECRET, "dataset": "a" * 64})
        form_headers = {"Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN}
        for origin in ("http://" + HOST, "https://other.test", None):
            invalid_headers = {**form_headers, "Origin": origin} if origin else {
                "Content-Type": form_headers["Content-Type"],
            }
            self.assertEqual(self.request(self.admin, "/login", data=form, headers=invalid_headers)[0], 403)
        self.assertEqual(self.request(self.admin, "/login", data="password=wrong", headers=form_headers)[0], 401)
        status, headers, _ = self.request(self.admin, "/login", data=form, headers=form_headers)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/#dataset=" + "a" * 64)
        cookie = headers["Set-Cookie"]
        self.assertNotIn(SECRET, cookie)
        for attribute in ("Secure", "HttpOnly", "SameSite=Strict"):
            self.assertIn(attribute, cookie)
        api = "/api/workspace/datasets"
        upload = (ROOT / "examples" / "home-recording-list" / "dataset.json").read_bytes()
        browser = {"Cookie": cookie.split(";", 1)[0], "X-Workspace-Action": "1"}
        self.assertEqual(self.request(self.admin, api, data=upload, headers=browser)[0], 403)
        status, _, result = self.request(self.admin, api, data=upload, headers={**browser, "Origin": ORIGIN})
        self.assertEqual(status, 200, result)
        self.assertEqual(len(json.loads(result)["dataset"]["samples"]), 6)

    def test_hosted_inspection_ticket_and_local_only_proof(self):
        sha = "c" * 64
        url = urlsplit(url_for_dataset(self.admin, self.workspace.runtime_secret, sha))
        status, headers, _ = self.request(self.admin, "/?" + url.query)
        self.assertEqual(status, 303)
        self.assertIn("Secure", headers["Set-Cookie"])
        self.assertEqual(headers["Location"], "/#dataset=" + sha)
        self.assertEqual(self.request(self.admin, "/?" + url.query + "0")[0], 401)
        nonce = "a" * 32
        proof_path = PROOF_PATH + "?nonce=" + nonce
        self.assertEqual(self.request(self.admin, proof_path)[0], 404)
        status, _, proof = self.request(self.admin, proof_path, host=f"127.0.0.1:{self.admin}")
        self.assertEqual(status, 200)
        self.assertEqual(proof.decode(), signature(self.workspace.runtime_secret, "proof", nonce))

    def test_review_landing_has_no_batch_data(self):
        status, headers, page = self.request(self.review, "/review/")
        self.assertEqual(status, 200)
        self.assertIn(b"id=\"invitation\"", page)
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertIsNone(headers["Set-Cookie"])
        self.assertEqual(self.request(self.review, "/review/", host="other.test")[0], 403)
        self.assertEqual(self.request(self.review, "/review/", data=b"{}", headers={"Origin": "http://" + HOST})[0], 403)

    def test_hosted_settings(self):
        path = self.root / "admin.key"
        path.write_text(SECRET + "\n", encoding="ascii")
        self.assertEqual(read_admin_secret(path), SECRET)
        self.assertEqual(https_origin("https://REVIEW.INTERNAL.TEST:443/", "工作台"), "https://review.internal.test")
        for invalid in ("http://example.test", ORIGIN + "/prefix", ORIGIN + "?query=y", ORIGIN + "#frag"):
            with self.assertRaises(ValueError):
                https_origin(invalid, "工作台")
