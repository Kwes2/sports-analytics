from __future__ import annotations

import json
import math
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"

TRAIN_END_YEAR = 2023  # Train: <=2023 (after 1st burn-in year) | Test OOS: 2024–2026
OPP_WINDOW_MATCHES = 20

TEAM_STATE = {
    "Adelaide Crows": "SA", "Port Adelaide": "SA",
    "Brisbane Lions": "QLD", "Gold Coast SUNS": "QLD",
    "Fremantle": "WA", "West Coast Eagles": "WA",
    "GWS GIANTS": "NSW", "Sydney Swans": "NSW",
    "Carlton": "VIC", "Collingwood": "VIC", "Essendon": "VIC",
    "Geelong Cats": "VIC", "Hawthorn": "VIC", "Melbourne": "VIC",
    "North Melbourne": "VIC", "Richmond": "VIC", "St Kilda": "VIC",
    "Western Bulldogs": "VIC",
}

VENUE_RULES = [
    ("m.c.g", "VIC"), ("mcg", "VIC"), ("melbourne cricket", "VIC"),
    ("marvel", "VIC"), ("etihad", "VIC"), ("docklands", "VIC"),
    ("gmhba", "VIC"), ("simonds", "VIC"), ("kardinia", "VIC"), ("skilled", "VIC"),
    ("mars stadium", "VIC"), ("eureka", "VIC"), ("ikon", "VIC"), ("princes park", "VIC"),
    ("whitten", "VIC"), ("punt road", "VIC"), ("victoria park", "VIC"),
    ("optus", "WA"), ("perth stadium", "WA"), ("domain", "WA"),
    ("patersons", "WA"), ("subiaco", "WA"), ("hands oval", "WA"),
    ("adelaide oval", "SA"), ("aami", "SA"), ("football park", "SA"),
    ("norwood", "SA"), ("mount barker", "SA"), ("summit sport", "SA"),
    ("adelaide hills", "SA"), ("barossa", "SA"),
    ("s.c.g", "NSW"), ("scg", "NSW"), ("sydney cricket", "NSW"),
    ("engie", "NSW"), ("giants", "NSW"), ("spotless", "NSW"), ("showground", "NSW"),
    ("anz stadium", "NSW"), ("accor", "NSW"), ("stadium australia", "NSW"),
    ("blacktown", "NSW"), ("coffs harbour", "NSW"), ("north sydney", "NSW"), ("henson", "NSW"),
    ("gabba", "QLD"), ("brisbane cricket", "QLD"),
    ("people first", "QLD"), ("heritage bank", "QLD"), ("metricon", "QLD"), ("carrara", "QLD"),
    ("cazaly", "QLD"), ("riverway", "QLD"), ("brighton homes", "QLD"), ("springfield", "QLD"),
    ("blundstone", "TAS"), ("bellerive", "TAS"), ("ninja", "TAS"),
    ("utas", "TAS"), ("university of tasmania", "TAS"), ("aurora", "TAS"), ("york park", "TAS"),
    ("manuka", "ACT"), ("unsw canberra", "ACT"), ("startrack", "ACT"),
    ("tio stadium", "NT"), ("marrara", "NT"), ("traeger", "NT"),
    ("jiangwan", "INTL"), ("shanghai", "INTL"), ("westpac", "INTL"), ("sky stadium", "INTL"), ("wellington", "INTL"),
]


def get_venue_state(venue_name: str) -> str:
    v = str(venue_name or "").strip().lower()
    for substr, st in VENUE_RULES:
        if substr in v:
            return st
    return "UNKNOWN"


def calc_fpos(z: np.ndarray) -> float:
    tot = float(np.sum(z))
    if tot <= 0:
        return 0.5
    return float((0 * z[0] + 1 * z[1] + 2 * z[2] + 3 * z[3]) / (3.0 * tot))


