from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

AFL_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = AFL_DIR / "data" / "raw" / "dfs_zones"
WEB_DIR = AFL_DIR / "data" / "web"

ABBR_TO_TEAM = {
    "ADE": "Adelaide Crows",
    "BL": "Brisbane Lions",
    "BRL": "Brisbane Lions",
    "CAR": "Carlton",
    "COL": "Collingwood",
    "ESS": "Essendon",
    "FRE": "Fremantle",
    "GEE": "Geelong Cats",
    "GCS": "Gold Coast SUNS",
    "GCFC": "Gold Coast SUNS",
    "GWS": "GWS GIANTS",
    "HAW": "Hawthorn",
    "MEL": "Melbourne",
    "NTH": "North Melbourne",
    "NMFC": "North Melbourne",
    "PTA": "Port Adelaide",
    "PA": "Port Adelaide",
    "RIC": "Richmond",
    "STK": "St Kilda",
    "SYD": "Sydney Swans",
    "WCE": "West Coast Eagles",
    "WBD": "Western Bulldogs",
    "WB": "Western Bulldogs",
}


def to_int(v) -> int:
    try:
        if v is None or v == "":
            return 0
        return int(round(float(v)))
    except Exception:
        return 0


def calc_field_pos(d50: int, dm: int, am: int, a50: int) -> float | None:
    tot = d50 + dm + am + a50
    if tot <= 0:
        return None
    # 0.00 = pure DEF 50, 0.33 = DEF MID, 0.67 = FWD MID, 1.00 = pure FWD 50
    return round((0 * d50 + 1 * dm + 2 * am + 3 * a50) / (3.0 * tot), 3)


