from __future__ import annotations

import json
import math
from collections import Counter, defaultdict, deque
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from tqdm import tqdm

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"
PROJ_DATA_DIR = Path(__file__).resolve().parent / "data"
CACHE_PATH = PROJ_DATA_DIR / "pbp_inout_matches.parquet"

START_YEAR = 2017
TRAIN_END_YEAR = 2023  # Burn-in: 2017 | Train: 2018–2023 | Test OOS: 2024–2026
OPP_WINDOW_MATCHES = 20

RECEIPT_TAGS = {"mark", "uncontestedPossession", "contestedPossession", "groundBallGet", "possGain", "interceptMark"}
IN_KEYS = ["hb_rec", "kick_mark", "kick_rec", "clearance", "loose_gbg", "intercept_mark", "free_for", "kick_in"]
OUT_KEYS = ["kick_eff", "kick_ineff", "kick_to", "hb_eff", "hb_ineff", "hb_to"]

TEAM_ALIASES = {
    "GWS Giants": "GWS GIANTS",
    "Greater Western Sydney": "GWS GIANTS",
    "Gold Coast Suns": "Gold Coast SUNS",
    "Gold Coast": "Gold Coast SUNS",
    "Adelaide": "Adelaide Crows",
    "Geelong": "Geelong Cats",
    "Sydney": "Sydney Swans",
    "West Coast": "West Coast Eagles",
    "Footscray": "Western Bulldogs",
    "Kangaroos": "North Melbourne",
    "South Melbourne": "Sydney Swans",
    "Brisbane Bears": "Brisbane Lions",
}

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


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_ALIASES.get(s, s)


def short_name_key(full_name: str) -> str:
    parts = str(full_name or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0][0]}.{parts[-1]}".lower()
    return str(full_name or "").strip().lower()


def get_venue_state(venue_name: str) -> str:
    v = str(venue_name or "").strip().lower()
    for substr, st in VENUE_RULES:
        if substr in v:
            return st
    return "UNKNOWN"


def classify_source(prev_trx: dict | None, curr_trx: dict, curr_sq: int, next_window: list[dict]) -> str:
    stats = set(curr_trx.get("stats") or [])
    if "kickIn" in stats:
        return "kick_in"
    if "freeFor" in stats:
        return "free_for"
    if "interceptMark" in stats:
        return "intercept_mark"

    pid = curr_trx.get("playerId")
    q, sec = curr_trx["period"], curr_trx["periodSeconds"]
    if "centreClearance" in stats or "stoppageClearance" in stats:
        return "clearance"
    for nt in next_window:
        if nt.get("playerId") == pid and nt["period"] == q and (nt["periodSeconds"] - sec) <= 4:
            ns = set(nt.get("stats") or [])
            if "centreClearance" in ns or "stoppageClearance" in ns:
                return "clearance"

    if prev_trx and prev_trx["squadId"] == curr_sq and prev_trx["period"] == q and prev_trx.get("playerId") != pid:
        dt = sec - prev_trx["periodSeconds"]
        ps = set(prev_trx.get("stats") or [])
        if "handball" in ps and dt <= 5:
            return "hb_rec"
        if "kick" in ps and dt <= 8:
            return "kick_mark" if "mark" in stats else "kick_rec"

    if "groundBallGet" in stats or "possGain" in stats:
        return "loose_gbg"
    return "other"


def build_season_player_lookup(yr: int, meta: dict, web_players: list):
    stats = json.loads((WEB_DIR / f"stats_{yr}.json").read_text(encoding="utf-8"))
    tog_i = meta["row_fields"].index("tog")

    agg = defaultdict(lambda: {"p_idx": -1, "name": "", "team": "", "gp": 0})
    for r in stats:
        if not r[tog_i] or r[tog_i] <= 0:
            continue
        p_idx = r[0]
        p = web_players[p_idx]
        t_name = norm_team(meta["teams"][r[3]]) if r[3] >= 0 else ""
        d = agg[(p_idx, t_name)]
        d["p_idx"] = p_idx
        d["name"] = p[1]
        d["team"] = t_name
        d["gp"] += 1

    by_team_short: dict[tuple[str, str], int] = {}
    by_short_cands: dict[str, list[int]] = defaultdict(list)
    for d in sorted(agg.values(), key=lambda x: -x["gp"]):
        sk = short_name_key(d["name"])
        tk = (d["team"], sk)
        if tk not in by_team_short:
            by_team_short[tk] = d["p_idx"]
        by_short_cands[sk].append(d["p_idx"])

    by_short = {sk: cands[0] for sk, cands in by_short_cands.items() if len(set(cands)) == 1}
    return by_team_short, by_short


