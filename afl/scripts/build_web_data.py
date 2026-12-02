from __future__ import annotations

import json
from pathlib import Path
import pandas as pd
from datetime import datetime, timezone

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = AFL_DIR / "data" / "raw"
WEB_DIR = AFL_DIR / "data" / "web"

STAT_COLUMNS = [
    ("tog", "timeOnGroundPercentage", 0),
    ("disp", "disposals", 0),
    ("k", "kicks", 0),
    ("hb", "handballs", 0),
    ("tp", "totalPossessions", 0),
    ("cp", "contestedPossessions", 0),
    ("up", "uncontestedPossessions", 0),
    ("cpr", "extendedStats.contestedPossessionRate", 1),
    ("ed", "extendedStats.effectiveDisposals", 0),
    ("ek", "extendedStats.effectiveKicks", 0),
    ("de", "disposalEfficiency", 1),
    ("ke", "extendedStats.kickEfficiency", 1),
    ("khr", "extendedStats.kickToHandballRatio", 2),
    ("mk", "marks", 0),
    ("cm", "contestedMarks", 0),
    ("mi50", "marksInside50", 0),
    ("mol", "extendedStats.marksOnLead", 0),
    ("im", "extendedStats.interceptMarks", 0),
    ("g", "goals", 0),
    ("b", "behinds", 0),
    ("sag", "shotsAtGoal", 0),
    ("ga_pct", "goalAccuracy", 1),
    ("ga", "goalAssists", 0),
    ("si", "scoreInvolvements", 0),
    ("sl", "extendedStats.scoreLaunches", 0),
    ("i50", "inside50s", 0),
    ("r50", "rebound50s", 0),
    ("mg", "metresGained", 0),
    ("bn", "bounces", 0),
    ("cc", "clearances.centreClearances", 0),
    ("sc", "clearances.stoppageClearances", 0),
    ("cl", "clearances.totalClearances", 0),
    ("cba", "extendedStats.centreBounceAttendances", 0),
    ("ho", "hitouts", 0),
    ("rc", "extendedStats.ruckContests", 0),
    ("hta", "extendedStats.hitoutsToAdvantage", 0),
    ("hwp", "extendedStats.hitoutWinPercentage", 1),
    ("htar", "extendedStats.hitoutToAdvantageRate", 1),
    ("tk", "tackles", 0),
    ("ti50", "tacklesInside50", 0),
    ("pa", "extendedStats.pressureActs", 0),
    ("dhpa", "extendedStats.defHalfPressureActs", 0),
    ("int", "intercepts", 0),
    ("one_pct", "onePercenters", 0),
    ("sp", "extendedStats.spoils", 0),
    ("d1o1", "extendedStats.contestDefOneOnOnes", 0),
    ("d1o1_l", "extendedStats.contestDefLosses", 0),
    ("d1o1_lp", "extendedStats.contestDefLossPercentage", 1),
    ("o1o1", "extendedStats.contestOffOneOnOnes", 0),
    ("o1o1_w", "extendedStats.contestOffWins", 0),
    ("o1o1_wp", "extendedStats.contestOffWinsPercentage", 1),
    ("gbg", "extendedStats.groundBallGets", 0),
    ("f50gbg", "extendedStats.f50GroundBallGets", 0),
    ("ki", "extendedStats.kickins", 0),
    ("kipo", "extendedStats.kickinsPlayon", 0),
    ("ff", "freesFor", 0),
    ("fa", "freesAgainst", 0),
    ("clg", "clangers", 0),
    ("to", "turnovers", 0),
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

    match_dt = pd.to_datetime(stats_df["utcStartTime"], utc=True, errors="coerce")
    stats_df["match_date"] = (
        match_dt.dt.tz_convert("Australia/Melbourne").dt.strftime("%Y-%m-%d")
    )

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

        cap_val = lat.get("player.captain")
        captain = "Yes" if (pd.notna(cap_val) and bool(cap_val)) else "No"

        dob = first_valid(det.get("dateOfBirth"))
        height = clean_num(det.get("heightInCm"), 0)
        if height is not None and height <= 0:
            height = None

        draft_yr = clean_num(det.get("draftYear"), 0)
        if draft_yr is not None and draft_yr <= 0:
            draft_yr = None

        draft_type = first_valid(det.get("draftType"))

        draft_pick = clean_num(det.get("draftPosition"), 0)
        if draft_pick is not None and draft_pick <= 0:
            draft_pick = None

        debut_yr = clean_num(det.get("debutYear"), 0)
        if debut_yr is not None and debut_yr <= 0:
            debut_yr = None

        recruited = first_valid(det.get("recruitedFrom"))

        # [id, name, pos, jumper, captain, dob, height, draft_yr, draft_type, draft_pick, debut_yr, recruited]
        players_payload.append(
            [
                pid,
                full_name,
                pos,
                jumper,
                captain,
                dob,
                height,
                draft_yr,
                draft_type,
                draft_pick,
                debut_yr,
                recruited,
            ]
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
        "schema_version": 2,
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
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