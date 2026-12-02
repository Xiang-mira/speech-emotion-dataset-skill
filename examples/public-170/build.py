"""Build the static public example from authored text and synthetic Mandarin audio."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import wave


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from examples.demo_audio import stage_audio
from workspace.store import pipeline


PROSODY = {
    "中性": ("0%", "0%"),
    "开心": ("+13%", "+16%"),
    "悲伤": ("-22%", "-20%"),
    "愤怒": ("+19%", "+3%"),
    "害怕": ("-13%", "+20%"),
    "厌恶": ("-11%", "-12%"),
    "惊讶": ("-5%", "+28%"),
}
MAIN_SCRIPT = '<script>\n"use strict";'
LANDING = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>170 条中文语音情绪评测集 · 公开演示</title>
<style>
body{margin:0;background:#eff6f0;color:#173c30;font:16px/1.65 system-ui,sans-serif}
main{max-width:42rem;margin:8vh auto;padding:clamp(20px,5vw,44px);background:white;border:1px solid #c4daca;
border-radius:16px}h1{line-height:1.2;margin-top:0}a{color:#174c38;font-weight:650}nav{display:flex;gap:10px;flex-wrap:wrap}
nav a{display:block;padding:9px 14px;background:#e6f1e7;border:1px solid #c4daca;border-radius:8px;text-decoration:none}
</style>
<main>
<h1>170 条中文语音情绪评测集</h1>
<p>公开演示沿用七类情绪与三组配额。台词为演示文本，音频为合成普通话。听审练习保存在当前浏览器。</p>
<nav aria-label="示例入口"><a href="inspect/">查看检测器</a><a href="review/">体验双人听审</a><a href="dataset.json">查看样例 JSON</a></nav>
</main>
</html>
"""


def render_audio(samples, site, ffmpeg):
    rows = []
    for sample in samples:
        rate, pitch = PROSODY[sample["intended_label"]]
        sample_id = sample["sample_id"]
        if not re.fullmatch(r"[A-Z0-9]+", sample_id) or sample["audio"] != f"audio/{sample_id}.wav":
            raise ValueError(f"Unexpected public audio path for {sample_id}")
        rows.append({**sample, "demo_rate": rate, "demo_pitch": pitch})
    (site / "audio").mkdir()
    lengths = []
    with tempfile.TemporaryDirectory(prefix="ser-public-speech-") as temporary:
        recorded = stage_audio(rows, Path(temporary), ROOT)
        for row in rows:
            wav = recorded / row["audio"]
            with wave.open(str(wav), "rb") as stream:
                duration = stream.getnframes() / stream.getframerate()
            if duration < 1.75:
                raise ValueError(f"{row['sample_id']} produced less than 1.75 seconds")
            lengths.append(duration)
            output = site / "audio" / (row["sample_id"] + ".mp3")
            subprocess.run([str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error",
                            "-i", str(wav), "-map_metadata", "-1", "-ac", "1", "-ar", "22050",
                            "-codec:a", "libmp3lame", "-b:a", "40k", str(output)], check=True)
    return min(lengths), max(lengths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="an empty publication directory")
    parser.add_argument("--ffmpeg", default=shutil.which("ffmpeg"), help="an FFmpeg executable with libmp3lame")
    args = parser.parse_args()
    site = args.out.resolve()
    if not args.ffmpeg:
        parser.error("Provide FFmpeg using --ffmpeg")
    if site.exists() and any(site.iterdir()):
        parser.error("The publication directory must be empty")
    source = HERE / "dataset.json"
    profile = pipeline.inspection_rules.confirm_profile(pipeline.read_dataset(source), {"profile_id": "ser170-demo"})
    report, raw = pipeline.prepare_inspection(HERE, source, site / "inspect" / "index.html", profile=profile)
    if not report["ok"] or (report["records"], report["unique_texts"], report["pairs"]) != (170, 155, 15):
        raise ValueError(f"Public sample did not pass the 170-item quota: {report['errors']}")
    document = pipeline.read_dataset(source, raw)
    if "annotations" in document:
        raise ValueError("Synthetic demonstration cannot contain a human gold label")
    (site / "dataset.json").write_bytes(raw)
    (site / ".nojekyll").touch()
    (site / "index.html").write_text(LANDING, encoding="utf-8")
    review = site / "review"
    review.mkdir()
    template = (ROOT / "review" / "index.html").read_text(encoding="utf-8")
    if template.count(MAIN_SCRIPT) != 1:
        raise ValueError("Review page script marker was not found")
    (review / "index.html").write_text(template.replace(
        MAIN_SCRIPT, '<script src="review-demo.js"></script>\n' + MAIN_SCRIPT, 1
    ), encoding="utf-8")
    shutil.copyfile(HERE / "review-demo.js", review / "review-demo.js")
    low, high = render_audio(document["samples"], site, args.ffmpeg)
    print(f"170 public audio clips ready ({low:.2f} to {high:.2f} seconds).")


if __name__ == "__main__":
    raise SystemExit(main())