def main() -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(RAW_DIR.glob("CD_M*.json"))
    if not files:
        print("No CD_M*.json files found in", RAW_DIR)
        return

    print(f"Compiling {len(files):,} DFS Zone match files...")

    # Player-season accumulators
    p_seasons: dict[str, dict[str, dict]] = defaultdict(dict)
    # Team-season accumulators
    t_seasons: dict[str, dict[str, dict]] = defaultdict(dict)
    # Per-season match lookup: matchId -> pid -> [d50, dm, am, a50, sc, pos]
    match_by_year: dict[str, dict[str, dict[str, list]]] = defaultdict(dict)

    matches_by_year: dict[str, int] = defaultdict(int)

    for fpath in files:
        try:
            d = json.loads(fpath.read_text(encoding="utf-8"))
        except Exception:
            continue

        yr = str(d.get("year") or "").strip()
        mid = str(d.get("matchId") or fpath.stem).strip()
        if not yr.isdigit():
            continue

        h_team = ABBR_TO_TEAM.get(str(d.get("homeAbbr") or "").upper(), str(d.get("homeAbbr") or ""))
        a_team = ABBR_TO_TEAM.get(str(d.get("awayAbbr") or "").upper(), str(d.get("awayAbbr") or ""))

        matches_by_year[yr] += 1
        m_lookup: dict[str, list] = {}

        for side_key, team_name in (("home", h_team), ("away", a_team)):
            if team_name not in t_seasons[yr]:
                t_seasons[yr][team_name] = {
                    "team": team_name, "gp": 0,
                    "d50": 0, "dm": 0, "am": 0, "a50": 0,
                    "sc": 0, "fp": 0,
                }
            t_rec = t_seasons[yr][team_name]
            t_rec["gp"] += 1

            for p in (d.get(side_key) or []):
                pid = str(p.get("pid") or "").strip()
                if not pid:
                    continue
                d50 = to_int(p.get("d50"))
                dm = to_int(p.get("dm"))
                am = to_int(p.get("am"))
                a50 = to_int(p.get("a50"))
                sc = to_int(p.get("sc"))
                fp = to_int(p.get("fp"))
                tog = to_int(p.get("tog"))
                pos = str(p.get("pos") or "").strip().upper()

                # Only count played appearances in GP if TOG > 0 or recorded any stat
                played = (tog > 0) or (d50 + dm + am + a50 > 0) or (sc != 0) or (fp != 0)

                m_lookup[pid] = [d50, dm, am, a50, sc, pos]

                t_rec["d50"] += d50
                t_rec["dm"] += dm
                t_rec["am"] += am
                t_rec["a50"] += a50
                t_rec["sc"] += sc
                t_rec["fp"] += fp

                if not played:
                    continue

                if pid not in p_seasons[yr]:
                    p_seasons[yr][pid] = {
                        "pid": pid,
                        "name": str(p.get("name") or "").strip(),
                        "team": team_name,
                        "gp": 0, "d50": 0, "dm": 0, "am": 0, "a50": 0,
                        "sc": 0, "fp": 0, "tog": 0,
                        "pos_counts": Counter(),
                    }
                pr = p_seasons[yr][pid]
                pr["team"] = team_name
                pr["gp"] += 1
                pr["d50"] += d50
                pr["dm"] += dm
                pr["am"] += am
                pr["a50"] += a50
                pr["sc"] += sc
                pr["fp"] += fp
                pr["tog"] += tog
                if pos and pos != "INT":
                    pr["pos_counts"][pos] += 1
                elif pos == "INT":
                    pr["pos_counts"]["INT"] += 1

        match_by_year[yr][mid] = m_lookup

    # Finalize compact player-season & team-season structures
    seasons_sorted = sorted([int(y) for y in p_seasons.keys()])
    players_out: dict[str, list[dict]] = {}
    teams_out: dict[str, list[dict]] = {}

    for yr_int in seasons_sorted:
        yr = str(yr_int)
        p_rows = []
        for pr in p_seasons[yr].values():
            # Pick most common non-INT starting position; fall back to INT
            pc: Counter = pr["pos_counts"]
            non_int = [(p, c) for p, c in pc.items() if p != "INT"]
            if non_int:
                primary_pos = max(non_int, key=lambda x: x[1])[0]
            elif pc:
                primary_pos = "INT"
            else:
                primary_pos = ""

            p_rows.append({
                "pid": pr["pid"],
                "name": pr["name"],
                "team": pr["team"],
                "pos": primary_pos,
                "gp": pr["gp"],
                "d50": pr["d50"],
                "dm": pr["dm"],
                "am": pr["am"],
                "a50": pr["a50"],
                "sc": pr["sc"],
                "fp": pr["fp"],
                "tog": pr["tog"],
                "fpos": calc_field_pos(pr["d50"], pr["dm"], pr["am"], pr["a50"]),
            })
        p_rows.sort(key=lambda x: -(x["sc"] / max(1, x["gp"])))
        players_out[yr] = p_rows

        t_rows = []
        for tr in t_seasons[yr].values():
            t_rows.append({
                **tr,
                "fpos": calc_field_pos(tr["d50"], tr["dm"], tr["am"], tr["a50"]),
            })
        t_rows.sort(key=lambda x: x["team"])
        teams_out[yr] = t_rows

        # Write per-year match lookup for Box Score heatmap bars
        ym_path = WEB_DIR / f"zones_match_{yr}.json"
        ym_tmp = ym_path.with_suffix(".tmp")
        ym_tmp.write_text(json.dumps(match_by_year[yr], separators=(",", ":")), encoding="utf-8")
        os.replace(ym_tmp, ym_path)

    payload = {
        "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "seasons": seasons_sorted,
        "matches_by_year": {str(y): matches_by_year[str(y)] for y in seasons_sorted},
        "total_matches": sum(matches_by_year.values()),
        "players_by_season": players_out,
        "teams_by_season": teams_out,
    }

    out_path = WEB_DIR / "zones.json"
    tmp_path = out_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp_path, out_path)

    print(f"[Done] Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    print(f"  Seasons: {seasons_sorted}")
    print(f"  Matches per year: {dict(sorted(matches_by_year.items()))}")


if __name__ == "__main__":
    main()

