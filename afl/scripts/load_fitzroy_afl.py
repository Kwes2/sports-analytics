from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd

# AFL official API (fitzRoy source="AFL") provides match player stats from 2012 onward.
FIRST_LIVE_AFL_SEASON = 2012
MAX_RETRIES_PER_SEASON = 4
RETRY_DELAYS_SECONDS = (5, 15, 30)
POLITE_PAUSE_BETWEEN_SEASONS_SECONDS = 2


def get_project_root() -> Path:
    """Resolve StatsWebsite project root whether run from root or afl/scripts/."""
    script_path = Path(__file__).resolve()
    if script_path.parent.name == "scripts" and script_path.parent.parent.name == "afl":
        return script_path.parent.parent.parent
    return Path.cwd()


def find_rscript_exe() -> str:
    """Locate Rscript.exe on Windows or PATH."""
    preferred = Path(r"C:\Program Files\R\R-4.5.3\bin\x64\Rscript.exe")
    if preferred.exists():
        return str(preferred)

    r_base = Path(r"C:\Program Files\R")
    if r_base.exists():
        candidates = sorted(r_base.glob("R-*/bin/x64/Rscript.exe"), reverse=True)
        if candidates:
            return str(candidates[0])

    which_r = shutil.which("Rscript")
    if which_r:
        return which_r

    raise FileNotFoundError("Could not find Rscript.exe. Please verify R is installed.")


def check_date_and_season_status() -> tuple[date, int, bool]:
    """
    Confirm the current system date and determine the latest AFL season status.
    AFL Grand Final finishes in late September, so by Oct 15 a season is complete.
    """
    today = date.today()
    print(f"[Date Check] Current system date: {today.isoformat()} ({today.strftime('%B %d, %Y')})")

    if today.month < 3:
        latest_season = today.year - 1
        current_season_complete = True
    else:
        latest_season = today.year
        current_season_complete = today >= date(today.year, 10, 15)

    status_label = "COMPLETE" if current_season_complete else "IN PROGRESS"
    print(f"[Season Check] Latest AFL season ({latest_season}) status: {status_label}")
    return today, latest_season, current_season_complete


def load_manifest(manifest_path: Path) -> dict:
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "source": "live_afl_api_via_fitzRoy (no GitHub)",
        "last_run_date": None,
        "completed_seasons": [],
        "in_progress_seasons": {},
        "player_details_last_season": None,
        "player_details_last_fetched": None,
    }


def save_manifest(manifest_path: Path, manifest: dict) -> None:
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def inspect_existing_dataset(
    stats_dir: Path, manifest: dict
) -> tuple[set[int], dict[int, Path]]:
    """Inspect existing local dataset in afl/data/raw/."""
    existing_files: dict[int, Path] = {}
    for p in sorted(stats_dir.glob("season_*.parquet")):
        try:
            yr = int(p.stem.replace("season_", ""))
            existing_files[yr] = p
        except ValueError:
            continue

    completed_in_manifest = set(manifest.get("completed_seasons", []))
    verified_completed = {yr for yr in completed_in_manifest if yr in existing_files}

    print(
        f"[Existing Data] Found {len(existing_files)} season file(s) in {stats_dir} "
        f"({len(verified_completed)} marked complete)."
    )
    return verified_completed, existing_files


def run_r_live_fetch(rscript_exe: str, r_script_body: str) -> None:
    """Execute a temporary R script via Rscript.exe."""
    with tempfile.NamedTemporaryFile("w", suffix=".R", delete=False, encoding="utf-8") as tmp:
        tmp.write(r_script_body)
        tmp_path = Path(tmp.name)

    try:
        subprocess.run([rscript_exe, str(tmp_path)], check=True)
    finally:
        tmp_path.unlink(missing_ok=True)


