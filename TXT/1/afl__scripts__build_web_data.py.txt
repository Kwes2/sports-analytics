from __future__ import annotations

import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_BASE = AFL_DIR / "data" / "raw"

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


def parse_bool_flag(val) -> bool:
    if val is None or pd.isna(val):
        return False
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes", "t")


def pick_col(columns: pd.Index, candidates: list[str]) -> str | None:
    lower_map = {c.lower(): c for c in columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


def load_results_lookup(results_path: Path) -> tuple[dict[str, dict], dict[tuple, dict]]:
    by_id: dict[str, dict] = {}
    by_key: dict[tuple, dict] = {}
    if not results_path.exists():
        return by_id, by_key

    res_df = pd.read_parquet(results_path)
    if res_df.empty:
        return by_id, by_key

    id_col = pick_col(res_df.columns, ["match.matchId", "providerId", "matchId", "match.providerId"])
    dt_col = pick_col(res_df.columns, ["match.date", "utcStartTime", "match.utcStartTime"])
    ht_col = pick_col(res_df.columns, ["home.team.name", "match.home.team.name", "homeTeam.name"])
    at_col = pick_col(res_df.columns, ["away.team.name", "match.away.team.name", "awayTeam.name"])
    hg_col = pick_col(res_df.columns, ["home.score.goals", "homeTeamScore.matchScore.goals"])
    hb_col = pick_col(res_df.columns, ["home.score.behinds", "homeTeamScore.matchScore.behinds"])
    hs_col = pick_col(res_df.columns, ["home.score.totalScore", "homeTeamScore.matchScore.totalScore"])
    ag_col = pick_col(res_df.columns, ["away.score.goals", "awayTeamScore.matchScore.goals"])
    ab_col = pick_col(res_df.columns, ["away.score.behinds", "awayTeamScore.matchScore.behinds"])
    as_col = pick_col(res_df.columns, ["away.score.totalScore", "awayTeamScore.matchScore.totalScore"])

    if dt_col:
        dt = pd.to_datetime(res_df[dt_col], utc=True, errors="coerce")
        res_df["_mdate"] = dt.dt.tz_convert("Australia/Melbourne").dt.strftime("%Y-%m-%d")
    else:
        res_df["_mdate"] = None

    for _, row in res_df.iterrows():
        info = {
            "hg": clean_num(row.get(hg_col), 0) if hg_col else None,
            "hb": clean_num(row.get(hb_col), 0) if hb_col else None,
            "hs": clean_num(row.get(hs_col), 0) if hs_col else None,
            "ag": clean_num(row.get(ag_col), 0) if ag_col else None,
            "ab": clean_num(row.get(ab_col), 0) if ab_col else None,
            "as": clean_num(row.get(as_col), 0) if as_col else None,
        }
        if id_col and pd.notna(row.get(id_col)):
            by_id[str(row.get(id_col)).strip()] = info
        if ht_col and at_col and pd.notna(row.get("_mdate")):
            by_key[(str(row.get("_mdate")), str(row.get(ht_col)), str(row.get(at_col)))] = info

    return by_id, by_key


def rank_teams_from_stats(team_stats: dict[str, tuple[int, int, int, int]], teams_in_season: list[str]) -> dict[str, int]:
    """
    Rank teams by (win_pct DESC, percentage DESC, team_name ASC).
    team_stats[t] = (gp, pts, pf, pa), where win=4, draw=2, loss=0.
    """
    scored = []
    for t in teams_in_season:
        gp, pts, pf, pa = team_stats.get(t, (0, 0, 0, 0))
        if gp == 0:
            return {}
        win_pct = pts / (4.0 * gp)
        pct = (pf / pa * 100.0) if pa > 0 else 0.0
        scored.append((win_pct, pct, t))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    return {t: rank for rank, (_, _, t) in enumerate(scored, start=1)}


def compute_all_match_rankings(all_matches: list[dict], teams_by_season: dict[int, list[str]]) -> dict[str, dict[str, dict[str, int]]]:
    """
    Compute 3 ranking maps for every match_id:
      - eos: End-of-season H&A ladder rank
      - std: Season-to-date H&A ladder rank at match time (Round 0/1 uses previous season final ladder)
      - r20: Rolling last-20 H&A matches rank at match time
    """
    # 1. End-of-season H&A ladders
    eos_ladders: dict[int, dict[str, int]] = {}
    by_season = defaultdict(list)
    for m in all_matches:
        by_season[m["season"]].append(m)

    for season, m_list in sorted(by_season.items()):
        t_acc: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])  # gp, pts, pf, pa
        for m in m_list:
            if m["is_final"] == 1 or m["hs"] is None or m["as"] is None:
                continue
            ht, at, hs, aws = m["ht"], m["at"], m["hs"], m["as"]
            t_acc[ht][0] += 1
            t_acc[at][0] += 1
            t_acc[ht][2] += hs
            t_acc[ht][3] += aws
            t_acc[at][2] += aws
            t_acc[at][3] += hs
            if hs > aws:
                t_acc[ht][1] += 4
            elif aws > hs:
                t_acc[at][1] += 4
            else:
                t_acc[ht][1] += 2
                t_acc[at][1] += 2

        eos_ladders[season] = rank_teams_from_stats(
            {k: tuple(v) for k, v in t_acc.items()}, teams_by_season[season]
        )

    # 2. Season-to-date (at match time) + Rolling-20 (H&A only)
    seasons_sorted = sorted(by_season.keys())
    std_acc_by_season: dict[int, dict[str, list[int]]] = {
        s: defaultdict(lambda: [0, 0, 0, 0]) for s in seasons_sorted
    }
    rolling_hist: dict[str, deque[tuple[int, int, int]]] = defaultdict(lambda: deque(maxlen=20))

    match_ranks: dict[str, dict[str, dict[str, int]]] = {}

    # Process chronologically by date across all seasons
    matches_by_date: dict[str, list[dict]] = defaultdict(list)
    for m in sorted(all_matches, key=lambda x: (x["date"], x["id"])):
        matches_by_date[m["date"]].append(m)

    for mdate in sorted(matches_by_date.keys()):
        day_matches = matches_by_date[mdate]

        # Snapshot ranks BEFORE applying today's H&A results
        for m in day_matches:
            season = m["season"]
            s_teams = teams_by_season[season]
            prev_seasons = [s for s in seasons_sorted if s < season]
            prev_ladder = eos_ladders.get(prev_seasons[-1], {}) if prev_seasons else {}

            # EOS
            eos_map = eos_ladders.get(season, {})

            # STD: Round 0/1 uses previous season's final ladder; Round 2+ uses current season STD (fallback to prev if 0 GP)
            if m["round_num"] is not None and m["round_num"] <= 1:
                std_map = prev_ladder
            else:
                curr_acc = std_acc_by_season[season]
                # Check if all teams have >= 1 game, else blend missing from prev_ladder
                scored = []
                all_ready = True
                for t in s_teams:
                    gp, pts, pf, pa = curr_acc.get(t, [0, 0, 0, 0])
                    if gp > 0:
                        win_pct = pts / (4.0 * gp)
                        pct = (pf / pa * 100.0) if pa > 0 else 0.0
                        scored.append((win_pct, pct, t))
                    elif t in prev_ladder:
                        # Place unplayed teams in relative previous-season order
                        scored.append((0.5, 100.0 - prev_ladder[t] * 0.01, t))
                    else:
                        all_ready = False
                if all_ready and len(scored) == len(s_teams):
                    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
                    std_map = {t: idx for idx, (_, _, t) in enumerate(scored, start=1)}
                else:
                    std_map = prev_ladder

            # Rolling Last 20 (H&A only)
            r20_scored = []
            r20_ready = True
            for t in s_teams:
                hist = rolling_hist[t]
                if not hist:
                    r20_ready = False
                    break
                gp = len(hist)
                pts = sum(x[0] for x in hist)
                pf = sum(x[1] for x in hist)
                pa = sum(x[2] for x in hist)
                win_pct = pts / (4.0 * gp)
                pct = (pf / pa * 100.0) if pa > 0 else 0.0
                r20_scored.append((win_pct, pct, t))
            if r20_ready and len(r20_scored) == len(s_teams):
                r20_scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
                r20_map = {t: idx for idx, (_, _, t) in enumerate(r20_scored, start=1)}
            else:
                r20_map = {}

            match_ranks[m["id"]] = {
                "eos": {m["ht"]: eos_map.get(m["ht"]), m["at"]: eos_map.get(m["at"])},
                "std": {m["ht"]: std_map.get(m["ht"]), m["at"]: std_map.get(m["at"])},
                "r20": {m["ht"]: r20_map.get(m["ht"]), m["at"]: r20_map.get(m["at"])},
            }

        # Apply today's concluded H&A results to STD & Rolling-20 histories
        for m in day_matches:
            if m["is_final"] == 1 or m["hs"] is None or m["as"] is None:
                continue
            season = m["season"]
            ht, at, hs, aws = m["ht"], m["at"], m["hs"], m["as"]
            h_pts = 4 if hs > aws else (2 if hs == aws else 0)
            a_pts = 4 if aws > hs else (2 if aws == hs else 0)

            for team, pts, pf, pa in ((ht, h_pts, hs, aws), (at, a_pts, aws, hs)):
                std_acc_by_season[season][team][0] += 1
                std_acc_by_season[season][team][1] += pts
                std_acc_by_season[season][team][2] += pf
                std_acc_by_season[season][team][3] += pa
                rolling_hist[team].append((pts, pf, pa))

    return match_ranks


