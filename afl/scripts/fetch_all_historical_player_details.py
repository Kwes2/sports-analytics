from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = AFL_DIR / "data" / "raw"
RSCRIPT_EXE = r"C:\Program Files\R\R-4.5.3\bin\x64\Rscript.exe"


def fetch_historical_details(comp: str, seasons: list[int], out_file: Path) -> None:
    print(f"[{comp}] Fetching player details for all seasons {seasons[0]}–{seasons[-1]}...")
    s_vec = f"c({','.join(map(str, seasons))})"
    r_code = f"""
suppressPackageStartupMessages(library(fitzRoy))
options(timeout = 60)

# Query historical roster years
all_details <- list()
for (yr in {s_vec}) {{
  message("  Fetching rosters for ", yr, "...")
  df <- tryCatch(
    fetch_player_details_afl(season = yr, comp = "{comp}"),
    error = function(e) NULL
  )
  if (!is.null(df) && nrow(df) > 0) {{
    df$roster_year <- yr
    all_details[[as.character(yr)]] <- as.data.frame(df)
  }}
}}

combined <- do.call(rbind, all_details)
if (!is.null(combined) && nrow(combined) > 0) {{
  # Convert any list columns to strings
  list_cols <- vapply(combined, is.list, logical(1))
  if (any(list_cols)) {{
    combined[list_cols] <- lapply(combined[list_cols], function(col) {{
      vapply(col, function(x) paste(unlist(x), collapse = "; "), character(1))
    }})
  }}
}}

write.csv(combined, "{out_file.as_posix()}", row.names = FALSE, fileEncoding = "UTF-8")
"""
    with tempfile.NamedTemporaryFile("w", suffix=".R", delete=False, encoding="utf-8") as tmp:
        tmp.write(r_code)
        tmp_path = Path(tmp.name)

    try:
        subprocess.run([RSCRIPT_EXE, str(tmp_path)], check=True)
    finally:
        tmp_path.unlink(missing_ok=True)

    if out_file.exists():
        df = pd.read_csv(out_file, encoding="utf-8", low_memory=False)
        print(f"[{comp}] Raw fetched rows: {len(df):,}")

        # Drop duplicates by providerId, keeping the most complete or latest roster record
        df = df[df["providerId"].notna()].sort_values("roster_year")
        deduped = df.drop_duplicates("providerId", keep="last")

        parquet_path = out_file.with_suffix(".parquet")
        deduped.to_parquet(parquet_path, index=False)
        deduped.to_csv(out_file, index=False)
        print(f"[{comp}] Saved {len(deduped):,} unique player bios -> {parquet_path}")


def main() -> None:
    # 1. AFLM: 2012 to 2026
    fetch_historical_details("AFLM", list(range(2012, 2027)), RAW_DIR / "player_details.csv")

    # 2. AFLW: 2017 to 2026 (if directory exists)
    aflw_dir = RAW_DIR / "aflw"
    if aflw_dir.exists():
        fetch_historical_details("AFLW", list(range(2017, 2027)), aflw_dir / "player_details.csv")


if __name__ == "__main__":
    main()