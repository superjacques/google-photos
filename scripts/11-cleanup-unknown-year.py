#!/usr/bin/env python3
import argparse
import csv
import hashlib
import re
import shutil
from pathlib import Path


IMG_PREFIX = re.compile(r"^IMG[-_]", re.IGNORECASE)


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
    parser.add_argument("--start-year", type=int, default=2010)
    parser.add_argument("--end-year", type=int, default=2026)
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
        normalized_name = IMG_PREFIX.sub("", source.name)
        year_text = normalized_name[:4]
        try:
            year = int(year_text)
        except ValueError:
            year = None

        if year is None or not args.start_year <= year <= args.end_year:
            rows.append({
                "action": "skip",
                "reason": "first four characters are not a target year",
                "year": "",
                "source": str(source),
                "target": "",
                "bytes": source.stat().st_size,
            })
            counts["skip"] = counts.get("skip", 0) + 1
            continue

        destination = unique_destination(
            base / "4.compressed" / str(year) / normalized_name,
            source,
        )
        action = "move" if args.apply else "would-move"
        destination.parent.mkdir(parents=True, exist_ok=True) if args.apply else None
        if args.apply:
            shutil.move(str(source), str(destination))

        rows.append({
            "action": action,
            "reason": "target year recognized",
            "year": str(year),
            "source": str(source),
            "target": str(destination),
            "bytes": destination.stat().st_size if args.apply else source.stat().st_size,
        })
        counts[action] = counts.get(action, 0) + 1

    reports.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=["action", "reason", "year", "source", "target", "bytes"],
        )
        writer.writeheader()
        writer.writerows(rows)

    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN'}")
    for action, count in sorted(counts.items()):
        print(f"{action}: {count}")
    print(f"Report: {report}")


if __name__ == "__main__":
    main()
