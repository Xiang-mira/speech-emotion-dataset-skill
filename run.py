"""Run the local inspection and speech review tools."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from examples.demo_audio import ensure_demo_audio


ROOT = Path(__file__).resolve().parent


def demo_project(mode):
    """Create a fresh working copy once. Restarting preserves actual votes."""
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    target = work / ("demo" if mode == "joint" else "demo-third")
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=work) as temporary:
            copy = Path(temporary) / "demo"
            shutil.copytree(ROOT / "examples" / "demo", copy, ignore=shutil.ignore_patterns(".review"))
            config = copy / "config.json"
            settings = json.loads(config.read_text(encoding="utf-8"))
            settings["review_mode"] = mode
            config.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            try:
                copy.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    if not (target / "collection.csv").is_file() or not (target / "config.json").is_file():
        raise ValueError(f"演示工作目录缺少清单或配置，请检查 {target}")
    ensure_demo_audio(target, ROOT)
    return target


def main():
    parser = argparse.ArgumentParser(description="语音情绪评测集 · 本地验收")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="打开有六段合成音频的本地演示")
    demo.add_argument("--mode", choices=("joint", "third"), default="joint")
    review = commands.add_parser("review", help="打开自己的项目目录")
    review.add_argument("--project", required=True, type=Path)
    workspace = commands.add_parser("workspace", help="打开数据质检、XLSX 导出与 ZIP 听审工作台")
    workspace.add_argument("--workspace-url", help="服务器反向代理的 HTTPS 根地址")
    workspace.add_argument("--admin-secret-file", type=Path, help="服务器检测器登录密钥文件")
    inspect = commands.add_parser("inspect", help="检查 JSON、生成自带数据的检查页并同步已配置的工作台")
    inspect.add_argument("--project", required=True, type=Path)
    inspect.add_argument("--dataset", type=Path, help="指定项目目录以外的 JSON 文件")
    inspect.add_argument("--out", type=Path, help="指定独立检查页的输出路径")
    for command in (workspace, inspect):
        command.add_argument("--storage", type=Path, default=ROOT / "work" / "workspace")
        command.add_argument("--port", type=int, default=8767)
        command.add_argument("--review-port", type=int, default=8768)
        command.add_argument("--review-url", help="团队内网反向代理的 HTTPS 根地址")
    for command in (demo, review):
        command.add_argument("--port", type=int, default=8765)
    remote = commands.add_parser("remote-inspect", help="在部署服务器上从标准输入导入 JSON")
    remote.add_argument("--storage", type=Path, required=True)
    remote.add_argument("--port", type=int, default=8767)
    remote.add_argument("--workspace-url", required=True)
    remote.add_argument("--filename", required=True)
    args = parser.parse_args()
    try:
        if args.command == "workspace":
            from workspace.server import serve

            serve(args.storage.resolve(), args.port, args.review_port, args.review_url,
                  workspace_origin=args.workspace_url, admin_secret_file=args.admin_secret_file)
            return 0
        if args.command == "remote-inspect":
            from workspace.remote import import_on_host
            from workspace.store import MAX_DATASET_BYTES

            raw = sys.stdin.buffer.read(MAX_DATASET_BYTES + 1)
            report = import_on_host(raw, args.filename, args.storage, args.port, args.workspace_url)
            print(json.dumps(report, ensure_ascii=False))
            return 0
        if args.command == "inspect":
            from workspace.handoff import import_for_inspection
            from workspace.remote import CONFIG_NAME, import_remote
            from workspace.store import pipeline

            report, raw = pipeline.prepare_inspection(args.project, args.dataset, args.out)
            source = Path(report["dataset"])
            config = ROOT / CONFIG_NAME
            try:
                if config.exists():
                    report["workspace"] = import_remote(raw, source.name, config)
                else:
                    report["workspace"] = import_for_inspection(
                        source, args.storage.resolve(), args.port, args.review_port, args.review_url, raw=raw
                    )
            except (OSError, ValueError, RuntimeError) as error:
                report["workspace"] = {"url": None, "reason": str(error)}
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 1
        project = demo_project(args.mode) if args.command == "demo" else args.project.resolve()
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + "\n")
    return subprocess.call(
        [sys.executable, "-B", str(ROOT / "review" / "server.py"), "--project", str(project), "--port", str(args.port)],
        env={**os.environ, "PYTHONUTF8": "1"},
    )


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
