#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".3gp", ".m4v", ".avi", ".mkv", ".webm"}


def target_dimensions(width, height, max_edge):
    scale = min(1.0, max_edge / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def probe(path):
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)
    ], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffprobe failed")
    data = json.loads(result.stdout)
    stream = data.get("streams", [{}])[0]
    duration = float(data.get("format", {}).get("duration") or 0)
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if not duration or not width or not height:
        raise RuntimeError("missing duration or dimensions")
    return width, height, duration


def unique_mp4_destination(source):
    destination = source if source.suffix.lower() == ".mp4" else source.with_suffix(".mp4")
    if destination == source or not destination.exists():
        return destination
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:10]
    return destination.with_name(f"{destination.stem}-{digest}{destination.suffix}")


def compress(source, destination, duration, cap_bytes, max_edge):
    target_bytes = int(cap_bytes * 0.94)
    video_bitrate = max(80_000, int(target_bytes * 8 / duration - 48_000))
    video_bitrate = min(video_bitrate, 2_500_000)
    scale = (
        f"scale={max_edge}:{max_edge}:force_original_aspect_ratio=decrease,"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    )
    temp = destination.with_name(f".{destination.name}.recompress.tmp.mp4")
    try:
        for attempt in range(1, 6):
            if temp.exists():
                temp.unlink()
            current_video_bitrate = max(48_000, int(video_bitrate * (0.78 ** (attempt - 1))))
            current_audio_bitrate = 48_000 if attempt < 3 else 32_000
            subprocess.run([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
                "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0", "-vf", scale,
                "-c:v", "libx264", "-preset", "medium", "-b:v", str(current_video_bitrate),
                "-maxrate", str(current_video_bitrate), "-bufsize", str(current_video_bitrate * 2),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", str(current_audio_bitrate),
                "-movflags", "+faststart", str(temp)
            ], check=True)
            if temp.stat().st_size <= cap_bytes:
                return temp, attempt, current_video_bitrate, current_audio_bitrate
        raise RuntimeError(f"could not reach {cap_bytes / 1048576:.1f} MB after 5 attempts")
    except Exception:
        if temp.exists():
            temp.unlink()
        raise


def main():
    parser = argparse.ArgumentParser(
        description="Recompress oversized or oversized-dimension videos in 4.compressed."
    )
    parser.add_argument("--base", default="/mnt/backups-4TB/Photos")
    parser.add_argument("--short-seconds", type=float, default=60)
    parser.add_argument("--short-max-mb", type=float, default=5)
    parser.add_argument("--long-max-mb", type=float, default=10)
    parser.add_argument("--max-long-edge", type=int, default=640)
    parser.add_argument("--apply", action="store_true", help="Replace videos; otherwise preview only.")
    args = parser.parse_args()

    base = Path(args.base).expanduser().resolve()
    compressed = base / "4.compressed"
    report = base / "reports" / "video-recompression-12.csv"
    videos = sorted(path for path in compressed.rglob("*")
                    if path.is_file() and path.suffix.lower() in VIDEO_EXTS)
    rows = []
    counts = {}

    for source in videos:
        try:
            width, height, duration = probe(source)
            cap_mb = args.short_max_mb if duration <= args.short_seconds else args.long_max_mb
            cap_bytes = int(cap_mb * 1024 * 1024)
            needs = source.stat().st_size > cap_bytes or max(width, height) > args.max_long_edge
            target_width, target_height = target_dimensions(width, height, args.max_long_edge)
            folder = source.relative_to(compressed).parent.as_posix() or "."
            print(
                f"[{folder}] {source.name} | {width}x{height} -> {target_width}x{target_height} | "
                f"{source.stat().st_size / 1048576:.2f} MB -> <={cap_mb:.0f} MB | "
                f"{'recompress' if needs else 'keep'}",
                flush=True,
            )
            if not needs:
                action = "keep"
                counts[action] = counts.get(action, 0) + 1
                rows.append({"action": action, "status": "ok", "source": str(source),
                    "output": str(source), "duration_seconds": f"{duration:.2f}",
                    "width": width, "height": height, "cap_mb": cap_mb,
                    "original_bytes": source.stat().st_size, "output_bytes": source.stat().st_size,
                    "attempts": "", "video_bitrate": "", "audio_bitrate": ""})
                continue

            destination = unique_mp4_destination(source)
            if not args.apply:
                action = "would-recompress"
                counts[action] = counts.get(action, 0) + 1
                rows.append({"action": action, "status": "preview", "source": str(source),
                    "output": str(destination), "duration_seconds": f"{duration:.2f}",
                    "width": width, "height": height, "cap_mb": cap_mb,
                    "original_bytes": source.stat().st_size, "output_bytes": "",
                    "attempts": "", "video_bitrate": "", "audio_bitrate": ""})
                continue

            temp, attempts, video_bitrate, audio_bitrate = compress(
                source, destination, duration, cap_bytes, args.max_long_edge)
            output_bytes = temp.stat().st_size
            if destination != source and destination.exists():
                destination.unlink()
            os.replace(temp, destination)
            if destination != source:
                source.unlink()
            action = "recompressed"
            counts[action] = counts.get(action, 0) + 1
            rows.append({"action": action, "status": "ok", "source": str(source),
                "output": str(destination), "duration_seconds": f"{duration:.2f}",
                "width": width, "height": height, "cap_mb": cap_mb,
                "original_bytes": "", "output_bytes": output_bytes, "attempts": attempts,
                "video_bitrate": video_bitrate, "audio_bitrate": audio_bitrate})
        except Exception as error:
            folder = source.relative_to(compressed).parent.as_posix() or "."
            print(f"[{folder}] {source.name} | ERROR: {error}", flush=True)
            counts["failed"] = counts.get("failed", 0) + 1
            rows.append({"action": "failed", "status": str(error), "source": str(source),
                "output": "", "duration_seconds": "", "width": "", "height": "",
                "cap_mb": "", "original_bytes": source.stat().st_size, "output_bytes": "",
                "attempts": "", "video_bitrate": "", "audio_bitrate": ""})

    report.parent.mkdir(parents=True, exist_ok=True)
    fields = ["action", "status", "source", "output", "duration_seconds", "width", "height",
              "cap_mb", "original_bytes", "output_bytes", "attempts", "video_bitrate", "audio_bitrate"]
    with report.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Mode: {'APPLY' if args.apply else 'PREVIEW'}")
    print(f"Videos scanned: {len(videos)}")
    for action, count in sorted(counts.items()):
        print(f"{action}: {count}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