def fetch_season_stats_live(rscript_exe: str, season: int, out_csv: Path) -> pd.DataFrame:
    """Fetch a single season's player stats live from AFL.com.au via fitzRoy with retries."""
    r_code = f"""
if (!requireNamespace("fitzRoy", quietly = TRUE)) {{
  install.packages("fitzRoy", repos = "https://cloud.r-project.org")
}}
suppressPackageStartupMessages(library(fitzRoy))

# Increase curl/httr timeout for busy endpoints
options(timeout = 60)

df <- fetch_player_stats_afl(season = {season}, comp = "AFLM")
df <- as.data.frame(df)

if (nrow(df) > 0) {{
  list_cols <- vapply(df, is.list, logical(1))
  if (any(list_cols)) {{
    df[list_cols] <- lapply(df[list_cols], function(col) {{
      vapply(col, function(x) paste(unlist(x), collapse = "; "), character(1))
    }})
  }}
}}

write.csv(df, "{out_csv.as_posix()}", row.names = FALSE, fileEncoding = "UTF-8")
"""
    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRIES_PER_SEASON + 1):
        try:
            if out_csv.exists():
                out_csv.unlink()
            run_r_live_fetch(rscript_exe, r_code)
            if not out_csv.exists() or out_csv.stat().st_size == 0:
                return pd.DataFrame()

            df = pd.read_csv(out_csv, encoding="utf-8", low_memory=False)
            if not df.empty and "season" not in df.columns:
                df["season"] = season
            return df
        except Exception as exc:
            last_exc = exc
            if attempt < MAX_RETRIES_PER_SEASON:
                wait_s = RETRY_DELAYS_SECONDS[min(attempt - 1, len(RETRY_DELAYS_SECONDS) - 1)]
                print(f"     Attempt {attempt}/{MAX_RETRIES_PER_SEASON} failed for {season}. Retrying in {wait_s}s...")
                time.sleep(wait_s)

    raise RuntimeError(f"Failed after {MAX_RETRIES_PER_SEASON} attempts: {last_exc}")


def fetch_player_details_live(rscript_exe: str, out_csv: Path) -> pd.DataFrame:
    """Fetch current AFL player biographical/roster details live from AFL.com.au."""
    r_code = f"""
if (!requireNamespace("fitzRoy", quietly = TRUE)) {{
  install.packages("fitzRoy", repos = "https://cloud.r-project.org")
}}
suppressPackageStartupMessages(library(fitzRoy))

options(timeout = 60)
df <- fetch_player_details_afl(comp = "AFLM")
df <- as.data.frame(df)

if (nrow(df) > 0) {{
  list_cols <- vapply(df, is.list, logical(1))
  if (any(list_cols)) {{
    df[list_cols] <- lapply(df[list_cols], function(col) {{
      vapply(col, function(x) paste(unlist(x), collapse = "; "), character(1))
    }})
  }}
}}

write.csv(df, "{out_csv.as_posix()}", row.names = FALSE, fileEncoding = "UTF-8")
"""
    for attempt in range(1, MAX_RETRIES_PER_SEASON + 1):
        try:
            run_r_live_fetch(rscript_exe, r_code)
            if not out_csv.exists() or out_csv.stat().st_size == 0:
                return pd.DataFrame()
            return pd.read_csv(out_csv, encoding="utf-8", low_memory=False)
        except Exception as exc:
            if attempt < MAX_RETRIES_PER_SEASON:
                wait_s = RETRY_DELAYS_SECONDS[min(attempt - 1, len(RETRY_DELAYS_SECONDS) - 1)]
                print(f"     Player details attempt {attempt} failed ({exc}). Retrying in {wait_s}s...")
                time.sleep(wait_s)
            else:
                raise
    return pd.DataFrame()


def rebuild_combined_stats(stats_dir: Path, raw_dir: Path) -> pd.DataFrame:
    """Combine all per-season Parquet files into player_stats_all.parquet and .csv."""
    season_files = sorted(stats_dir.glob("season_*.parquet"))
    if not season_files:
        return pd.DataFrame()

    frames = [pd.read_parquet(p) for p in season_files]
    combined = pd.concat(frames, ignore_index=True)

    # Normalize object columns to nullable pandas string so mixed-type columns write cleanly to Parquet
    for col in combined.select_dtypes(include=["object"]).columns:
        combined[col] = combined[col].astype("string")

    combined.to_parquet(raw_dir / "player_stats_all.parquet", index=False)
    combined.to_csv(raw_dir / "player_stats_all.csv", index=False)
    return combined


