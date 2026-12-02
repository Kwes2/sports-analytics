from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd

COMP_CONFIG = {
    "AFLM": {"first_season": 2012, "complete_month": 10, "complete_day": 15, "subdir": ""},
    "AFLW": {"first_season": 2017, "complete_month": 12, "complete_day": 1, "subdir": "aflw"},
}
MAX_RETRIES_PER_SEASON = 4
RETRY_DELAYS_SECONDS = (5, 15, 30)
POLITE_PAUSE_SECONDS = 2


def get_project_root() -> Path:
    script_path = Path(__file__).resolve()
    if script_path.parent.name == "scripts" and script_path.parent.parent.name == "afl":
        return script_path.parent.parent.parent
    return Path.cwd()


def find_rscript_exe() -> str:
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
    raise FileNotFoundError("Could not find Rscript.exe.")


def check_date_and_season_status(comp: str) -> tuple[date, int, bool]:
    today = date.today()
    cfg = COMP_CONFIG[comp]
    if comp == "AFLM":
        if today.month < 3:
            latest = today.year - 1
            complete = True
        else:
            latest = today.year
            complete = today >= date(today.year, cfg["complete_month"], cfg["complete_day"])
    else:
        if today.month < 8:
            latest = today.year - 1
            complete = True
        else:
            latest = today.year
            complete = today >= date(today.year, cfg["complete_month"], cfg["complete_day"])

    if comp == "AFLM":
        print(f"[Date Check] Current system date: {today.isoformat()} ({today.strftime('%B %d, %Y')})")
    print(f"[Season Check] {comp} latest season ({latest}) status: {'COMPLETE' if complete else 'IN PROGRESS'}")
    return today, latest, complete


def load_manifest(manifest_path: Path) -> dict:
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "source": "live_afl_api_via_fitzRoy (no GitHub)",
        "last_run_date": None,
        "completed_seasons": [],
        "completed_results_seasons": [],
        "in_progress_seasons": {},
        "player_details_last_season": None,
        "player_details_last_fetched": None,
    }


def save_manifest(manifest_path: Path, manifest: dict) -> None:
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def run_r_live_fetch(rscript_exe: str, r_script_body: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".R", delete=False, encoding="utf-8") as tmp:
        tmp.write(r_script_body)
        tmp_path = Path(tmp.name)
    try:
        subprocess.run([rscript_exe, str(tmp_path)], check=True)
    finally:
        tmp_path.unlink(missing_ok=True)


