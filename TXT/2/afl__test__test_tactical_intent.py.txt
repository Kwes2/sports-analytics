from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
import pandas as pd

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

YEARS = [2022, 2023, 2024, 2025]


def build_q4_margin_lookup(worm: dict):
    """Returns 5-second Home margin in Q4 and seconds spent in Leading (+4..+24) vs Trailing (-24..-4)."""
    q_secs = worm.get("q_secs") or [1830, 1830, 1830, 1830]
    if len(q_secs) < 4:
        return None, None
    q4_dur = int(q_secs[3] or 1830)
    evs = [e for e in (worm.get("ev") or []) if e[0] <= 4]
    evs.sort(key=lambda x: (x[0], x[1] or 0))

    # Find score entering Q4
    h_sc = a_sc = 0
    q4_evs = []
    for e in evs:
        if e[0] < 4:
            h_sc = e[5] if e[5] is not None else h_sc
            a_sc = e[6] if e[6] is not None else a_sc
        else:
            q4_evs.append(e)

    grid = {}
    secs = {"lead": 0.0, "trail": 0.0}
    ptr = 0

    for t in range(0, q4_dur + 1, 5):
        while ptr < len(q4_evs) and (q4_evs[ptr][1] or 0) <= t:
            e = q4_evs[ptr]
            h_sc = e[5] if e[5] is not None else h_sc
            a_sc = e[6] if e[6] is not None else a_sc
            ptr += 1

        margin = h_sc - a_sc
        grid[t // 5] = margin
        if t < q4_dur:
            if 4 <= margin <= 24:
                secs["lead"] += 5.0
            elif -24 <= margin <= -4:
                secs["trail"] += 5.0

    def get_margin(sec: int) -> int:
        b = sec // 5
        if b in grid:
            return grid[b]
        return grid[max(grid.keys())] if grid else 0

    return secs, get_margin


def make_b():
    return {"mins": 0.0, "disp": 0, "k": 0, "hb": 0, "mk": 0, "up": 0, "cp": 0}


def main() -> None:
    acc = defaultdict(lambda: {"lead": make_b(), "trail": make_b()})
    total_games = 0

    for yr in YEARS:
        matches = json.loads((WEB_DIR / f"matches_{yr}.json").read_text())
        worms = json.loads((WEB_DIR / f"worms_{yr}.json").read_text())

        for m, w in zip(matches, worms):
            if not w or not w.get("ev"):
                continue
            mid = str(m[0]).replace("CD_M", "").strip()
            pbp_path = RAW_PBP_DIR / f"{mid}.json"
            if not pbp_path.exists():
                continue

            secs, get_margin = build_q4_margin_lookup(w)
            if secs is None:
                continue

            pbp = json.loads(pbp_path.read_text(encoding="utf-8"))
            mi = pbp.get("matchInfo", {})
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            h_name, a_name = mi.get("homeSquadName"), mi.get("awaySquadName")
            if not h_sq or not a_sq:
                continue

            acc[h_name]["lead"]["mins"] += secs["lead"] / 60.0
            acc[h_name]["trail"]["mins"] += secs["trail"] / 60.0
            acc[a_name]["lead"]["mins"] += secs["trail"] / 60.0
            acc[a_name]["trail"]["mins"] += secs["lead"] / 60.0

            for trx in pbp.get("matchTrxs", []):
                if trx.get("period") != 4:
                    continue
                sq = trx.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                sec = trx.get("periodSeconds")
                if sec is None:
                    continue

                h_mar = get_margin(int(sec))
                t_mar = h_mar if sq == h_sq else -h_mar
                t_name = h_name if sq == h_sq else a_name

                if 4 <= t_mar <= 24:
                    st = "lead"
                elif -24 <= t_mar <= -4:
                    st = "trail"
                else:
                    continue

                stats = set(trx.get("stats") or [])
                if "disposal" in stats: acc[t_name][st]["disp"] += 1
                if "kick" in stats: acc[t_name][st]["k"] += 1
                if "handball" in stats: acc[t_name][st]["hb"] += 1
                if "mark" in stats: acc[t_name][st]["mk"] += 1
                if "uncontestedPossession" in stats: acc[t_name][st]["up"] += 1
                if "contestedPossession" in stats: acc[t_name][st]["cp"] += 1

            total_games += 1

    print(f"Analyzed Q4 Tactical Shifts across {total_games} matches ({YEARS[0]}–{YEARS[-1]})")
    print("Comparing ONLY close-ish Q4 states: Leading (+4 to +24 pts) vs Trailing (-24 to -4 pts)\n")

    rows = []
    for team, d in sorted(acc.items()):
        l, t = d["lead"], d["trail"]
        if l["mins"] < 30 or t["mins"] < 30:
            continue
        
        mk_per_100d_L = (l["mk"] / l["disp"] * 100) if l["disp"] else 0
        mk_per_100d_T = (t["mk"] / t["disp"] * 100) if t["disp"] else 0

        kh_L = (l["k"] / l["hb"]) if l["hb"] else 0
        kh_T = (t["k"] / t["hb"]) if t["hb"] else 0

        up_pct_L = (l["up"] / (l["up"] + l["cp"]) * 100) if (l["up"] + l["cp"]) else 0
        up_pct_T = (t["up"] / (t["up"] + t["cp"]) * 100) if (t["up"] + t["cp"]) else 0

        rows.append({
            "Team": team,
            "Q4_Min_Lead": int(l["mins"]),
            "Q4_Min_Trail": int(t["mins"]),
            "Mk/100D_Lead": round(mk_per_100d_L, 1),
            "Mk/100D_Trail": round(mk_per_100d_T, 1),
            "Mk_Shift": round(mk_per_100d_L - mk_per_100d_T, 1),
            "K:HB_Lead": round(kh_L, 2),
            "K:HB_Trail": round(kh_T, 2),
            "K:HB_Shift": round(kh_L - kh_T, 2),
            "UP%_Lead": round(up_pct_L, 1),
            "UP%_Trail": round(up_pct_T, 1),
        })

    df = pd.DataFrame(rows)
    print("=== LEAGUE-WIDE Q4 TACTICAL SHIFT ===")
    print(f"Marks per 100 Disposals : Leading = {df['Mk/100D_Lead'].mean():.1f} | Trailing = {df['Mk/100D_Trail'].mean():.1f} (Shift: {df['Mk_Shift'].mean():+.1f})")
    print(f"Kick-to-Handball Ratio  : Leading = {df['K:HB_Lead'].mean():.2f} | Trailing = {df['K:HB_Trail'].mean():.2f} (Shift: {df['K:HB_Shift'].mean():+.2f})")
    print(f"Uncontested Poss %      : Leading = {df['UP%_Lead'].mean():.1f}% | Trailing = {df['UP%_Trail'].mean():.1f}%")

    print("\n=== CLUBS SORTED BY BIGGEST 'KEEPINGS-OFF' SHIFT (Marks/100 Disp Leading vs Trailing) ===")
    print(df.sort_values("Mk_Shift", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()