def main() -> None:
    today, latest_season, current_season_complete = check_date_and_season_status()

    project_root = get_project_root()
    raw_dir = project_root / "afl" / "data" / "raw"
    stats_dir = raw_dir / "player_stats"
    raw_dir.mkdir(parents=True, exist_ok=True)
    stats_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = raw_dir / "manifest.json"
    manifest = load_manifest(manifest_path)

    verified_completed, _ = inspect_existing_dataset(stats_dir, manifest)

    target_seasons = list(range(FIRST_LIVE_AFL_SEASON, latest_season + 1))
    seasons_to_download = [yr for yr in target_seasons if yr not in verified_completed]

    details_parquet = raw_dir / "player_details.parquet"
    need_details = (
        not details_parquet.exists()
        or manifest.get("player_details_last_season") != latest_season
        or (not current_season_complete and manifest.get("player_details_last_fetched") != today.isoformat())
    )

    if not seasons_to_download and not need_details:
        print(
            f"[Up To Date] All live seasons ({FIRST_LIVE_AFL_SEASON}–{latest_season}) "
            f"and player details are already saved in {raw_dir}. Nothing new to download."
        )
        return

    rscript_exe = find_rscript_exe()
    print(f"[Runtime] Using Rscript: {rscript_exe}")

    if seasons_to_download:
        print(f"[Download Plan] Live fetching missing/incomplete seasons: {seasons_to_download}")
        any_downloaded = False
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_dir_path = Path(tmpdir)
            for idx, yr in enumerate(seasons_to_download):
                if idx > 0:
                    time.sleep(POLITE_PAUSE_BETWEEN_SEASONS_SECONDS)

                print(f"  -> Fetching {yr} player stats live from AFL.com.au...")
                tmp_csv = tmp_dir_path / f"stats_{yr}.csv"
                try:
                    df_season = fetch_season_stats_live(rscript_exe, yr, tmp_csv)
                    if df_season.empty:
                        print(f"     No rows returned for {yr}.")
                        continue

                    season_parquet = stats_dir / f"season_{yr}.parquet"
                    season_csv = stats_dir / f"season_{yr}.csv"
                    df_season.to_parquet(season_parquet, index=False)
                    df_season.to_csv(season_csv, index=False)
                    any_downloaded = True

                    is_yr_complete = (yr < latest_season) or current_season_complete
                    if is_yr_complete:
                        verified_completed.add(yr)
                        manifest.get("in_progress_seasons", {}).pop(str(yr), None)
                    else:
                        manifest.setdefault("in_progress_seasons", {})[str(yr)] = {
                            "rows": len(df_season),
                            "updated_at": datetime.now().isoformat(),
                        }

                    # Checkpoint manifest after each completed season
                    manifest["completed_seasons"] = sorted(verified_completed)
                    manifest["last_run_date"] = today.isoformat()
                    save_manifest(manifest_path, manifest)

                    print(f"     Saved {len(df_season):,} rows -> {season_parquet}")
                except Exception as exc:
                    print(f"     Failed to fetch {yr}: {exc}")

        if any_downloaded:
            print("[Consolidating] Rebuilding player_stats_all.parquet / .csv...")
            combined = rebuild_combined_stats(stats_dir, raw_dir)
            print(f"[Consolidating] Total combined rows: {len(combined):,}")
    else:
        print("[Stats] All target seasons already downloaded.")

    if need_details:
        print("[Download] Fetching live player details from AFL.com.au...")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_details_csv = Path(tmpdir) / "player_details.csv"
            df_details = fetch_player_details_live(rscript_exe, tmp_details_csv)
            if not df_details.empty:
                df_details.to_parquet(details_parquet, index=False)
                df_details.to_csv(raw_dir / "player_details.csv", index=False)
                manifest["player_details_last_season"] = latest_season
                manifest["player_details_last_fetched"] = today.isoformat()
                save_manifest(manifest_path, manifest)
                print(f"  Saved {len(df_details):,} player records -> {details_parquet}")

    manifest["completed_seasons"] = sorted(verified_completed)
    manifest["last_run_date"] = today.isoformat()
    save_manifest(manifest_path, manifest)
    print(f"[Done] Manifest updated -> {manifest_path}")


if __name__ == "__main__":
    main()