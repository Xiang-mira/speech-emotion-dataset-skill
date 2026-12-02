"""Synchronize a draft to a configured host using the owner's SSH session."""

from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
from urllib.parse import urlsplit

from workspace.handoff import url_for_dataset, verified_secret
from workspace.store import MAX_DATASET_BYTES, WorkspaceStore


CONFIG_NAME = "workspace.remote.json"


def https_origin(value):
    if not isinstance(value, str) or not value.startswith("https://") or re.search(r"[\s\\]", value):
        raise ValueError("远程工作台须使用 HTTPS 根地址")
    url = urlsplit(value)
    if (not url.hostname or url.username is not None or url.password is not None
            or url.path not in ("", "/") or "?" in value or "#" in value
            or (url.port is not None and not 1 <= url.port <= 65535)):
        raise ValueError("远程工作台须使用 HTTPS 根地址")
    return f"https://{url.netloc.lower()}"


def absolute_remote_path(value):
    if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError("远程部署路径须为绝对 POSIX 路径")
    path = PurePosixPath(value)
    if not path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
        raise ValueError("远程部署路径须为绝对 POSIX 路径")
    return path


def port_number(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("远程工作台端口须为 1 至 65535")
    return value


def import_on_host(raw, filename, storage, port, origin):
    origin = https_origin(origin)
    storage = Path(storage).resolve()
    port = port_number(port)
    secret = verified_secret(storage, port)
    if not secret:
        raise ValueError("服务器检测器尚未启动，或存储目录与运行实例不一致")
    record = WorkspaceStore(storage).import_dataset(raw, filename)
    local_url = urlsplit(url_for_dataset(port, secret, record["sha"]))
    return {
        "sha": record["sha"], "status": record["status"], "errors": record["check"]["errors"],
        "warnings": record["check"]["warnings"],
        "url": f"{origin}/?{local_url.query}#{local_url.fragment}",
    }


def import_remote(raw, filename, config_file):
    config = json.loads(config_file.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("远程工作台配置须为 JSON 对象")
    host = config.get("ssh_host")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", host):
        raise ValueError("请在远程工作台配置填写本机已有的 SSH 主机别名")
    repository = absolute_remote_path(config.get("repository"))
    storage = absolute_remote_path(config.get("storage"))
    origin = https_origin(config.get("origin"))
    port = port_number(config.get("admin_port", 8767))
    if not raw or len(raw) > MAX_DATASET_BYTES:
        raise ValueError("待录 JSON 须为非空文件，最大 8 MiB")

    command = shlex.join([
        "python3", str(repository / "run.py"), "remote-inspect", "--storage", str(storage),
        "--port", str(port), "--workspace-url", origin, f"--filename={filename}",
    ])
    try:
        result = subprocess.run([
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=8", host, command,
        ], input=raw, capture_output=True, timeout=55, check=True)
    except subprocess.TimeoutExpired as error:
        raise ValueError("连接远程检测器超时，请检查内网和 SSH 连接") from error
    except subprocess.CalledProcessError as error:
        raise ValueError("远程检测器导入未获确认，请检查内网、SSH 和服务器服务状态") from error

    report = json.loads(result.stdout)
    expected = sha256(raw).hexdigest()
    if not isinstance(report, dict) or report.get("sha") != expected or not isinstance(report.get("url"), str):
        raise ValueError("远程检测器返回的版本与本地 JSON 不一致")
    url = urlsplit(report["url"])
    if (f"{url.scheme}://{url.netloc}" != origin or url.path != "/" or url.fragment != f"dataset={expected}"
            or not re.fullmatch(rf"open={expected}\.[0-9]{{1,12}}\.[0-9a-f]{{64}}", url.query)):
        raise ValueError("远程检测器返回的链接与配置或文件版本不一致")
    return {key: report[key] for key in ("sha", "status", "errors", "warnings", "url") if key in report}
