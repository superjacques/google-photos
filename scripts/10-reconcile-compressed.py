#!/usr/bin/env python3
import argparse
import csv
import hashlib
from pathlib import Path


def sha256_file(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(
        description="Reconcile the compressed output and create a final upload manifest."
    )
    parser.add_argument("--base", default="/mnt/backups-4TB/Photos")
    args = parser.parse_args()

    base = Path(args.base).expanduser().resolve()
    compressed = base / "4.compressed"
    reports = base / "reports"
    build_manifest = reports / "compressed-build-manifest.csv"
    cleanup_report = reports / "prefix-duplicate-prune.csv"
    reconciliation_report = reports / "compressed-reconciliation.csv"
    upload_manifest = reports / "final-upload-manifest.csv"

    with build_manifest.open("r", encoding="utf-8", newline="") as source:
        build_rows = list(csv.DictReader(source))

    cleanup_paths = set()
    if cleanup_report.exists():
        with cleanup_report.open("r", encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                cleanup_paths.add(Path(row["duplicate"]).expanduser().resolve())

    by_output = {}
    for row in build_rows:
        by_output[Path(row["output"]).expanduser().resolve()] = row

    current_files = sorted(path for path in compressed.rglob("*") if path.is_file())
    current_set = set(current_files)

    with reconciliation_report.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["status", "output", "action", "source", "output_bytes", "cleanup_reported"])

        for path, row in sorted(by_output.items()):
            if path in current_set:
                status = "present"
            elif path in cleanup_paths:
                status = "removed_by_cleanup"
            else:
                status = "missing_unexplained"
            writer.writerow([
                status,
                path,
                row.get("action", ""),
                row.get("source", ""),
                row.get("output_bytes", ""),
                "yes" if path in cleanup_paths else "no",
            ])

        for path in current_files:
            if path not in by_output:
                writer.writerow(["extra_not_in_build_manifest", path, "", "", path.stat().st_size, "no"])

    with upload_manifest.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow([
            "relative_output", "bytes", "sha256", "action", "source",
            "original_bytes", "saving_percent",
        ])
        for index, path in enumerate(current_files, 1):
            row = by_output.get(path, {})
            writer.writerow([
                str(path.relative_to(base)),
                path.stat().st_size,
                sha256_file(path),
                row.get("action", "extra"),
                row.get("source", ""),
                row.get("original_bytes", ""),
                row.get("saving_percent", ""),
            ])
            if index % 1000 == 0:
                print(f"Hashed {index}/{len(current_files)} compressed files")

    status_counts = {}
    with reconciliation_report.open("r", encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1

    print("Compressed reconciliation:")
    for status, count in sorted(status_counts.items()):
        print(f"  {status}: {count}")
    print(f"Reconciliation report: {reconciliation_report}")
    print(f"Final upload manifest: {upload_manifest}")


if __name__ == "__main__":
    main()