def build_comp(comp_name: str, raw_dir: Path, web_dir: Path) -> None:
    stats_path = raw_dir / "player_stats_all.parquet"
    details_path = raw_dir / "player_details.parquet"
    results_path = raw_dir / "results_all.parquet"

    if not stats_path.exists():
        print(f"[{comp_name}] No {stats_path} found, skipping.")
        return

    web_dir.mkdir(parents=True, exist_ok=True)
    stats_df = pd.read_parquet(stats_path)
    details_df = pd.read_parquet(details_path) if details_path.exists() else pd.DataFrame()
    res_by_id, res_by_key = load_results_lookup(results_path)

    match_dt = pd.to_datetime(stats_df["utcStartTime"], utc=True, errors="coerce")
    stats_df["match_date"] = match_dt.dt.tz_convert("Australia/Melbourne").dt.strftime("%Y-%m-%d")
    stats_df = stats_df[
        stats_df["player.playerId"].notna() & stats_df["match_date"].notna()
    ].copy()

    stats_df["is_home"] = (
        stats_df["teamStatus"].fillna("").astype(str).str.lower() == "home"
    ).astype(int)
    stats_df["is_final"] = (
        stats_df["round.name"].fillna("").astype(str).str.lower().str.contains("final")
    ).astype(int)

    all_team_series = pd.concat(
        [
            stats_df["team.name"].dropna().astype(str),
            stats_df["home.team.name"].dropna().astype(str),
            stats_df["away.team.name"].dropna().astype(str),
        ]
    )
    teams = sorted(all_team_series.unique().tolist())
    venues = sorted(stats_df["venue.name"].dropna().astype(str).unique().tolist())
    team_to_idx = {t: i for i, t in enumerate(teams)}
    venue_to_idx = {v: i for i, v in enumerate(venues)}

    if not details_df.empty and "providerId" in details_df.columns:
        details_df = details_df[details_df["providerId"].notna()].copy()
        details_map = (
            details_df.drop_duplicates("providerId").set_index("providerId").to_dict(orient="index")
        )
    else:
        details_map = {}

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

        captain = "Yes" if parse_bool_flag(lat.get("player.captain")) else "No"
        dob = first_valid(det.get("dateOfBirth"))
        height = clean_num(det.get("heightInCm"), 0)
        height = height if (height is not None and height > 0) else None
        draft_yr = clean_num(det.get("draftYear"), 0)
        draft_yr = draft_yr if (draft_yr is not None and draft_yr > 0) else None
        draft_type = first_valid(det.get("draftType"))
        draft_pick = clean_num(det.get("draftPosition"), 0)
        draft_pick = draft_pick if (draft_pick is not None and draft_pick > 0) else None
        debut_yr = clean_num(det.get("debutYear"), 0)
        debut_yr = debut_yr if (debut_yr is not None and debut_yr > 0) else None
        recruited = first_valid(det.get("recruitedFrom"))

        players_payload.append(
            [pid, full_name, pos, jumper, captain, dob, height, draft_yr, draft_type, draft_pick, debut_yr, recruited]
        )

    seasons = sorted(stats_df["season"].dropna().astype(int).unique().tolist())

    # Collect all matches across all seasons for cross-season Rolling-20 & STD fallback
    match_cols = [
        "providerId", "season", "match_date", "round.roundNumber", "round.name",
        "venue.name", "home.team.name", "away.team.name", "is_final", "status",
    ]
    all_m_df = (
        stats_df[match_cols]
        .drop_duplicates("providerId")
        .sort_values(["match_date", "providerId"])
        .reset_index(drop=True)
    )

    all_matches_meta: list[dict] = []
    teams_by_season: dict[int, list[str]] = {}
    for s in seasons:
        s_sub = stats_df[stats_df["season"] == s]
        s_teams = sorted(
            pd.concat([s_sub["home.team.name"].dropna(), s_sub["away.team.name"].dropna()])
            .astype(str).unique().tolist()
        )
        teams_by_season[s] = s_teams

    for _, m in all_m_df.iterrows():
        mid = str(m["providerId"])
        mdate = str(m["match_date"])
        ht_name = str(m["home.team.name"])
        at_name = str(m["away.team.name"])
        scores = res_by_id.get(mid) or res_by_key.get((mdate, ht_name, at_name)) or {}
        all_matches_meta.append({
            "id": mid,
            "season": int(m["season"]),
            "date": mdate,
            "round_num": clean_num(m["round.roundNumber"], 0),
            "round_name": first_valid(m["round.name"]) or "",
            "venue": str(m["venue.name"]) if pd.notna(m["venue.name"]) else "",
            "ht": ht_name,
            "at": at_name,
            "hg": scores.get("hg"),
            "hb": scores.get("hb"),
            "hs": scores.get("hs"),
            "ag": scores.get("ag"),
            "ab": scores.get("ab"),
            "as": scores.get("as"),
            "is_final": int(m["is_final"]),
            "status": first_valid(m["status"]) or "",
        })

    match_ranks = compute_all_match_rankings(all_matches_meta, teams_by_season)
    matches_by_season_map: dict[int, list[dict]] = defaultdict(list)
    for m in all_matches_meta:
        matches_by_season_map[m["season"]].append(m)

    for season in seasons:
        sub = stats_df[stats_df["season"] == season]
        s_matches = matches_by_season_map[season]

        match_id_to_idx: dict[str, int] = {}
        match_id_to_obj: dict[str, dict] = {}
        matches_payload = []

        for m_idx, m in enumerate(s_matches):
            mid = m["id"]
            match_id_to_idx[mid] = m_idx
            match_id_to_obj[mid] = m
            matches_payload.append([
                mid, m["date"], m["round_num"], m["round_name"],
                venue_to_idx.get(m["venue"], -1),
                team_to_idx.get(m["ht"], -1),
                team_to_idx.get(m["at"], -1),
                m["hg"], m["hb"], m["hs"], m["ag"], m["ab"], m["as"],
                m["is_final"], m["status"],
            ])

        rows = []
        for _, r in sub.iterrows():
            mid = str(r["providerId"])
            m_idx = match_id_to_idx[mid]
            m_obj = match_id_to_obj[mid]
            p_idx = player_to_idx[str(r["player.playerId"])]
            t_name = str(r["team.name"]) if pd.notna(r["team.name"]) else ""
            is_home = int(r["is_home"])
            opp_name = m_obj["at"] if is_home == 1 else m_obj["ht"]
            t_idx = team_to_idx.get(t_name, -1)
            o_idx = team_to_idx.get(opp_name, -1)
            v_idx = venue_to_idx.get(str(r["venue.name"]), -1) if pd.notna(r["venue.name"]) else -1

            hs, aws = m_obj["hs"], m_obj["as"]
            if hs is not None and aws is not None:
                team_sc, opp_sc = (hs, aws) if is_home == 1 else (aws, hs)
                margin = int(team_sc - opp_sc)
                res_code = 1 if margin > 0 else (0 if margin < 0 else 2)
            else:
                margin = None
                res_code = None

            rk = match_ranks.get(mid, {})
            r_eos = rk.get("eos", {}).get(opp_name)
            r_std = rk.get("std", {}).get(opp_name)
            r_r20 = rk.get("r20", {}).get(opp_name)

            base = [
                p_idx, m_idx, str(r["match_date"]), t_idx, o_idx, v_idx,
                is_home, int(r["is_final"]), res_code, margin,
                r_eos, r_std, r_r20,
            ]
            stat_vals = [clean_num(r.get(raw_col), dec) for _, raw_col, dec in STAT_COLUMNS]
            rows.append(base + stat_vals)

        (web_dir / f"matches_{season}.json").write_text(
            json.dumps(matches_payload, separators=(",", ":")), encoding="utf-8"
        )
        out_file = web_dir / f"stats_{season}.json"
        out_file.write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
        print(f"[{comp_name}] Wrote {out_file.name}: {len(rows):,} rows + {len(matches_payload)} matches")

    meta = {
        "schema_version": 4,
        "comp": comp_name,
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "seasons": seasons,
        "season_team_counts": {str(s): len(teams_by_season[s]) for s in seasons},
        "default_season": max(seasons),
        "min_date": str(stats_df["match_date"].min()),
        "max_date": str(stats_df["match_date"].max()),
        "teams": teams,
        "venues": venues,
        "positions": sorted(positions_set),
        "row_fields": ["p", "m", "d", "t", "o", "v", "h", "f", "res", "mar", "r_eos", "r_std", "r_r20"]
        + [k for k, _, _ in STAT_COLUMNS],
    }

    (web_dir / "meta.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    (web_dir / "players.json").write_text(
        json.dumps(players_payload, separators=(",", ":")), encoding="utf-8"
    )
    print(f"[{comp_name}] Web build complete -> {web_dir}\n")


def main() -> None:
    build_comp("AFLM", RAW_BASE, AFL_DIR / "data" / "web")
    build_comp("AFLW", RAW_BASE / "aflw", AFL_DIR / "data" / "web_aflw")


if __name__ == "__main__":
    main()