"""Local recording workspace and a separate, role-only review listener."""

from contextlib import ExitStack
import csv
import hashlib
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qs, quote, unquote, urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from review.server import Handler, ReviewError, ReviewStore
from workspace.handoff import PROOF_PATH, publish_runtime, signature, verify_ticket
from workspace.recordings import import_recordings, list_revisions, revision_path
from workspace.store import WorkspaceStore


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "speech-emotion-dataset"
INSPECTOR = SKILL / "assets" / "speech_emotion_dataset_inspector.html"
PIPELINE = SKILL / "scripts" / "pipeline.py"
API = "/api/workspace"
JSON_LIMIT = 16 * 1024 * 1024
ZIP_LIMIT = 1024 * 1024 * 1024
REVIEW_ROUTE = re.compile(r"/review/([a-zA-Z0-9_-]{1,80})/([a-zA-Z0-9_-]{1,80})(/.*)?")
DELIVERY_FILES = (
    "dataset.final.json", "manifest.jsonl", "final.csv", "audit.csv",
    "speaker-roster.csv", "audio-evidence.json", "delivery.zip",
)


class Workspace:
    def __init__(self, directory, review_origin=None):
        self.store = WorkspaceStore(directory)
        self.review_origin = review_origin
        self.admin_token = secrets.token_urlsafe(32)
        self.runtime_secret = secrets.token_hex(32)
        self.reviews = {}
        self.lock = threading.RLock()

    def review(self, batch, revision):
        directory = revision_path(self.store.batch_path(batch), revision)
        with self.lock:
            if directory not in self.reviews:
                self.reviews[directory] = ReviewStore(directory)
            return self.reviews[directory]

    def artifacts(self, batch, revision, export_id=None):
        directory = revision_path(self.store.batch_path(batch), revision) / "deliveries"
        if export_id is None:
            sessions = [p for p in directory.glob("*") if p.is_dir() and re.fullmatch(r"[0-9a-f]{24}", p.name)]
            if not sessions:
                return []
            export_id = max(sessions, key=lambda p: p.stat().st_mtime_ns).name
        prefix = f"{API}/batches/{batch}/deliveries/{revision}/{export_id}"
        return [{"name": name, "url": f"{prefix}/{name}"} for name in DELIVERY_FILES
                if (directory / export_id / name).is_file()]

    def latest_status(self, batch, revision=None):
        revisions = list_revisions(self.store.batch_path(batch))
        if revision is None and revisions:
            revision = revisions[0]["revision"]
        current = None
        if revision is not None:
            store = self.review(batch, revision)
            prefix = f"{self.review_origin}/review/{batch}/{revision}/"
            current = {
                "revision": revision,
                "review_links": {role: f"{prefix}?key={token}" for role, token in store.credentials().items()},
                "stats": store.manager_summary(),
                "artifacts": self.artifacts(batch, revision),
            }
        return {"batch_id": batch, "revisions": revisions, "latest": current}

    def finalize(self, batch, revision, profile):
        store = self.review(batch, revision)
        with self.lock:
            return self._finalize(batch, revision, store, profile)

    def _finalize(self, batch, revision, store, profile):
        fields, rows = store.export("r1")
        audit_fields, audit_rows = store.export("r1", True)
        # Audio is tied to the reviewed bytes. Detect a replacement before publishing.
        for sid in store.rows:
            if issue := store.audio_error(sid):
                raise ReviewError(f"{sid}：{issue}")
        destinations = store.root / "deliveries"
        destinations.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=store.root, prefix=".delivery-") as temp:
            output = Path(temp) / "delivery"
            output.mkdir()
            write_csv(output / "final.csv", fields, rows)
            write_csv(output / "audit.csv", audit_fields, audit_rows)
            evidence = store.digests
            export_id = hashlib.sha256(json.dumps({
                "final": rows, "audit": audit_rows, "profile": profile, "audio": evidence,
            }, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
            target = destinations / export_id
            if target.exists():
                return self.artifacts(batch, revision, export_id)
            final_dataset = output / "dataset.final.json"
            invoke_pipeline("finalize", "--project", store.root, "--final", output / "final.csv",
                            "--out", final_dataset)
            if profile is not None:
                profile_file = Path(temp) / "profile.json"
                profile_file.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
                invoke_pipeline("export", "--project", store.root, "--dataset", final_dataset,
                                "--profile", profile_file, "--out", output / "manifest.jsonl")
            roster = json.loads((self.store.batch_path(batch) / "release.json").read_text(encoding="utf-8"))["roster"]
            write_csv(output / "speaker-roster.csv", ["speaker_id", "录制人", "性别"], [
                {"speaker_id": sid, "录制人": item["name"], "性别": item["gender"]}
                for sid, item in roster.items()
            ])
            (output / "audio-evidence.json").write_text(
                json.dumps({"revision": revision, "sha256": evidence}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            with ZipFile(output / "delivery.zip", "w", ZIP_DEFLATED, compresslevel=1) as archive:
                for name in ("dataset.final.json", "audio-evidence.json"):
                    archive.write(output / name, name)
                if (output / "manifest.jsonl").exists():
                    # The standalone export uses paths relative to its own location.
                    # In the ZIP, put it beside dataset.final.json and use the packaged paths.
                    manifest = output / "manifest.jsonl"
                    packed_profile = {**profile, "audio_base": "project"}
                    profile_file.write_text(json.dumps(packed_profile, ensure_ascii=False), encoding="utf-8")
                    packed_manifest = Path(temp) / manifest.name
                    invoke_pipeline("export", "--project", store.root, "--dataset", final_dataset,
                                    "--profile", profile_file, "--out", packed_manifest)
                    archive.write(packed_manifest, manifest.name)
                for sid, row in store.rows.items():
                    archive.write(store.paths[sid], row["audio"])
                    if store.audio_error(sid):
                        raise ReviewError(f"{sid} 的 WAV 在打包期间变化，请恢复后重试")
            output.rename(target)
        return self.artifacts(batch, revision, export_id)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def invoke_pipeline(command, *args):
    result = subprocess.run([sys.executable, "-B", str(PIPELINE), command, *map(str, args)],
                            capture_output=True, encoding="utf-8", timeout=600)
    if result.returncode:
        try:
            errors = json.loads(result.stdout)["errors"]
        except (KeyError, ValueError):
            raise ReviewError("生成评测交付失败，请检查定稿和评分配置") from None
        parts = []
        for item in errors[:12]:
            ids = "、".join(item.get("sample_ids", []))
            parts.append(f"{ids} {item['detail']}".strip())
        raise ReviewError("。".join(parts))


class ServiceHandler(Handler):
    @property
    def workspace(self):
        return self.server.workspace

    def dispatch(self, operation):
        try:
            operation()
        except ReviewError as error:
            self.json({"error": str(error)}, error.status)
        except FileNotFoundError:
            self.json({"error": "未找到此数据版本、批次或文件"}, 404)
        except ValueError as error:
            self.json({"error": str(error)}, 400)
        except (TimeoutError, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
            print(f"Workspace request failed ({type(error).__name__})", file=sys.stderr)
            self.json({"error": "工作台保存或读取失败，请检查存储目录和可用空间"}, 500)

    def length(self, limit):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ReviewError("请求长度无效") from None
        if not 0 < size <= limit:
            raise ReviewError("请求体为空或超出允许大小", 413)
        return size

    def json_body(self):
        data = json.loads(self.rfile.read(self.length(JSON_LIMIT)))
        if not isinstance(data, dict):
            raise ValueError("请求应为 JSON 对象")
        return data

    def download(self, file, name=None):
        mime = {
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".zip": "application/zip", ".csv": "text/csv; charset=utf-8",
            ".json": "application/json", ".jsonl": "application/x-ndjson",
        }[file.suffix]
        with file.open("rb") as stream:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
            disposition = f'attachment; filename="{file.name}"'
            if name:
                disposition += f"; filename*=UTF-8''{quote(name, safe='')}"
            self.send_header("Content-Disposition", disposition)
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(stream, self.wfile, length=256 * 1024)


class AdminHandler(ServiceHandler):
    def login(self, location):
        self.respond(303, extra=(
            ("Set-Cookie", f"workspace_access={self.workspace.admin_token}; Path=/; HttpOnly; SameSite=Strict"),
            ("Location", location),
        ))

    def route(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "").lower()
        if not ipaddress.ip_address(self.client_address[0]).is_loopback or host not in {
            f"127.0.0.1:{port}", f"localhost:{port}",
        }:
            raise ReviewError("管理工作台仅在本机使用", 403)
        path = urlsplit(self.path)
        args = parse_qs(path.query)
        if self.command in ("GET", "HEAD"):
            if path.path == PROOF_PATH:
                nonce = args.get("nonce", [""])[0]
                if not re.fullmatch(r"[0-9a-f]{32}", nonce):
                    raise ReviewError("本机工作台验证请求无效", 400)
                self.respond(200, signature(self.workspace.runtime_secret, "proof", nonce).encode("ascii"),
                             "text/plain; charset=ascii")
                return None, None
            if path.path == "/" and "open" in args:
                sha = verify_ticket(self.workspace.runtime_secret, args["open"][0])
                if sha is None:
                    raise ReviewError("这个检测入口已失效，请从本机工作台打开，或使用独立检测页", 401)
                self.login(f"/#dataset={sha}")
                return None, None
            if path.path == "/" and "key" in args:
                if not secrets.compare_digest(args["key"][0], self.workspace.admin_token):
                    raise ReviewError("管理入口无效", 401)
                self.login("/")
                return None, None
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        key = cookies.get("workspace_access")
        if not key or not secrets.compare_digest(key.value, self.workspace.admin_token):
            raise ReviewError("请使用启动终端提供的管理工作台入口", 401)
        if self.command == "POST" and (self.headers.get("X-Workspace-Action") != "1" or
                self.headers.get("Origin", f"http://{host}") != f"http://{host}"):
            raise ReviewError("仅接受工作台页面提交", 403)
        return path.path, args

    def read(self):
        route, args = self.route()
        if route is None:
            return
        if route == "/":
            asset = INSPECTOR.read_bytes().replace(b"<body>", b'<body data-workspace="1">', 1)
            return self.respond(200, asset, "text/html; charset=utf-8")
        parts = route[len(API) + 1:].split("/") if route.startswith(API + "/") else []
        store = self.workspace.store
        if parts == ["history"]:
            return self.json({"history": store.list_history(), "batches": store.list_batches()})
        if len(parts) == 2 and parts[0] == "datasets":
            return self.json(store.get_dataset(parts[1]))
        if len(parts) >= 3 and parts[0] == "batches":
            batch, action = parts[1:3]
            folder = store.batch_path(batch)
            if action == "workbook" and len(parts) == 3:
                return self.download(folder / "recording-list.xlsx", "录制清单.xlsx")
            if action == "status" and len(parts) == 3:
                return self.json(self.workspace.latest_status(batch, args.get("revision", [None])[0]))
            if action == "deliveries" and len(parts) == 6:
                revision, export_id, name = parts[3:]
                if name in DELIVERY_FILES and re.fullmatch(r"[0-9a-f]{24}", export_id):
                    return self.download(revision_path(folder, revision) / "deliveries" / export_id / name)
        raise ReviewError("地址不存在", 404)

    def write(self):
        route, args = self.route()
        parts = route[len(API) + 1:].split("/") if route.startswith(API + "/") else []
        store = self.workspace.store
        if parts == ["datasets"]:
            return self.json(store.import_dataset(self.rfile.read(self.length(JSON_LIMIT)),
                                                  unquote(self.headers.get("X-Filename", "dataset.json"))))
        if len(parts) == 3 and parts[0] == "datasets":
            sha, action = parts[1:]
            data = self.json_body()
            if action == "audit":
                return self.json(store.save_audit(sha, data))
            if action == "preview":
                return self.json(store.preview(sha, data.get("roster", {})))
            if action == "release":
                batch, _ = store.release(sha, data.get("roster", {}))
                return self.json({"batch_id": batch, "workbook_url": f"{API}/batches/{batch}/workbook"})
        if len(parts) == 3 and parts[0] == "batches":
            batch, action = parts[1:]
            folder = store.batch_path(batch)
            if action == "archive":
                commit = args.get("commit", ["0"])[0] == "1"
                replace = args.get("replace", ["0"])[0] == "1"
                channel = args.get("channel", [""])[0]
                if channel and not re.fullmatch(r"[0-9]{1,3}", channel):
                    raise ValueError("通道编号使用从 0 起的整数")
                return self.archive(folder, commit, replace, int(channel) if channel else None)
            if action == "finalize":
                data = self.json_body()
                revision, profile = data.get("revision"), data.get("profile")
                if not isinstance(revision, str) or (profile is not None and not isinstance(profile, dict)):
                    raise ValueError("需要听审版本和可选的 JSON 评分配置")
                return self.json({"artifacts": self.workspace.finalize(batch, revision, profile)})
        raise ReviewError("地址不存在", 404)

    def archive(self, folder, commit, replace, channel):
        remaining = self.length(ZIP_LIMIT)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".upload-") as pending:
            source = Path(pending) / "upload.zip"
            with source.open("wb") as output:
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ReviewError("ZIP 上传中断，请重新选择文件")
                    output.write(chunk)
                    remaining -= len(chunk)
            with self.workspace.lock:
                report = import_recordings(folder, source, commit=commit, replace=replace, channel=channel)
        report.pop("project_dir", None)
        self.json(report)


class RoleHandler(ServiceHandler):
    @property
    def store(self):
        return self.workspace.review(self.batch, self.revision)

    def dispatch(self, operation):
        original = urlsplit(self.path)
        match = REVIEW_ROUTE.fullmatch(original.path)
        if not match:
            return self.json({"error": "听审地址不存在"}, 404)
        self.batch, self.revision, suffix = match.groups()
        self.prefix = f"/review/{self.batch}/{self.revision}/"
        self.path = (suffix or "/") + ("?" + original.query if original.query else "")
        return super().dispatch(operation)

    def respond(self, status, data=b"", mime="application/json; charset=utf-8", extra=()):
        def attribute(name, value):
            if name == "Location" and value == "/":
                return self.prefix
            if name == "Set-Cookie":
                value = value.replace("Path=/;", f"Path={self.prefix};")
                if self.workspace.review_origin.startswith("https://"):
                    value += "; Secure"
            return value
        return super().respond(status, data, mime, [(name, attribute(name, value)) for name, value in extra])


def serve(directory, port, review_port, review_origin=None):
    if review_origin:
        url = urlsplit(review_origin)
        if (url.scheme != "https" or not url.hostname or url.path not in ("", "/")
                or url.query or url.fragment or url.username is not None or url.password is not None):
            raise ValueError("对外听审地址应为受控 HTTPS 站点的根地址")
        review_origin = f"https://{url.netloc}"
    workspace = Workspace(directory, review_origin)
    with ExitStack() as cleanup:
        admin = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", port), AdminHandler))
        reviewer = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", review_port), RoleHandler))
        admin.workspace = reviewer.workspace = workspace
        review_port = reviewer.server_address[1]
        if not review_origin:
            workspace.review_origin = f"http://127.0.0.1:{review_port}"
        runtime = publish_runtime(workspace.store.root, admin.server_address[1], workspace.runtime_secret)
        cleanup.callback(runtime.unlink, missing_ok=True)
        worker = threading.Thread(target=reviewer.serve_forever, daemon=True)
        worker.start()
        print(f"管理工作台 http://127.0.0.1:{admin.server_address[1]}/?key={workspace.admin_token}", flush=True)
        print(f"听审入口 {workspace.review_origin}（本机监听 127.0.0.1:{review_port}）", flush=True)
        try:
            admin.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            reviewer.shutdown()
            worker.join()
