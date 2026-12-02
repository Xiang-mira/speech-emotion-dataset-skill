"""Import a generated JSON and prepare a local link to its exact draft."""

import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

from workspace.store import MAX_DATASET_BYTES, WorkspaceStore


PROOF_PATH = "/api/workspace/runtime-proof"
TICKET_LIFETIME = 24 * 60 * 60
ROOT = Path(__file__).resolve().parents[1]


def signature(secret, purpose, value):
    return hmac.digest(bytes.fromhex(secret), f"{purpose}:{value}".encode("ascii"), "sha256").hex()


def runtime_file(storage, port):
    return storage / ".runtime" / f"admin-{port}.json"


def publish_runtime(storage, port, secret):
    path = runtime_file(storage, port)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        source = Path(handle.name)
        json.dump({"secret": secret, "pid": os.getpid()}, handle)
    try:
        source.replace(path)
    finally:
        source.unlink(missing_ok=True)
    return path


def verified_secret(storage, port):
    try:
        path = runtime_file(storage, port)
        with path.open("r", encoding="utf-8") as handle:
            entry = json.loads(handle.read(1024))
        secret = entry["secret"]
        if not isinstance(secret, str) or not re.fullmatch(r"[0-9a-f]{64}", secret):
            return None
        nonce = secrets.token_hex(16)
        connection = HTTPConnection("127.0.0.1", port, timeout=0.4)
        try:
            connection.request("GET", f"{PROOF_PATH}?nonce={nonce}")
            response = connection.getresponse()
            if response.status == 200:
                proof = response.read(65)
                expected = signature(secret, "proof", nonce).encode("ascii")
                if hmac.compare_digest(proof, expected):
                    return secret
        finally:
            connection.close()
    except (OSError, ValueError, KeyError, TypeError, HTTPException):
        pass
    return None


def start_workspace(storage, port, review_port, review_origin):
    command = [sys.executable, "-B", str(ROOT / "run.py"), "workspace", "--storage", str(storage),
               "--port", str(port), "--review-port", str(review_port)]
    if review_origin:
        command.extend(("--review-url", review_origin))
    options = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
               if os.name == "nt" else {"start_new_session": True})
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PYTHONUTF8": "1"}, **options)


def url_for_dataset(port, secret, sha):
    value = f"{sha}.{int(time.time()) + TICKET_LIFETIME}"
    ticket = f"{value}.{signature(secret, 'open', value)}"
    return f"http://127.0.0.1:{port}/?open={ticket}#dataset={sha}"


def verify_ticket(secret, ticket):
    if re.fullmatch(r"[0-9a-f]{64}\.[0-9]{1,12}\.[0-9a-f]{64}", ticket):
        sha, expires, proof = ticket.split(".")
        now = int(time.time())
        if now <= int(expires) <= now + TICKET_LIFETIME:
            if hmac.compare_digest(proof, signature(secret, "open", f"{sha}.{expires}")):
                return sha
    return None


def import_for_inspection(dataset_file, storage, port=8767, review_port=8768, review_origin=None, *, raw=None):
    """Put the original JSON into the standard store and reuse its loopback server."""
    if not 1 <= port <= 65535 or not 0 <= review_port <= 65535:
        raise ValueError("工作台端口须为 1 至 65535，听审端口也可设为 0")
    dataset_file, storage = Path(dataset_file), Path(storage).resolve()
    if raw is None:
        with dataset_file.open("rb") as handle:
            raw = handle.read(MAX_DATASET_BYTES + 1)
    record = WorkspaceStore(storage).import_dataset(raw, dataset_file.name)
    result = {"sha": record["sha"], "status": record["status"], "errors": record["check"]["errors"],
              "warnings": record["check"]["warnings"], "url": None}
    secret = verified_secret(storage, port)
    if not secret:
        try:
            process = start_workspace(storage, port, review_port, review_origin)
        except OSError:
            result["reason"] = "已保存到工作台历史，当前无法启动本机服务"
            return result
        deadline = time.monotonic() + 6
        while not secret and time.monotonic() < deadline:
            time.sleep(0.12)
            secret = verified_secret(storage, port)
            if process.poll() is not None:
                # A concurrent startup may have acquired the port first.
                deadline = min(deadline, time.monotonic() + 0.7)
    if secret:
        result["url"] = url_for_dataset(port, secret, result["sha"])
    else:
        result["reason"] = "已保存到工作台历史，未能核验可访问的本机服务，请检查端口和启动配置"
    return result