def eval_metrics(name: str, y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    return {
        "Model": name,
        "MAE": round(float(mean_absolute_error(y_true, y_pred)), 4),
        "RMSE": round(float(np.sqrt(mean_squared_error(y_true, y_pred))), 4),
        "R2": round(float(r2_score(y_true, y_pred)), 4),
        "Corr_r": round(float(np.corrcoef(y_true, y_pred)[0, 1]), 4),
    }


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))
    fields = meta["row_fields"]
    tog_i = fields.index("tog")
    disp_i = fields.index("disp")

    # Discover which seasons actually have zones_match_{yr}.json
    zone_years = sorted(
        int(p.stem.replace("zones_match_", ""))
        for p in WEB_DIR.glob("zones_match_*.json")
        if p.stem.replace("zones_match_", "").isdigit()
    )
    if not zone_years:
        print("No zones_match_*.json files found in afl/data/web/.")
        return

    first_yr = zone_years[0]
    seasons = [y for y in meta["seasons"] if y >= first_yr]
    print(f"Zone coverage seasons: {seasons[0]}–{seasons[-1]} ({len(seasons)} seasons)")

    # =========================================================================
    # PASS 1: Chronological Elo + Rest + Load Zone Lookup
    # =========================================================================
    elo = defaultdict(lambda: 1500.0)
    match_ctx: dict[tuple[int, int], dict] = {}
    zones_by_year: dict[int, dict] = {}
    match_order_list: list[tuple[int, int, str, int, int]] = []  # (yr, m_idx, date, ht, at)

    for yr in seasons:
        matches_path = WEB_DIR / f"matches_{yr}.json"
        z_path = WEB_DIR / f"zones_match_{yr}.json"
        if not matches_path.exists() or not z_path.exists():
            continue
        matches = json.loads(matches_path.read_text(encoding="utf-8"))
        zones_by_year[yr] = json.loads(z_path.read_text(encoding="utf-8"))

        if yr > first_yr:
            for t in list(elo.keys()):
                elo[t] = 0.80 * elo[t] + 0.20 * 1500.0

        last_team_date: dict[int, date] = {}
        indexed = sorted(enumerate(matches), key=lambda x: (x[1][1], x[0]))

        for m_idx, m in indexed:
            dt = date.fromisoformat(m[1])
            mid = m[0]
            v_idx, ht, at = m[4], m[5], m[6]
            hs, aws = m[9], m[12]

            h_rest = (dt - last_team_date[ht]).days if ht in last_team_date else None
            a_rest = (dt - last_team_date[at]).days if at in last_team_date else None
            last_team_date[ht] = dt
            last_team_date[at] = dt

            ht_name = meta["teams"][ht] if ht >= 0 else ""
            at_name = meta["teams"][at] if at >= 0 else ""
            v_name = meta["venues"][v_idx] if v_idx >= 0 else ""
            v_st = get_venue_state(v_name)
            h_in = (TEAM_STATE.get(ht_name) == v_st) and (v_st != "UNKNOWN")
            a_in = (TEAM_STATE.get(at_name) == v_st) and (v_st != "UNKNOWN")

            hga = 35.0 if (h_in and not a_in) else (0.0 if (not h_in and a_in) else 15.0)
            h_elo, a_elo = elo[ht], elo[at]
            exp_h = 1.0 / (1.0 + 10.0 ** ((a_elo - (h_elo + hga)) / 400.0))

            match_ctx[(yr, m_idx)] = {
                "mid": mid,
                "exp_home_wp": exp_h,
                "h_rest": h_rest,
                "a_rest": a_rest,
                "ht": ht,
                "at": at,
            }
            match_order_list.append((yr, m_idx, m[1], ht, at))

            if hs is not None and aws is not None:
                margin = float(hs - aws)
                act_h = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
                mov = math.log(abs(margin) + 1.0) * (2.2 / ((abs(h_elo - a_elo) * 0.002) + 2.2))
                k = 24.0 * max(0.6, min(2.5, mov))
                delta = k * (act_h - exp_h)
                elo[ht] += delta
                elo[at] -= delta

    # =========================================================================
    # PASS 2: Build Pre-Game Player Rolling Stats & Zone Profiles
    # =========================================================================
    rows_by_match: dict[tuple[int, int], list[dict]] = defaultdict(list)
    all_raw = []

    for yr in sorted(zones_by_year.keys()):
        stats = json.loads((WEB_DIR / f"stats_{yr}.json").read_text(encoding="utf-8"))
        z_yr = zones_by_year[yr]
        for r in stats:
            tog = r[tog_i]
            disp = r[disp_i]
            if tog is None or tog <= 0 or disp is None:
                continue
            m_idx = r[1]
            ctx = match_ctx.get((yr, m_idx))
            if not ctx:
                continue
            pid = players[r[0]][0]
            z_entry = (z_yr.get(ctx["mid"]) or {}).get(pid)
            if not z_entry:
                continue
            z_vec = np.array([z_entry[0], z_entry[1], z_entry[2], z_entry[3]], dtype=float)
            all_raw.append((yr, r[2], m_idx, r[0], int(r[3]), int(r[4]), int(r[6]), float(disp), float(tog), z_vec))

    all_raw.sort(key=lambda x: (x[1], x[2], x[3]))

    p_disp_hist: dict[int, deque[float]] = defaultdict(lambda: deque(maxlen=15))
    p_zone_hist: dict[int, deque[np.ndarray]] = defaultdict(lambda: deque(maxlen=15))

    for yr, d_str, m_idx, p_idx, t_idx, o_idx, is_home, disp, tog, z_vec in all_raw:
        dh = p_disp_hist[p_idx]
        zh = p_zone_hist[p_idx]

        if len(dh) >= 5:
            ctx = match_ctx[(yr, m_idx)]
            d_list = list(dh)
            z_sum = np.sum(list(zh), axis=0)
            z_tot = float(np.sum(z_sum))

            if z_tot > 0:
                roll5 = float(np.mean(d_list[-5:]))
                roll15 = float(np.mean(d_list))
                z_shares = z_sum / z_tot
                roll_fpos = calc_fpos(z_sum)

                t_rest = ctx["h_rest"] if is_home == 1 else ctx["a_rest"]
                if t_rest is None or t_rest > 17:
                    rest_days, is_bye = 7.0, 0
                elif 11 <= t_rest <= 17:
                    rest_days, is_bye = 7.0, 1
                else:
                    rest_days, is_bye = float(max(5, min(10, t_rest))), 0

                exp_wp = ctx["exp_home_wp"] if is_home == 1 else (1.0 - ctx["exp_home_wp"])

                rows_by_match[(yr, m_idx)].append({
                    "season": yr,
                    "date": d_str,
                    "m_idx": m_idx,
                    "p_idx": p_idx,
                    "name": players[p_idx][1],
                    "listed_pos": players[p_idx][2] or "UNKNOWN",
                    "t_idx": t_idx,
                    "o_idx": o_idx,
                    "is_home": is_home,
                    "rest_centered": rest_days - 7.0,
                    "is_bye": is_bye,
                    "exp_wp_centered": exp_wp - 0.50,
                    "roll15": roll15,
                    "roll5": roll5,
                    "roll_fpos": roll_fpos,
                    "z_shares": z_shares,
                    "exp_z": roll15 * z_shares,
                    "disp": disp,
                    "z_actual": z_vec,
                })

        dh.append(disp)
        zh.append(z_vec)

    # Determine 5 Role Quintile Cutoffs STRICTLY from Training Years (<= TRAIN_END_YEAR, roll15 >= 15)
    train_fpos = [
        rec["roll_fpos"]
        for m_rows in rows_by_match.values()
        for rec in m_rows
        if first_yr < rec["season"] <= TRAIN_END_YEAR and rec["roll15"] >= 15.0
    ]
    q_cuts = np.quantile(train_fpos, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    q_cuts[0] = -0.01
    q_cuts[-1] = 1.01
    role_labels = [
        f"R1_Def ({q_cuts[0]:.2f}-{q_cuts[1]:.2f})",
        f"R2_Reb ({q_cuts[1]:.2f}-{q_cuts[2]:.2f})",
        f"R3_Mid ({q_cuts[2]:.2f}-{q_cuts[3]:.2f})",
        f"R4_HFl ({q_cuts[3]:.2f}-{q_cuts[4]:.2f})",
        f"R5_Fwd ({q_cuts[4]:.2f}-{q_cuts[5]:.2f})",
    ]
    print(f"\nTrain-only fpos quintile cutoffs (roll15 >= 15): {[round(float(x), 3) for x in q_cuts[1:-1]]}")

    def assign_role(fp: float) -> int:
        for i in range(5):
            if fp < q_cuts[i + 1]:
                return i
        return 4

    # =========================================================================
    # PASS 3: Walk Chronologically Match-by-Match to Compute Rolling Opp DVP
    # =========================================================================
    # Track per-opponent rolling last OPP_WINDOW_MATCHES matches:
    # - role_hist[o_idx]: deque of (diff_sum[5], count[5])
    # - zone_hist[o_idx]: deque of (actual_z[4], exp_z[4], raw_team_z[4], n_games_team=1)
    # - lg_zone_hist: deque of raw_team_z[4] across all teams (last 180 team-games)
    opp_role_hist: dict[int, deque] = defaultdict(lambda: deque(maxlen=OPP_WINDOW_MATCHES))
    opp_zone_hist: dict[int, deque] = defaultdict(lambda: deque(maxlen=OPP_WINDOW_MATCHES))
    lg_zone_hist: deque[np.ndarray] = deque(maxlen=180)

    final_records = []
    match_order_list.sort(key=lambda x: (x[2], x[1]))

    for yr, m_idx, d_str, ht, at in match_order_list:
        m_rows = rows_by_match.get((yr, m_idx))
        if not m_rows:
            continue

        # Compute league-average team 4-zone totals from prior matches
        if len(lg_zone_hist) >= 20:
            lg_z_avg = np.mean(list(lg_zone_hist), axis=0)
        else:
            lg_z_avg = np.array([75.0, 105.0, 105.0, 65.0], dtype=float)

        # Accumulators to update opponent histories AFTER all players in this match are scored
        match_role_upd: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        match_zone_upd: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

        for rec in m_rows:
            r_idx = assign_role(rec["roll_fpos"])
            rec["role_q"] = r_idx
            rec["role_label"] = role_labels[r_idx]
            o_idx = rec["o_idx"]

            # 1) Flat Overall Opp DVP + Role Quintile DVP (from prior matches vs o_idx)
            r_hist = opp_role_hist[o_idx]
            if r_hist:
                tot_diff_all = sum(float(np.sum(x[0])) for x in r_hist)
                tot_n_all = sum(int(np.sum(x[1])) for x in r_hist)
                tot_diff_r = sum(float(x[0][r_idx]) for x in r_hist)
                tot_n_r = sum(int(x[1][r_idx]) for x in r_hist)
            else:
                tot_diff_all = tot_n_all = 0.0
                tot_diff_r = tot_n_r = 0.0

            # Shrinkage toward 0: +100 player-games for overall, +25 for specific role quintile
            rec["dvp_flat"] = tot_diff_all / (tot_n_all + 100.0)
            rec["dvp_fpos5"] = tot_diff_r / (tot_n_r + 25.0)

            # 2) Zone-Concession DVP (4 zones: D50, DM, AM, A50)
            z_hist = opp_zone_hist[o_idx]
            if z_hist:
                sum_act_z = np.sum([x[0] for x in z_hist], axis=0)
                sum_exp_z = np.sum([x[1] for x in z_hist], axis=0)
                avg_raw_z = np.mean([x[2] for x in z_hist], axis=0)
                n_opp_m = len(z_hist)
            else:
                sum_act_z = np.zeros(4)
                sum_exp_z = np.zeros(4)
                avg_raw_z = lg_z_avg.copy()
                n_opp_m = 0

            # 2a) Baseline-Adjusted Zone Multiplier (shrunk with prior_exp = 400 disposals per zone)
            prior_exp = 400.0
            opp_z_adj_rel = ((sum_act_z + prior_exp) / (sum_exp_z + prior_exp)) - 1.0

            # 2b) Raw League-Avg Zone Multiplier (shrunk with prior_m = 5 matches)
            prior_m = 5.0
            opp_z_raw_rel = (((avg_raw_z * n_opp_m) + (lg_z_avg * prior_m)) / (n_opp_m + prior_m)) / lg_z_avg - 1.0

            # Expected disposal delta for this player = sum(player_exp_z * opp_zone_rel)
            rec["dvp_zone_adj"] = float(np.dot(rec["exp_z"], opp_z_adj_rel))
            rec["dvp_zone_raw"] = float(np.dot(rec["exp_z"], opp_z_raw_rel))
            rec["opp_adj_d50"] = float(opp_z_adj_rel[0])
            rec["opp_adj_dm"] = float(opp_z_adj_rel[1])
            rec["opp_adj_am"] = float(opp_z_adj_rel[2])
            rec["opp_adj_a50"] = float(opp_z_adj_rel[3])

            final_records.append(rec)

            # Accumulate match contributions for post-match update
            if o_idx not in match_role_upd:
                match_role_upd[o_idx] = (np.zeros(5), np.zeros(5, dtype=int))
                match_zone_upd[o_idx] = (np.zeros(4), np.zeros(4), np.zeros(4))

            # Use all players >= 5 prior games to measure opponent's defensive environment cleanly
            d_arr, c_arr = match_role_upd[o_idx]
            d_arr[r_idx] += (rec["disp"] - rec["roll15"])
            c_arr[r_idx] += 1

            az, ez, rz = match_zone_upd[o_idx]
            az += rec["z_actual"]
            ez += rec["exp_z"]
            rz += rec["z_actual"]

        # Update opponent histories AFTER the match
        for o_idx, (d_arr, c_arr) in match_role_upd.items():
            opp_role_hist[o_idx].append((d_arr, c_arr))
        for o_idx, (az, ez, rz) in match_zone_upd.items():
            opp_zone_hist[o_idx].append((az, ez, rz))
            lg_zone_hist.append(rz)

    df = pd.DataFrame(final_records)
    df["disp_resid"] = df["disp"] - df["roll15"]

    # Focus on relevant players: roll15 >= 15
    rel_df = df[(df["season"] > first_yr) & (df["roll15"] >= 15.0)].copy()

    # Sanity check: what positions fall into each fpos quintile?
    print("\n=== SANITY CHECK: 5 FIELD POSITION QUINTILES (roll15 >= 15) ===")
    role_summary = (
        rel_df.groupby("role_label")
        .agg(
            N=("disp", "count"),
            Avg_FPos=("roll_fpos", "mean"),
            Avg_Roll15=("roll15", "mean"),
            Avg_Disp=("disp", "mean"),
            Top_Pos=("listed_pos", lambda s: s.value_counts().index[0]),
        )
        .reset_index()
    )
    print(role_summary.round(2).to_string(index=False))

    # =========================================================================
    # TEST 1: CORRELATIONS WITH (ACTUAL - ROLL15) IN OUT-OF-SAMPLE (2024-2026)
    # =========================================================================
    train_df = rel_df[rel_df["season"] <= TRAIN_END_YEAR].copy()
    test_df = rel_df[rel_df["season"] > TRAIN_END_YEAR].copy()

    print(f"\nRelevant Players Sample (roll15 >= 15): Train = {len(train_df):,} | Test OOS (2024–2026) = {len(test_df):,}")

    print("\n=== SIGNAL CORRELATION vs (Actual - Roll15) IN TEST SET (2024–2026) ===")
    for col, desc in [
        ("dvp_flat", "Flat Opp DVP (All players combined)"),
        ("dvp_fpos5", "Role-Quintile DVP (5 fpos buckets)"),
        ("dvp_zone_raw", "Zone DVP Raw (vs League Avg 4-zone totals)"),
        ("dvp_zone_adj", "Zone DVP Adj (vs Opp players' expected 4-zones)"),
        ("roll_fpos", "Player's own Field Pos Index"),
    ]:
        r_val, p_val = pearsonr(test_df[col], test_df["disp_resid"])
        print(f"  {desc:<46}: r = {r_val:+.4f} (p = {p_val:.2e})")

    # =========================================================================
    # TEST 2: MODEL BAKE-OFF ON RELEVANT PLAYERS (roll15 >= 15, OOS 2024-2026)
    # =========================================================================
    base_feats = ["roll15", "roll5", "is_home", "rest_centered", "is_bye", "exp_wp_centered"]
    y_tr = train_df["disp"].to_numpy()
    y_te = test_df["disp"].to_numpy()

    bakeoff = [
        eval_metrics("0. Naive Roll 15", y_te, test_df["roll15"].to_numpy()),
    ]

    variants = [
        ("1. Primitive 5-Feat Baseline", base_feats),
        ("2. + Flat Opp DVP", base_feats + ["dvp_flat"]),
        ("3. + Role-Quintile DVP (fpos5)", base_feats + ["dvp_fpos5"]),
        ("4. + Zone DVP Raw (D50/DM/AM/A50)", base_feats + ["dvp_zone_raw"]),
        ("5. + Zone DVP Baseline-Adj", base_feats + ["dvp_zone_adj"]),
        ("6. + Role DVP + Zone DVP Adj", base_feats + ["dvp_fpos5", "dvp_zone_adj"]),
    ]

    fitted_models = {}
    for label, cols in variants:
        m = Ridge(alpha=10.0).fit(train_df[cols], y_tr)
        pred = m.predict(test_df[cols])
        bakeoff.append(eval_metrics(label, y_te, pred))
        fitted_models[label] = (m, cols)

    print("\n=== OUT-OF-SAMPLE BAKE-OFF (2024–2026, roll15 >= 15) ===")
    print(pd.DataFrame(bakeoff).to_string(index=False))

    # Show coefficients of the Combined model (6)
    m_comb, c_comb = fitted_models["6. + Role DVP + Zone DVP Adj"]
    print("\n=== COMBINED MODEL COEFFICIENTS ===")
    print(f"  intercept        : {m_comb.intercept_:+.4f}")
    for c, w in zip(c_comb, m_comb.coef_):
        print(f"  {c:<18}: {w:+.4f}")

    # =========================================================================
    # TEST 3: LATEST SNAPSHOT OF OPPONENT ZONE & ROLE DVP PROFILES (END OF TEST)
    # =========================================================================
    print("\n=== CURRENT OPPONENT 4-ZONE DVP (% Allowed vs Expected, Last 20 Matches) ===")
    zone_snap = []
    for o_idx, z_hist in opp_zone_hist.items():
        if len(z_hist) < 5:
            continue
        sum_act = np.sum([x[0] for x in z_hist], axis=0)
        sum_exp = np.sum([x[1] for x in z_hist], axis=0)
        rel = ((sum_act + 400.0) / (sum_exp + 400.0) - 1.0) * 100.0

        r_hist = opp_role_hist[o_idx]
        r_vals = []
        for q in range(5):
            sd = sum(float(x[0][q]) for x in r_hist)
            sn = sum(int(x[1][q]) for x in r_hist)
            r_vals.append(sd / (sn + 25.0))

        zone_snap.append({
            "Opponent": meta["teams"][o_idx],
            "D50%": round(float(rel[0]), 1),
            "DM%": round(float(rel[1]), 1),
            "AM%": round(float(rel[2]), 1),
            "A50%": round(float(rel[3]), 1),
            "R1_Def": round(r_vals[0], 2),
            "R2_Reb": round(r_vals[1], 2),
            "R3_Mid": round(r_vals[2], 2),
            "R4_HFl": round(r_vals[3], 2),
            "R5_Fwd": round(r_vals[4], 2),
        })

    snap_df = pd.DataFrame(zone_snap).sort_values("D50%", ascending=False)
    print(snap_df.to_string(index=False))


if __name__ == "__main__":
    main()