from __future__ import annotations

import json
from pathlib import Path
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = AFL_DIR / "data" / "raw"
WEB_DIR = AFL_DIR / "data" / "web"

STAT_COLUMNS = [
    ("tog", "timeOnGroundPercentage", 0),
    ("k", "kicks", 0),
    ("hb", "handballs", 0),
    ("disp", "disposals", 0),
    ("mk", "marks", 0),
    ("g", "goals", 0),
    ("b", "behinds", 0),
    ("tk", "tackles", 0),
    ("ho", "hitouts", 0),
    ("cl", "clearances.totalClearances", 0),
    ("cp", "contestedPossessions", 0),
    ("up", "uncontestedPossessions", 0),
    ("i50", "inside50s", 0),
    ("r50", "rebound50s", 0),
    ("int", "intercepts", 0),
    ("one_pct", "onePercenters", 0),
    ("mg", "metresGained", 0),
    ("si", "scoreInvolvements", 0),
    ("pa", "extendedStats.pressureActs", 0),
    ("de", "disposalEfficiency", 1),
    ("af", "dreamTeamPoints", 0),
    ("rat", "ratingPoints", 1),
]


def clean_num(val, decimals: int):
    if val is None or pd.isna(val):
        return None
    if decimals == 0:
        return int(round(float(val)))
    return round(float(val), decimals)


def first_valid(*vals) -> str | None:
    for v in vals:
        if v is not None and not pd.isna(v):
            s = str(v).strip()
            if s and s != "<NA>":
                return s
    return None


def main() -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)

    stats_df = pd.read_parquet(RAW_DIR / "player_stats_all.parquet")
    details_df = pd.read_parquet(RAW_DIR / "player_details.parquet")

    # Convert UTC kickoff to Melbourne local match date (YYYY-MM-DD)
    match_dt = pd.to_datetime(stats_df["utcStartTime"], utc=True, errors="coerce")
    stats_df["match_date"] = (
        match_dt.dt.tz_convert("Australia/Melbourne").dt.strftime("%Y-%m-%d")
    )

    # Drop any rows missing a valid playerId or match_date
    stats_df = stats_df[
        stats_df["player.playerId"].notna() & stats_df["match_date"].notna()
    ].copy()

    stats_df["is_home"] = (
        stats_df["teamStatus"].fillna("").astype(str).str.lower() == "home"
    ).astype(int)
    stats_df["is_final"] = (
        stats_df["round.name"].fillna("").astype(str).str.lower().str.contains("final")
    ).astype(int)

    teams = sorted(stats_df["team.name"].dropna().astype(str).unique().tolist())
    venues = sorted(stats_df["venue.name"].dropna().astype(str).unique().tolist())
    team_to_idx = {t: i for i, t in enumerate(teams)}
    venue_to_idx = {v: i for i, v in enumerate(venues)}

    details_df = details_df[details_df["providerId"].notna()].copy()
    details_map = (
        details_df.drop_duplicates("providerId")
        .set_index("providerId")
        .to_dict(orient="index")
    )

    stats_sorted = stats_df.sort_values(["season", "match_date"])
    latest_rows = (
        stats_sorted.drop_duplicates("player.playerId", keep="last")
        .set_index("player.playerId")
        .to_dict(orient="index")
    )

    player_ids = sorted(stats_df["player.playerId"].astype(str).unique().tolist())
    player_to_idx = {pid: i for i, pid in enumerate(player_ids)}

    players_payload = []
    positions_set = set()

    for pid in player_ids:
        det = details_map.get(pid, {})
        lat = latest_rows.get(pid, {})

        given = first_valid(det.get("firstName"), lat.get("player.givenName")) or ""
        surname = first_valid(det.get("surname"), lat.get("player.surname")) or ""
        full_name = f"{given} {surname}".strip()

        pos = first_valid(det.get("position"), lat.get("player.player.position")) or ""
        if pos:
            positions_set.add(pos)

        jumper = clean_num(det.get("jumperNumber"), 0)
        if jumper is None:
            jumper = clean_num(lat.get("player.playerJumperNumber"), 0)

        dob = first_valid(det.get("dateOfBirth"))
        height = clean_num(det.get("heightInCm"), 0)
        if height is not None and height <= 0:
            height = None

        draft_yr = clean_num(det.get("draftYear"), 0)
        if draft_yr is not None and draft_yr <= 0:
            draft_yr = None

        draft_pick = clean_num(det.get("draftPosition"), 0)
        if draft_pick is not None and draft_pick <= 0:
            draft_pick = None

        debut_yr = clean_num(det.get("debutYear"), 0)
        if debut_yr is not None and debut_yr <= 0:
            debut_yr = None

        # [id, name, pos, jumper, dob, height, draft_yr, draft_pick, debut_yr]
        players_payload.append(
            [pid, full_name, pos, jumper, dob, height, draft_yr, draft_pick, debut_yr]
        )

    seasons = sorted(stats_df["season"].dropna().astype(int).unique().tolist())

    for season in seasons:
        sub = stats_df[stats_df["season"] == season]
        rows = []
        for _, r in sub.iterrows():
            pid = str(r["player.playerId"])
            p_idx = player_to_idx[pid]
            t_val = r["team.name"]
            v_val = r["venue.name"]
            t_idx = team_to_idx.get(str(t_val), -1) if pd.notna(t_val) else -1
            v_idx = venue_to_idx.get(str(v_val), -1) if pd.notna(v_val) else -1

            base = [
                p_idx,
                str(r["match_date"]),
                t_idx,
                v_idx,
                int(r["is_home"]),
                int(r["is_final"]),
            ]
            stat_vals = [clean_num(r.get(raw_col), dec) for _, raw_col, dec in STAT_COLUMNS]
            rows.append(base + stat_vals)

        out_file = WEB_DIR / f"stats_{season}.json"
        out_file.write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
        print(f"Wrote {out_file.name}: {len(rows):,} rows ({out_file.stat().st_size / 1024:.1f} KB)")

    meta = {
        "seasons": seasons,
        "default_season": max(seasons),
        "min_date": str(stats_df["match_date"].min()),
        "max_date": str(stats_df["match_date"].max()),
        "teams": teams,
        "venues": venues,
        "positions": sorted(positions_set),
        "row_fields": ["p", "d", "t", "v", "h", "f"] + [key for key, _, _ in STAT_COLUMNS],
    }

    (WEB_DIR / "meta.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    (WEB_DIR / "players.json").write_text(
        json.dumps(players_payload, separators=(",", ":")), encoding="utf-8"
    )
    print(f"\nDone! Web dataset built in {WEB_DIR}")


if __name__ == "__main__":
    main()