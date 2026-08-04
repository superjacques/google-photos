#!/usr/bin/env python3
import argparse
import csv
import hashlib
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


IMG_PREFIX = re.compile(r"^IMG[-_]", re.IGNORECASE)
DATE_PREFIX = re.compile(r"^\d{8}-")


def parse_date(value):
    if not value:
        return None
    text = str(value).strip()
    for candidate in (text, text.replace("Z", "+00:00")):
        for fmt in (
            "%Y:%m:%d %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S",
        ):
            try:
                return datetime.strptime(candidate, fmt)
            except ValueError:
                pass
    return None


def date_taken(path):
    if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".heic", ".heif"}:
        try:
            from PIL import Image

            with Image.open(path) as image:
                exif = image.getexif()
                for tag in (36867, 306, 36868):
                    parsed = parse_date(exif.get(tag))
                    if parsed:
                        return parsed
        except Exception:
            pass

    if path.suffix.lower() in {".mp4", ".mov", ".3gp", ".m4v"}:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format_tags=creation_time:stream_tags=creation_time",
                "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in result.stdout.splitlines():
            parsed = parse_date(line)
            if parsed:
                return parsed

    return None


def unique_destination(destination, source):
    if not destination.exists():
        return destination

    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:10]
    candidate = destination.with_name(
        f"{destination.stem}-{digest}{destination.suffix}"
    )
    number = 2
    while candidate.exists():
        candidate = destination.with_name(
            f"{destination.stem}-{digest}-{number}{destination.suffix}"
        )
        number += 1
    return candidate


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Move date-named files from 4.compressed/unknown-year into "
            "their year folders after stripping IMG- or IMG_ prefixes."
        )
    )
    parser.add_argument("--base", default="/mnt/backups-4TB/Photos")
    parser.add_argument("--start-year", type=int, default=2000)
    parser.add_argument("--end-year", type=int, default=datetime.now().year)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually move files; without this flag, only create a dry-run report.",
    )
    args = parser.parse_args()

    base = Path(args.base).expanduser().resolve()
    unknown_year = base / "4.compressed" / "unknown-year"
    reports = base / "reports"
    report = reports / "unknown-year-cleanup.csv"

    if not unknown_year.is_dir():
        raise SystemExit(f"Folder not found: {unknown_year}")
    if args.start_year > args.end_year:
        raise SystemExit("--start-year must be less than or equal to --end-year")

    rows = []
    counts = {}
    for source in sorted(path for path in unknown_year.iterdir() if path.is_file()):
        taken = date_taken(source)
        cleaned_name = IMG_PREFIX.sub("", source.name)
        if taken and not DATE_PREFIX.match(cleaned_name):
            cleaned_name = f"{taken:%Y%m%d}-{cleaned_name}"
        normalized_name = cleaned_name
        year_text = normalized_name[:4]
        try:
            year = int(year_text)
        except ValueError:
            year = None

        if year is not None and args.start_year <= year <= args.end_year:
            destination = unique_destination(
                base / "4.compressed" / str(year) / normalized_name,
                source,
            )
            action = "move" if args.apply else "would-move"
            reason = "target year recognized"
        elif normalized_name != source.name:
            destination = unique_destination(unknown_year / normalized_name, source)
            action = "normalize" if args.apply else "would-normalize"
            reason = "date/prefix normalized; no target year recognized"
        else:
            rows.append({
                "action": "skip",
                "reason": "no IMG prefix and no target year recognized",
                "year": "",
                "source": str(source),
                "target": "",
                "bytes": source.stat().st_size,
            })
            counts["skip"] = counts.get("skip", 0) + 1
            continue

        destination.parent.mkdir(parents=True, exist_ok=True) if args.apply else None
        if args.apply:
            shutil.move(str(source), str(destination))

        rows.append({
            "action": action,
            "reason": reason,
            "year": str(year) if year is not None and args.start_year <= year <= args.end_year else "",
            "date_taken": taken.strftime("%Y-%m-%d") if taken else "",
            "source": str(source),
            "target": str(destination),
            "bytes": destination.stat().st_size if args.apply else source.stat().st_size,
        })
        counts[action] = counts.get(action, 0) + 1

    reports.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=["action", "reason", "year", "date_taken", "source", "target", "bytes"],
        )
        writer.writeheader()
        writer.writerows(rows)

    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN'}")
    for action, count in sorted(counts.items()):
        print(f"{action}: {count}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
