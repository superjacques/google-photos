#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif"}


def target_dimensions(width, height, max_edge):
    scale = min(1.0, max_edge / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def dimensions(path):
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", str(path)
    ], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffprobe failed")
    stream = json.loads(result.stdout).get("streams", [{}])[0]
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if not width or not height:
        raise RuntimeError("missing image dimensions")
    return width, height


def destination_for(source):
    if source.suffix.lower() in {".jpg", ".jpeg", ".png"}:
        return source
    destination = source.with_suffix(".jpg")
    if not destination.exists():
        return destination
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:10]
    return destination.with_name(f"{destination.stem}-{digest}.jpg")


def recompress(source, destination, max_edge, quality):
    temp = destination.with_name(f".{destination.name}.recompress.tmp{destination.suffix}")
    try:
        command = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
            "-map_metadata", "0", "-vf",
            f"scale={max_edge}:{max_edge}:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        ]
        if destination.suffix.lower() == ".png":
            command += ["-c:v", "png", "-compression_level", "9"]
        else:
            command += ["-q:v", str(quality), "-pix_fmt", "yuvj420p"]
        command.append(str(temp))
        subprocess.run(command, check=True)
        return temp
    except Exception:
        if temp.exists():
            temp.unlink()
        raise


def main():
    parser = argparse.ArgumentParser(description="Recompress oversized photos in 4.compressed.")
    parser.add_argument("--base", default="/mnt/backups-4TB/Photos")
    parser.add_argument("--max-long-edge", type=int, default=1200)
    parser.add_argument("--quality", type=int, default=23)
    parser.add_argument("--reencode-all", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Replace photos; otherwise preview only.")
    args = parser.parse_args()

    base = Path(args.base).expanduser().resolve()
    compressed = base / "4.compressed"
    report = base / "reports" / "photo-recompression-13.csv"
    photos = sorted(path for path in compressed.rglob("*")
                    if path.is_file() and path.suffix.lower() in IMAGE_EXTS)
    rows = []
    counts = {}

    for source in photos:
        try:
            width, height = dimensions(source)
            needs = args.reencode_all or max(width, height) > args.max_long_edge
            target_width, target_height = target_dimensions(width, height, args.max_long_edge)
            folder = source.relative_to(compressed).parent.as_posix() or "."
            print(
                f"[{folder}] {source.name} | {width}x{height} -> {target_width}x{target_height} | "
                f"{source.stat().st_size / 1048576:.2f} MB | {'recompress' if needs else 'keep'}",
                flush=True,
            )
            if not needs:
                counts["keep"] = counts.get("keep", 0) + 1
                rows.append({"action": "keep", "status": "ok", "source": str(source),
                    "output": str(source), "width": width, "height": height,
                    "max_long_edge": args.max_long_edge, "original_bytes": source.stat().st_size,
                    "output_bytes": source.stat().st_size})
                continue

            destination = destination_for(source)
            if not args.apply:
                counts["would-recompress"] = counts.get("would-recompress", 0) + 1
                rows.append({"action": "would-recompress", "status": "preview", "source": str(source),
                    "output": str(destination), "width": width, "height": height,
                    "max_long_edge": args.max_long_edge, "original_bytes": source.stat().st_size,
                    "output_bytes": ""})
                continue

            temp = recompress(source, destination, args.max_long_edge, args.quality)
            output_bytes = temp.stat().st_size
            if destination != source and destination.exists():
                destination.unlink()
            os.replace(temp, destination)
            if destination != source:
                source.unlink()
            counts["recompressed"] = counts.get("recompressed", 0) + 1
            rows.append({"action": "recompressed", "status": "ok", "source": str(source),
                "output": str(destination), "width": width, "height": height,
                "max_long_edge": args.max_long_edge, "original_bytes": "",
                "output_bytes": output_bytes})
        except Exception as error:
            folder = source.relative_to(compressed).parent.as_posix() or "."
            print(f"[{folder}] {source.name} | ERROR: {error}", flush=True)
            counts["failed"] = counts.get("failed", 0) + 1
            rows.append({"action": "failed", "status": str(error), "source": str(source),
                "output": "", "width": "", "height": "", "max_long_edge": args.max_long_edge,
                "original_bytes": source.stat().st_size, "output_bytes": ""})

    report.parent.mkdir(parents=True, exist_ok=True)
    fields = ["action", "status", "source", "output", "width", "height",
              "max_long_edge", "original_bytes", "output_bytes"]
    with report.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Mode: {'APPLY' if args.apply else 'PREVIEW'}")
    print(f"Photos scanned: {len(photos)}")
    for action, count in sorted(counts.items()):
        print(f"{action}: {count}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
