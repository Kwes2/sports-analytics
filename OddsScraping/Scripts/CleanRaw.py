
#!/usr/bin/env python3
"""
Organise raw Odds API JSON responses into:

Odds/
├── Raw/json_raw_api_responses/<event_id>/*.json
└── Cleaned/<sport_key>/<event_date>/<event_id>/*.json

Raw files are copied, never moved or deleted.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent

RAW_DIR = PROJECT_DIR / "Odds" / "Raw" / "json_raw_api_responses"
CLEANED_DIR = PROJECT_DIR / "Odds" / "Cleaned"


def safe_folder_name(value: object) -> str | None:
    if value is None:
        return None

    name = str(value).strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(" .")

    if not name or name in {".", ".."}:
        return None

    return name


def get_event_date(data: dict) -> str | None:
    commence_time = data.get("commence_time")

    if not commence_time:
        return None

    try:
        parsed = datetime.fromisoformat(
            str(commence_time).replace("Z", "+00:00")
        )
        return parsed.date().isoformat()
    except (ValueError, TypeError):
        return None


def process_file(source: Path, dry_run: bool) -> str:
    try:
        with source.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            return "invalid"

        sport_key = safe_folder_name(data.get("sport_key"))
        event_date = get_event_date(data)
        event_id = safe_folder_name(
            data.get("id") or source.parent.name
        )

        if not sport_key or not event_date or not event_id:
            return "missing_fields"

        destination_dir = (
            CLEANED_DIR / sport_key / event_date / event_id
        )
        destination = destination_dir / source.name

        if destination.exists():
            return "skipped"

        if not dry_run:
            destination_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

        return "copied"

    except json.JSONDecodeError:
        return "invalid"
    except OSError as error:
        print(f"\nERROR: {source}: {error}")
        return "error"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Organise raw Odds API JSON responses."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without copying files."
    )
    args = parser.parse_args()

    print("=" * 60)
    print("Odds API Raw JSON Organiser")
    print("=" * 60)
    print(f"Raw directory:     {RAW_DIR}")
    print(f"Cleaned directory: {CLEANED_DIR}")
    print(f"Dry run:           {args.dry_run}")
    print()

    if not RAW_DIR.is_dir():
        print(f"ERROR: Raw directory not found: {RAW_DIR}")
        return 1

    files = list(RAW_DIR.rglob("*.json"))

    if not files:
        print("No JSON files found.")
        return 0

    print(f"Found {len(files):,} JSON files.")
    print("Processing...\n")

    results = Counter()

    for index, source in enumerate(files, start=1):
        result = process_file(source, args.dry_run)
        results[result] += 1

        if index % 250 == 0 or index == len(files):
            print(f"Processed {index:,}/{len(files):,}")

    print()
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Copied/ready:       {results['copied']:,}")
    print(f"Already existed:    {results['skipped']:,}")
    print(f"Invalid JSON:       {results['invalid']:,}")
    print(f"Missing fields:     {results['missing_fields']:,}")
    print(f"Errors:             {results['error']:,}")
    print("=" * 60)

    if args.dry_run:
        print("DRY RUN: No files were copied.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