def build_or_load_pbp_cache(meta: dict, web_players: list) -> pd.DataFrame:
    PROJ_DATA_DIR.mkdir(parents=True, exist_ok=True)
    seasons = [y for y in meta["seasons"] if y >= START_YEAR]

    # Rebuild if cache doesn't exist or is missing latest season
    if CACHE_PATH.exists():
        cached = pd.read_parquet(CACHE_PATH)
        if int(cached["season"].max()) >= max(seasons):
            print(f"Loaded cached PBP IN/OUT match table: {len(cached):,} player-games ({CACHE_PATH.name})")
            return cached

    print("Extracting per-match PBP IN/OUT counts (2017–2026, cached for future runs)...")
    rows = []

    for yr in seasons:
        matches_path = WEB_DIR / f"matches_{yr}.json"
        stats_path = WEB_DIR / f"stats_{yr}.json"
        if not matches_path.exists() or not stats_path.exists():
            continue

        matches = json.loads(matches_path.read_text(encoding="utf-8"))
        by_team_short, by_short = build_season_player_lookup(yr, meta, web_players)

        for m_idx, m in tqdm(enumerate(matches), total=len(matches), desc=f"PBP {yr}", leave=False):
            vid = str(m[0]).replace("CD_M", "").strip()
            pbp_path = RAW_PBP_DIR / f"{vid}.json"
            if not pbp_path.exists():
                continue

            try:
                d = json.loads(pbp_path.read_text(encoding="utf-8"))
            except Exception:
                continue

            mi = d.get("matchInfo", {})
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            if h_sq is None or a_sq is None:
                continue

            pbp_to_pidx: dict[int, int] = {}
            for pl in (d.get("players") or []):
                pbp_pid = pl["playerId"]
                dname = (pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()).strip()
                t_norm = norm_team(pl.get("squadName", ""))
                sk = dname.lower()
                p_idx = by_team_short.get((t_norm, sk))
                if p_idx is None:
                    p_idx = by_short.get(sk)
                if p_idx is not None:
                    pbp_to_pidx[pbp_pid] = p_idx

            trxs = sorted(d.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))
            p_in: dict[int, Counter] = defaultdict(Counter)
            p_out: dict[int, Counter] = defaultdict(Counter)

            last_disp_idx = None
            for i, t in enumerate(trxs):
                sq = t.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                p_idx = pbp_to_pidx.get(t.get("playerId"))
                if p_idx is None:
                    continue
                st = set(t.get("stats") or [])

                if st & (RECEIPT_TAGS | {"kickIn", "freeFor"}):
                    prev_d = trxs[last_disp_idx] if last_disp_idx is not None else None
                    src = classify_source(prev_d, t, sq, trxs[i + 1 : i + 5])
                    p_in[p_idx][src] += 1

                if "kick" in st or "handball" in st:
                    is_k = "kick" in st
                    if "turnover" in st or "clanger" in st:
                        p_out[p_idx]["kick_to" if is_k else "hb_to"] += 1
                    elif "effectiveDisposal" in st:
                        p_out[p_idx]["kick_eff" if is_k else "hb_eff"] += 1
                    else:
                        p_out[p_idx]["kick_ineff" if is_k else "hb_ineff"] += 1
                    last_disp_idx = i

            all_pids = set(p_in.keys()) | set(p_out.keys())
            for p_idx in all_pids:
                rec = {"season": yr, "m_idx": m_idx, "p_idx": p_idx}
                for k in IN_KEYS:
                    rec[f"in_{k}"] = p_in[p_idx][k]
                for k in OUT_KEYS:
                    rec[f"out_{k}"] = p_out[p_idx][k]
                rows.append(rec)

    df = pd.DataFrame(rows)
    df.to_parquet(CACHE_PATH, index=False)
    print(f"Saved PBP IN/OUT cache -> {CACHE_PATH} ({len(df):,} rows)")
    return df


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

    seasons = [y for y in meta["seasons"] if y >= START_YEAR]
    pbp_df = build_or_load_pbp_cache(meta, players)

    # Index PBP IN/OUT lookup by (season, m_idx, p_idx)
    in_cols = [f"in_{k}" for k in IN_KEYS]
    out_cols = [f"out_{k}" for k in OUT_KEYS]
    pbp_lookup: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray]] = {}
    for row in pbp_df.itertuples(index=False):
        in_v = np.array([getattr(row, c) for c in in_cols], dtype=float)
        out_v = np.array([getattr(row, c) for c in out_cols], dtype=float)
        pbp_lookup[(int(row.season), int(row.m_idx), int(row.p_idx))] = (in_v, out_v)

    # =========================================================================
    # PASS 1: Chronological Pre-Game Elo + Rest + Load Zones
    # =========================================================================
    elo = defaultdict(lambda: 1500.0)
    match_ctx: dict[tuple[int, int], dict] = {}
    zones_by_year: dict[int, dict] = {}
    match_order_list: list[tuple[int, int, str]] = []

    for yr in seasons:
        matches_path = WEB_DIR / f"matches_{yr}.json"
        z_path = WEB_DIR / f"zones_match_{yr}.json"
        if not matches_path.exists() or not z_path.exists():
            continue
        matches = json.loads(matches_path.read_text(encoding="utf-8"))
        zones_by_year[yr] = json.loads(z_path.read_text(encoding="utf-8"))

        if yr > seasons[0]:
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

            match_ctx[(yr, m_idx)] = {"mid": mid, "exp_home_wp": exp_h, "h_rest": h_rest, "a_rest": a_rest}
            match_order_list.append((yr, m_idx, m[1]))

            if hs is not None and aws is not None:
                margin = float(hs - aws)
                act_h = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
                mov = math.log(abs(margin) + 1.0) * (2.2 / ((abs(h_elo - a_elo) * 0.002) + 2.2))
                k = 24.0 * max(0.6, min(2.5, mov))
                delta = k * (act_h - exp_h)
                elo[ht] += delta
                elo[at] -= delta

    # =========================================================================
    # PASS 2: Pre-Game Rolling Player Profiles (Disp, Zones, IN, OUT)
    # =========================================================================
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
            p_idx = r[0]
            pid = players[p_idx][0]
            z_entry = (z_yr.get(ctx["mid"]) or {}).get(pid)
            pbp_entry = pbp_lookup.get((yr, m_idx, p_idx))
            if not z_entry or not pbp_entry:
                continue
            z_vec = np.array([z_entry[0], z_entry[1], z_entry[2], z_entry[3]], dtype=float)
            in_vec, out_vec = pbp_entry
            all_raw.append((yr, r[2], m_idx, p_idx, int(r[4]), int(r[6]), float(disp), z_vec, in_vec, out_vec))

    all_raw.sort(key=lambda x: (x[1], x[2], x[3]))

    p_dh: dict[int, deque[float]] = defaultdict(lambda: deque(maxlen=15))
    p_zh: dict[int, deque[np.ndarray]] = defaultdict(lambda: deque(maxlen=15))
    p_ih: dict[int, deque[np.ndarray]] = defaultdict(lambda: deque(maxlen=15))
    p_oh: dict[int, deque[np.ndarray]] = defaultdict(lambda: deque(maxlen=15))

    rows_by_match: dict[tuple[int, int], list[dict]] = defaultdict(list)

    for yr, d_str, m_idx, p_idx, o_idx, is_home, disp, z_vec, in_vec, out_vec in all_raw:
        dh, zh, ih, oh = p_dh[p_idx], p_zh[p_idx], p_ih[p_idx], p_oh[p_idx]

        if len(dh) >= 5:
            z_sum = np.sum(list(zh), axis=0)
            in_sum = np.sum(list(ih), axis=0)
            out_sum = np.sum(list(oh), axis=0)
            if np.sum(z_sum) > 0 and np.sum(in_sum) > 0 and np.sum(out_sum) > 0:
                ctx = match_ctx[(yr, m_idx)]
                d_list = list(dh)
                roll5 = float(np.mean(d_list[-5:]))
                roll15 = float(np.mean(d_list))

                t_rest = ctx["h_rest"] if is_home == 1 else ctx["a_rest"]
                if t_rest is None or t_rest > 17:
                    rest_days, is_bye = 7.0, 0
                elif 11 <= t_rest <= 17:
                    rest_days, is_bye = 7.0, 1
                else:
                    rest_days, is_bye = float(max(5, min(10, t_rest))), 0

                exp_wp = ctx["exp_home_wp"] if is_home == 1 else (1.0 - ctx["exp_home_wp"])

                z_sh = z_sum / np.sum(z_sum)
                in_sh = in_sum / np.sum(in_sum)
                out_sh = out_sum / np.sum(out_sum)
                # 2-way Kick vs Handball share from OUT (0..2 = kicks, 3..5 = handballs)
                kh_sum = np.array([np.sum(out_sum[:3]), np.sum(out_sum[3:])], dtype=float)
                kh_sh = kh_sum / np.sum(kh_sum)

                rows_by_match[(yr, m_idx)].append({
                    "season": yr,
                    "date": d_str,
                    "p_idx": p_idx,
                    "o_idx": o_idx,
                    "is_home": is_home,
                    "rest_centered": rest_days - 7.0,
                    "is_bye": is_bye,
                    "exp_wp_centered": exp_wp - 0.50,
                    "roll15": roll15,
                    "roll5": roll5,
                    "exp_z": roll15 * z_sh,
                    "exp_in": roll15 * in_sh,
                    "exp_out": roll15 * out_sh,
                    "exp_kh": roll15 * kh_sh,
                    "disp": disp,
                    "act_z": z_vec,
                    "act_in": in_vec,
                    "act_out": out_vec,
                    "act_kh": np.array([np.sum(out_vec[:3]), np.sum(out_vec[3:])], dtype=float),
                })

        dh.append(disp)
        zh.append(z_vec)
        ih.append(in_vec)
        oh.append(out_vec)

    # =========================================================================
    # PASS 3: Chronological Rolling Opponent DVP (Zone, IN, OUT, K/HB)
    # =========================================================================
    opp_hist: dict[int, deque] = defaultdict(lambda: deque(maxlen=OPP_WINDOW_MATCHES))
    lg_z_hist: deque[np.ndarray] = deque(maxlen=180)
    lg_in_hist: deque[np.ndarray] = deque(maxlen=180)
    lg_out_hist: deque[np.ndarray] = deque(maxlen=180)
    lg_kh_hist: deque[np.ndarray] = deque(maxlen=180)

    final_records = []
    match_order_list.sort(key=lambda x: (x[2], x[1]))

    for yr, m_idx, d_str in match_order_list:
        m_rows = rows_by_match.get((yr, m_idx))
        if not m_rows:
            continue

        # League per-team-match averages for fair proportional 5-match priors
        lg_z = np.mean(list(lg_z_hist), axis=0) if len(lg_z_hist) >= 20 else np.array([75., 105., 105., 65.])
        lg_in = np.mean(list(lg_in_hist), axis=0) if len(lg_in_hist) >= 20 else np.full(len(IN_KEYS), 40.0)
        lg_out = np.mean(list(lg_out_hist), axis=0) if len(lg_out_hist) >= 20 else np.full(len(OUT_KEYS), 55.0)
        lg_kh = np.mean(list(lg_kh_hist), axis=0) if len(lg_kh_hist) >= 20 else np.array([190., 140.])

        prior_z = 5.0 * np.maximum(lg_z, 5.0)
        prior_in = 5.0 * np.maximum(lg_in, 5.0)
        prior_out = 5.0 * np.maximum(lg_out, 5.0)
        prior_kh = 5.0 * np.maximum(lg_kh, 5.0)

        # Track per-opponent match totals
        upd: dict[int, dict[str, np.ndarray]] = {}

        for rec in m_rows:
            o_idx = rec["o_idx"]
            oh = opp_hist[o_idx]
            if oh:
                az = np.sum([x["az"] for x in oh], axis=0)
                ez = np.sum([x["ez"] for x in oh], axis=0)
                ai = np.sum([x["ai"] for x in oh], axis=0)
                ei = np.sum([x["ei"] for x in oh], axis=0)
                ao = np.sum([x["ao"] for x in oh], axis=0)
                eo = np.sum([x["eo"] for x in oh], axis=0)
                ak = np.sum([x["ak"] for x in oh], axis=0)
                ek = np.sum([x["ek"] for x in oh], axis=0)
            else:
                az = ez = np.zeros(4)
                ai = ei = np.zeros(len(IN_KEYS))
                ao = eo = np.zeros(len(OUT_KEYS))
                ak = ek = np.zeros(2)

            rel_z = (az + prior_z) / (ez + prior_z) - 1.0
            rel_in = (ai + prior_in) / (ei + prior_in) - 1.0
            rel_out = (ao + prior_out) / (eo + prior_out) - 1.0
            rel_kh = (ak + prior_kh) / (ek + prior_kh) - 1.0

            rec["dvp_zone"] = float(np.dot(rec["exp_z"], rel_z))
            rec["dvp_in"] = float(np.dot(rec["exp_in"], rel_in))
            rec["dvp_out"] = float(np.dot(rec["exp_out"], rel_out))
            rec["dvp_kh"] = float(np.dot(rec["exp_kh"], rel_kh))

            # Also keep individual IN-component expected contributions for diagnostics
            for idx_k, k in enumerate(IN_KEYS):
                rec[f"c_in_{k}"] = float(rec["exp_in"][idx_k] * rel_in[idx_k])

            final_records.append(rec)

            if o_idx not in upd:
                upd[o_idx] = {
                    "az": np.zeros(4), "ez": np.zeros(4),
                    "ai": np.zeros(len(IN_KEYS)), "ei": np.zeros(len(IN_KEYS)),
                    "ao": np.zeros(len(OUT_KEYS)), "eo": np.zeros(len(OUT_KEYS)),
                    "ak": np.zeros(2), "ek": np.zeros(2),
                }
            u = upd[o_idx]
            u["az"] += rec["act_z"];   u["ez"] += rec["exp_z"]
            u["ai"] += rec["act_in"];  u["ei"] += rec["exp_in"]
            u["ao"] += rec["act_out"]; u["eo"] += rec["exp_out"]
            u["ak"] += rec["act_kh"];  u["ek"] += rec["exp_kh"]

        for o_idx, u in upd.items():
            opp_hist[o_idx].append(u)
            lg_z_hist.append(u["az"])
            lg_in_hist.append(u["ai"])
            lg_out_hist.append(u["ao"])
            lg_kh_hist.append(u["ak"])

    df = pd.DataFrame(final_records)
    df["disp_resid"] = df["disp"] - df["roll15"]
    rel_df = df[(df["season"] > START_YEAR) & (df["roll15"] >= 15.0)].copy()

    train_df = rel_df[rel_df["season"] <= TRAIN_END_YEAR].copy()
    test_df = rel_df[rel_df["season"] > TRAIN_END_YEAR].copy()

    print(f"\nRelevant Players Sample (2018–2026, roll15 >= 15): Train = {len(train_df):,} | Test OOS (2024–2026) = {len(test_df):,}")

    # =========================================================================
    # 1. CORRELATION CHECK vs (Actual - Roll15) IN TEST SET (2024-2026)
    # =========================================================================
    print("\n=== 1. DVP SIGNAL CORRELATIONS vs (Actual - Roll15) [OOS 2024–2026] ===")
    for col, desc in [
        ("dvp_zone", "4-Zone DVP (D50/DM/AM/A50)"),
        ("dvp_in", "8-Source IN DVP (hb_rec/km/kr/clr/gbg/int/ff/ki)"),
        ("dvp_out", "6-Outcome OUT DVP (k_eff/ineff/to + hb_eff/ineff/to)"),
        ("dvp_kh", "2-Way Kick vs Handball DVP"),
    ]:
        rv, pv = pearsonr(test_df[col], test_df["disp_resid"])
        print(f"  {desc:<54}: r = {rv:+.4f} (p = {pv:.2e})")

    print("\n  -- Individual IN-Source Component Correlations --")
    for k in IN_KEYS:
        rv, pv = pearsonr(test_df[f"c_in_{k}"], test_df["disp_resid"])
        print(f"    in_{k:<16}: r = {rv:+.4f} (p = {pv:.2e})")

    # =========================================================================
    # 2. OUT-OF-SAMPLE BAKE-OFF (2024–2026, roll15 >= 15)
    # =========================================================================
    base_feats = ["roll15", "roll5", "is_home", "rest_centered", "is_bye", "exp_wp_centered"]
    y_tr = train_df["disp"].to_numpy()
    y_te = test_df["disp"].to_numpy()

    bakeoff = [eval_metrics("0. Naive Roll 15", y_te, test_df["roll15"].to_numpy())]
    variants = [
        ("1. Primitive 5-Feat Baseline", base_feats),
        ("2. + 4-Zone DVP", base_feats + ["dvp_zone"]),
        ("3. + 8-Source IN DVP", base_feats + ["dvp_in"]),
        ("4. + 6-Outcome OUT DVP", base_feats + ["dvp_out"]),
        ("5. + 2-Way Kick/HB DVP", base_feats + ["dvp_kh"]),
        ("6. + Zone DVP + IN DVP", base_feats + ["dvp_zone", "dvp_in"]),
        ("7. + Zone + IN + OUT DVP", base_feats + ["dvp_zone", "dvp_in", "dvp_out"]),
    ]

    fitted = {}
    for label, cols in variants:
        m = Ridge(alpha=10.0).fit(train_df[cols], y_tr)
        pred = m.predict(test_df[cols])
        bakeoff.append(eval_metrics(label, y_te, pred))
        fitted[label] = (m, cols)

    print("\n=== 2. OUT-OF-SAMPLE BAKE-OFF (2024–2026, roll15 >= 15) ===")
    print(pd.DataFrame(bakeoff).to_string(index=False))

    m6, c6 = fitted["6. + Zone DVP + IN DVP"]
    print("\n=== MODEL 6 (Zone + IN DVP) COEFFICIENTS ===")
    print(f"  intercept        : {m6.intercept_:+.4f}")
    for c, w in zip(c6, m6.coef_):
        print(f"  {c:<18}: {w:+.4f}")

    # =========================================================================
    # 3. CURRENT OPPONENT IN-SOURCE DVP SNAPSHOT (LAST 20 MATCHES)
    # =========================================================================
    lg_in_final = np.mean(list(lg_in_hist), axis=0)
    prior_in_final = 5.0 * np.maximum(lg_in_final, 5.0)
    lg_kh_final = np.mean(list(lg_kh_hist), axis=0)
    prior_kh_final = 5.0 * np.maximum(lg_kh_final, 5.0)

    snap_rows = []
    for o_idx, oh in opp_hist.items():
        if len(oh) < 5:
            continue
        ai = np.sum([x["ai"] for x in oh], axis=0)
        ei = np.sum([x["ei"] for x in oh], axis=0)
        rel_in = ((ai + prior_in_final) / (ei + prior_in_final) - 1.0) * 100.0

        ak = np.sum([x["ak"] for x in oh], axis=0)
        ek = np.sum([x["ek"] for x in oh], axis=0)
        rel_kh = ((ak + prior_kh_final) / (ek + prior_kh_final) - 1.0) * 100.0

        snap_rows.append({
            "Opponent": meta["teams"][o_idx],
            "HB_Rec%": round(float(rel_in[0]), 1),
            "KickMk%": round(float(rel_in[1]), 1),
            "KickRec%": round(float(rel_in[2]), 1),
            "Clr%": round(float(rel_in[3]), 1),
            "LooseGBG%": round(float(rel_in[4]), 1),
            "IntMk%": round(float(rel_in[5]), 1),
            "KickIn%": round(float(rel_in[7]), 1),
            "Kicks%": round(float(rel_kh[0]), 1),
            "HBs%": round(float(rel_kh[1]), 1),
        })

    print("\n=== 3. CURRENT OPPONENT IN-SOURCE & K/HB DVP (% Allowed vs Expected, Last 20 Matches) ===")
    print(pd.DataFrame(snap_rows).sort_values("KickMk%", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()