def run_r_csv_with_retries(rscript_exe: str, r_expr: str, out_csv: Path, label: str) -> pd.DataFrame:
    r_code = f"""
if (!requireNamespace("fitzRoy", quietly = TRUE)) {{
  install.packages("fitzRoy", repos = "https://cloud.r-project.org")
}}
suppressPackageStartupMessages(library(fitzRoy))
options(timeout = 60)

df <- {r_expr}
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
            return pd.read_csv(out_csv, encoding="utf-8", low_memory=False)
        except Exception as exc:
            last_exc = exc
            if attempt < MAX_RETRIES_PER_SEASON:
                wait_s = RETRY_DELAYS_SECONDS[min(attempt - 1, len(RETRY_DELAYS_SECONDS) - 1)]
                print(f"     Attempt {attempt}/{MAX_RETRIES_PER_SEASON} failed for {label}. Retrying in {wait_s}s...")
                time.sleep(wait_s)
    raise RuntimeError(f"Failed {label} after {MAX_RETRIES_PER_SEASON} attempts: {last_exc}")


def rebuild_combined(folder: Path, out_base: Path) -> pd.DataFrame:
    files = sorted(folder.glob("season_*.parquet"))
    if not files:
        return pd.DataFrame()
    combined = pd.concat([pd.read_parquet(p) for p in files], ignore_index=True)
    for col in combined.select_dtypes(include=["object"]).columns:
        combined[col] = combined[col].astype("string")
    combined.to_parquet(out_base.with_suffix(".parquet"), index=False)
    combined.to_csv(out_base.with_suffix(".csv"), index=False)
    return combined


def sync_comp(rscript_exe: str, base_raw_dir: Path, comp: str) -> None:
    cfg = COMP_CONFIG[comp]
    today, latest_season, current_complete = check_date_and_season_status(comp)

    comp_dir = base_raw_dir / cfg["subdir"] if cfg["subdir"] else base_raw_dir
    stats_dir = comp_dir / "player_stats"
    results_dir = comp_dir / "results"
    comp_dir.mkdir(parents=True, exist_ok=True)
    stats_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = comp_dir / "manifest.json"
    manifest = load_manifest(manifest_path)

    existing_stats = {
        int(p.stem.replace("season_", ""))
        for p in stats_dir.glob("season_*.parquet")
        if p.stem.replace("season_", "").isdigit()
    }
    completed_stats = set(manifest.get("completed_seasons", [])) & existing_stats

    existing_results = {
        int(p.stem.replace("season_", ""))
        for p in results_dir.glob("season_*.parquet")
        if p.stem.replace("season_", "").isdigit()
    }
    completed_results = set(manifest.get("completed_results_seasons", [])) & existing_results

    target_seasons = list(range(cfg["first_season"], latest_season + 1))
    stats_needed = [y for y in target_seasons if y not in completed_stats]
    results_needed = [y for y in target_seasons if y not in completed_results]

    details_parquet = comp_dir / "player_details.parquet"
    need_details = (
        not details_parquet.exists()
        or manifest.get("player_details_last_season") != latest_season
        or (not current_complete and manifest.get("player_details_last_fetched") != today.isoformat())
    )

    print(
        f"[{comp} Existing] Stats seasons complete: {len(completed_stats)}/{len(target_seasons)} | "
        f"Results seasons complete: {len(completed_results)}/{len(target_seasons)}"
    )

    if not stats_needed and not results_needed and not need_details:
        print(f"[{comp} Up To Date] Everything saved in {comp_dir}.")
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        # 1. Player Stats
        if stats_needed:
            print(f"[{comp}] Fetching player stats for seasons: {stats_needed}")
            any_new = False
            for i, yr in enumerate(stats_needed):
                if i > 0:
                    time.sleep(POLITE_PAUSE_SECONDS)
                print(f"  -> [{comp}] {yr} player stats...")
                try:
                    df = run_r_csv_with_retries(
                        rscript_exe,
                        f'fetch_player_stats_afl(season = {yr}, comp = "{comp}")',
                        tmp / f"{comp}_stats_{yr}.csv",
                        f"{comp} stats {yr}",
                    )
                    if df.empty:
                        print(f"     No rows for {yr}.")
                        continue
                    if "season" not in df.columns:
                        df["season"] = yr
                    df.to_parquet(stats_dir / f"season_{yr}.parquet", index=False)
                    df.to_csv(stats_dir / f"season_{yr}.csv", index=False)
                    any_new = True
                    if (yr < latest_season) or current_complete:
                        completed_stats.add(yr)
                    manifest["completed_seasons"] = sorted(completed_stats)
                    manifest["last_run_date"] = today.isoformat()
                    save_manifest(manifest_path, manifest)
                    print(f"     Saved {len(df):,} rows.")
                except Exception as exc:
                    print(f"     Skipped {yr}: {exc}")
            if any_new:
                combined = rebuild_combined(stats_dir, comp_dir / "player_stats_all")
                print(f"[{comp}] Rebuilt player_stats_all: {len(combined):,} rows.")

        # 2. Match Results (Scores & Winners)
        if results_needed:
            print(f"[{comp}] Fetching match results for seasons: {results_needed}")
            any_res = False
            for i, yr in enumerate(results_needed):
                if i > 0:
                    time.sleep(1)
                print(f"  -> [{comp}] {yr} match results...")
                try:
                    df_res = run_r_csv_with_retries(
                        rscript_exe,
                        f'fetch_results_afl(season = {yr}, comp = "{comp}")',
                        tmp / f"{comp}_results_{yr}.csv",
                        f"{comp} results {yr}",
                    )
                    if df_res.empty:
                        print(f"     No result rows for {yr}.")
                        continue
                    if "season" not in df_res.columns:
                        df_res["season"] = yr
                    df_res.to_parquet(results_dir / f"season_{yr}.parquet", index=False)
                    df_res.to_csv(results_dir / f"season_{yr}.csv", index=False)
                    any_res = True
                    if (yr < latest_season) or current_complete:
                        completed_results.add(yr)
                    manifest["completed_results_seasons"] = sorted(completed_results)
                    manifest["last_run_date"] = today.isoformat()
                    save_manifest(manifest_path, manifest)
                    print(f"     Saved {len(df_res):,} matches.")
                except Exception as exc:
                    print(f"     Skipped results {yr}: {exc}")
            if any_res:
                combined_res = rebuild_combined(results_dir, comp_dir / "results_all")
                print(f"[{comp}] Rebuilt results_all: {len(combined_res):,} matches.")

        # 3. Player Bio / Squad Details
        if need_details:
            print(f"[{comp}] Fetching player details...")
            df_det = run_r_csv_with_retries(
                rscript_exe,
                f'fetch_player_details_afl(comp = "{comp}")',
                tmp / f"{comp}_details.csv",
                f"{comp} player details",
            )
            if not df_det.empty:
                df_det.to_parquet(details_parquet, index=False)
                df_det.to_csv(comp_dir / "player_details.csv", index=False)
                manifest["player_details_last_season"] = latest_season
                manifest["player_details_last_fetched"] = today.isoformat()
                save_manifest(manifest_path, manifest)
                print(f"  Saved {len(df_det):,} {comp} player details.")


def main() -> None:
    project_root = get_project_root()
    base_raw_dir = project_root / "afl" / "data" / "raw"
    rscript_exe = find_rscript_exe()
    print(f"[Runtime] Using Rscript: {rscript_exe}")

    for comp in ("AFLM", "AFLW"):
        sync_comp(rscript_exe, base_raw_dir, comp)


if __name__ == "__main__":
    main()