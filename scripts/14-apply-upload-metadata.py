#!/usr/bin/env python3
import argparse
import csv
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def load_rows(path):
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def source_lookup(base):
    lookup = {}
    master_rows = load_rows(base / "reports" / "master-build-manifest.csv")
    master_sources = {row["master_path"]: row["source_path"] for row in master_rows}

    for manifest_name in ("compressed-build-manifest.csv", "final-upload-manifest.csv"):
        for row in load_rows(base / "reports" / manifest_name):
            output = row.get("output") or row.get("relative_output")
            source = row.get("source")
            if not output or not source:
                continue
            output_path = Path(output)
            if not output_path.is_absolute():
                output_path = base / output
            source_path = Path(source).expanduser()
            try:
                source_key = str(source_path.resolve().relative_to(base))
            except ValueError:
                source_key = source_path.as_posix()
            if source_key in master_sources:
                source = master_sources[source_key]
            lookup[output_path.resolve()] = (base / source).resolve()
    return lookup


def sidecar_for(media):
    candidates = [
        media.with_name(media.name + ".supplemental-metadata.json"),
        media.with_name(media.stem + ".supplemental-metadata.json"),
    ]
    return next((path for path in candidates if path.exists()), None)


def read_metadata(media, source_lookup_map):
    original = source_lookup_map.get(media.resolve())
    sidecar = sidecar_for(original) if original else None
    if not sidecar and original:
        sidecar = sidecar_for(original)
    if not sidecar:
        return {}, "unmatched"
    try:
        return json.loads(sidecar.read_text(encoding="utf-8")), "sidecar"
    except Exception:
        return {}, "sidecar-error"


def taken_datetime(metadata):
    for section, key in (("photoTakenTime", "timestamp"), ("creationTime", "timestamp")):
        value = metadata.get(section, {}).get(key)
        if value:
            try:
                return datetime.fromtimestamp(int(value), tz=timezone.utc).replace(tzinfo=None)
            except (TypeError, ValueError, OSError):
                pass
    return None


def rational(value, denominator=10000):
    from PIL.TiffImagePlugin import IFDRational
    return IFDRational(round(float(value) * denominator), denominator)


def dms(value):
    absolute = abs(float(value))
    degrees = int(absolute)
    minutes_float = (absolute - degrees) * 60
    minutes = int(minutes_float)
    seconds = (minutes_float - minutes) * 60
    return (rational(degrees, 1), rational(minutes, 1), rational(seconds))


def apply_exif(path, year, metadata):
    from PIL import Image

    taken = taken_datetime(metadata)
    if taken:
        taken = taken.replace(year=year)
    else:
        taken = datetime(year, 1, 1)
    stamp = taken.strftime("%Y:%m:%d %H:%M:%S")

    with Image.open(path) as image:
        exif = image.getexif()
        exif[306] = stamp
        exif[36867] = stamp
        exif[36868] = stamp

        geo = metadata.get("geoData", {})
        latitude = geo.get("latitude")
        longitude = geo.get("longitude")
        altitude = geo.get("altitude")
        gps_written = False
        if latitude not in (None, 0, 0.0) and longitude not in (None, 0, 0.0):
            gps = dict(exif.get_ifd(34853))
            gps[1] = "N" if float(latitude) >= 0 else "S"
            gps[2] = dms(latitude)
            gps[3] = "E" if float(longitude) >= 0 else "W"
            gps[4] = dms(longitude)
            if altitude not in (None, 0, 0.0):
                gps[5] = 0 if float(altitude) >= 0 else 1
                gps[6] = rational(abs(float(altitude)))
            exif[34853] = gps
            gps_written = True

        temp = path.with_name(f".{path.name}.metadata.tmp{path.suffix}")
        save_kwargs = {"exif": exif.tobytes()}
        if image.info.get("icc_profile"):
            save_kwargs["icc_profile"] = image.info["icc_profile"]
        image.save(temp, **save_kwargs)
    os.replace(temp, path)
    return taken, gps_written


def main():
    parser = argparse.ArgumentParser(
        description="Apply folder-year and Takeout metadata to compressed photos."
    )
    parser.add_argument("--base", default="/mnt/backups-4TB/Photos")
    parser.add_argument("--apply", action="store_true", help="Write metadata; otherwise preview only.")
    args = parser.parse_args()

    base = Path(args.base).expanduser().resolve()
    compressed = base / "4.compressed"
    report = base / "reports" / "upload-metadata-14.csv"
    source_map = source_lookup(base)
    photos = sorted(
        path for path in compressed.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
        and path.parent.name.isdigit() and len(path.parent.name) == 4
    )

    rows = []
    counts = {}
    for photo in photos:
        folder_year = int(photo.parent.name)
        metadata, metadata_status = read_metadata(photo, source_map)
        taken = taken_datetime(metadata)
        if taken:
            taken = taken.replace(year=folder_year)
        else:
            taken = datetime(folder_year, 1, 1)
        gps_available = bool(metadata.get("geoData", {}).get("latitude") and metadata.get("geoData", {}).get("longitude"))
        action = "apply" if args.apply else "would-apply"
        status = "ok"
        try:
            if args.apply:
                applied_date, gps_written = apply_exif(photo, folder_year, metadata)
            else:
                applied_date, gps_written = taken, gps_available
        except Exception as error:
            status = f"failed: {error}"
            counts["failed"] = counts.get("failed", 0) + 1
            applied_date, gps_written = taken, False
        else:
            counts[action] = counts.get(action, 0) + 1

        print(
            f"[{photo.parent.name}] {photo.name} | Date Taken -> {applied_date:%Y-%m-%d} | "
            f"GPS={'yes' if gps_written else 'no'} | {action}",
            flush=True,
        )
        rows.append({
            "action": action, "status": status, "photo": str(photo),
            "folder_year": folder_year, "date_taken_applied": applied_date.strftime("%Y-%m-%d"),
            "metadata_source": metadata_status, "gps_applied": "yes" if gps_written else "no",
            "source": str(source_map.get(photo.resolve(), "")),
        })

    report.parent.mkdir(parents=True, exist_ok=True)
    fields = ["action", "status", "photo", "folder_year", "date_taken_applied",
              "metadata_source", "gps_applied", "source"]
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
