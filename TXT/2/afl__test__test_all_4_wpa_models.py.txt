from __future__ import annotations

import json
import math
from collections import defaultdict, deque
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.stats import pearsonr, spearmanr
from sklearn.linear_model import Ridge
from tqdm import tqdm

AFL_DIR = Path("/home/kaiden/sports-analytics/afl")
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

TRAIN_YEARS = list(range(2019, 2025))  # 6 seasons (fast + huge sample, fits easily in 7GB RAM)
EVAL_YEAR = 2025
HORIZON_SECS = 45

EXCLUDED_TAGS = {"goal", "behind", "goalAssist", "scoreLaunch", "shotAtGoal"}
EVENT_TAGS = [
    "f50Mark", "f50Tackle", "contestedMark", "markOnLead", "interceptMark", "mark",
    "freeFor", "freeAgainst", "effectiveKick", "kick", "effectiveDisposal", "disposal",
    "handball", "runningBounce", "centreClearance", "stoppageClearance",
    "contestedPossession", "uncontestedPossession", "groundBallGet", "possGain",
    "hitoutToAdvantage", "hitout", "tackle", "onePercenter", "spoil",
    "rebound50", "kickIn", "turnover", "clanger",
]
TAG_TO_IDX = {t: i for i, t in enumerate(EVENT_TAGS)}
N_TAGS = len(EVENT_TAGS)

POSS_OWN_TAGS = {
    "disposal", "kick", "handball", "mark",
    "contestedPossession", "uncontestedPossession",
    "groundBallGet", "possGain", "kickIn",
}
FWD50_TAGS = {"f50Mark", "f50Tackle", "shotAtGoal"}
DEF50_TAGS = {"rebound50", "kickIn"}
STOPPAGE_TAGS = {"hitout", "hitoutToAdvantage"}


def eval_wp_formula(wp_cfg: dict, margin: float, est_rem: float, frac_rem: float, last_scorer: int, mom5: float, mom10: float, tot_pts: float, is_2020: bool) -> float:
    c = wp_cfg["coefficients"]
    intercept = wp_cfg["intercept"]
    margin_scaled = margin / math.sqrt(est_rem + 60.0)
    z = (
        intercept
        + c.get("margin_scaled", 5.738872) * margin_scaled
        + c.get("margin", -0.017096) * margin
        + c.get("frac_remaining", -0.222547) * frac_rem
        + c.get("last_scorer", 0.037947) * last_scorer
        + c.get("momentum_5m", -0.000698) * mom5
        + c.get("momentum_10m", 0.003285) * mom10
        + c.get("total_pts", -0.000423) * tot_pts
        + c.get("is_2020", 0.008227) * (1 if is_2020 else 0)
    )
    return 1.0 / (1.0 + math.exp(-z))


def build_match_timelines(worm: dict, wp_cfg: dict, yr: int):
    is_2020 = (yr == 2020)
    exp_q = 1460.0 if is_2020 else 1830.0
    exp_match = 4.0 * exp_q
    q_secs = worm.get("q_secs") or [exp_q] * 4
    evs = sorted(worm.get("ev") or [], key=lambda x: (x[0] or 0, x[1] or 0))

    by_q = defaultdict(list)
    for e in evs:
        if e[0] is not None and e[1] is not None and e[5] is not None and e[6] is not None:
            by_q[int(e[0])].append((int(e[1]), int(e[5]), int(e[6]), int(e[3] or 0), int(e[2] or 0)))

    q_arrays = {}
    prev_h = prev_a = 0
    for q in range(1, len(q_secs) + 1):
        q_dur = int(q_secs[q - 1] or exp_q)
        pts = [(0, prev_h, prev_a)]
        for sec, hs, aws, _, _ in by_q.get(q, []):
            pts.append((sec, hs, aws))
        t_arr = np.array([p[0] for p in pts], dtype=np.int32)
        h_arr = np.array([p[1] for p in pts], dtype=np.int32)
        a_arr = np.array([p[2] for p in pts], dtype=np.int32)
        q_arrays[q] = (t_arr, h_arr, a_arr, q_dur)
        prev_h, prev_a = pts[-1][1], pts[-1][2]

    def score_at(q: int, sec: int):
        if q not in q_arrays:
            return None
        t_arr, h_arr, a_arr, q_dur = q_arrays[q]
        idx = max(0, min(np.searchsorted(t_arr, sec, side="right") - 1, len(t_arr) - 1))
        return int(h_arr[idx]), int(a_arr[idx]), q_dur

    def wp_home_at(q: int, sec: int) -> float:
        s = score_at(q, sec)
        if not s:
            return 0.5
        hs, aws, q_dur = s
        est_rem = max((q_dur - sec) + (4 - q) * exp_q, 1.0)
        frac_rem = min(est_rem / exp_match, 1.0)
        return eval_wp_formula(wp_cfg, hs - aws, est_rem, frac_rem, 0, 0.0, 0.0, hs + aws, is_2020)

    return score_at, wp_home_at


def classify_atomic_touch(stats: set[str]) -> str:
    """Collapses stacked tags at the exact same (player, second) into 1 mutually exclusive class."""
    if "f50Mark" in stats: return "F50_MARK"
    if "f50Tackle" in stats: return "F50_TACKLE"
    if "freeAgainst" in stats: return "FREE_AGAINST"
    if "turnover" in stats or "clanger" in stats: return "TURNOVER_CLANGER"
    if "interceptMark" in stats: return "INTERCEPT_MARK"
    if "contestedMark" in stats: return "CONTESTED_MARK"
    if "markOnLead" in stats: return "MARK_ON_LEAD"
    if "centreClearance" in stats: return "CENTRE_CLEARANCE"
    if "stoppageClearance" in stats: return "STOPPAGE_CLEARANCE"
    if "freeFor" in stats: return "FREE_FOR"
    if "rebound50" in stats: return "REBOUND_50"
    if "spoil" in stats: return "SPOIL"
    if "tackle" in stats: return "TACKLE"
    if "hitoutToAdvantage" in stats: return "HITOUT_TO_ADV"
    if "hitout" in stats: return "HITOUT_OTHER"
    if "runningBounce" in stats: return "RUNNING_BOUNCE"
    if "kickIn" in stats: return "KICK_IN"
    if "mark" in stats: return "MARK_UNCONTESTED"
    if "effectiveKick" in stats: return "EFFECTIVE_KICK"
    if "kick" in stats: return "INEFF_KICK"
    if "handball" in stats and "effectiveDisposal" in stats: return "EFFECTIVE_HB"
    if "handball" in stats: return "INEFF_HB"
    if "possGain" in stats: return "POSS_GAIN"
    if "groundBallGet" in stats: return "GBG"
    if "contestedPossession" in stats: return "CONTESTED_POSS"
    if "uncontestedPossession" in stats: return "UNCONTESTED_POSS"
    return "OTHER"


def load_2025_ground_truth(meta: dict, web_players: list) -> pd.DataFrame:
    """Loads official AFL Player Ratings ('rat') & position from stats_2025.json."""
    stats = json.loads((WEB_DIR / f"stats_{EVAL_YEAR}.json").read_text())
    fields = meta["row_fields"]
    rat_i = fields.index("rat")
    af_i = fields.index("af")
    tog_i = fields.index("tog")

    acc = defaultdict(lambda: {"name": "", "pos": "", "gp": 0, "rat_sum": 0.0, "af_sum": 0.0})
    for r in stats:
        if not r[tog_i] or r[tog_i] <= 0:
            continue
        p = web_players[r[0]]
        key = p[1].strip().lower()
        acc[key]["name"] = p[1]
        acc[key]["pos"] = p[2] or "UNKNOWN"
        acc[key]["gp"] += 1
        acc[key]["rat_sum"] += float(r[rat_i] or 0.0)
        acc[key]["af_sum"] += float(r[af_i] or 0.0)
    return pd.DataFrame([v for v in acc.values()])


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text())
    wp_cfg = json.loads((WEB_DIR / "wp_formula.json").read_text())
    web_players = json.loads((WEB_DIR / "players.json").read_text())

    # Map normalized "first_initial.surname" + team -> position from 2025 stats_2025.json
    gt_2025 = load_2025_ground_truth(meta, web_players)
    pos_lookup = {}
    name_lookup = {}
    for row in gt_2025.itertuples():
        parts = row.name.strip().split()
        if len(parts) >= 2:
            short = f"{parts[0][0]}.{parts[-1]}".lower()
            # Store list in case of same initial+surname collision (resolved later by team/games if needed)
            pos_lookup.setdefault(short, row.pos)
            name_lookup.setdefault(short, []).append(row.name)

    # =========================================================================
    # PASS 1: BUILD TRAINING MATRICES FOR MODEL 1 (RIDGE) & MODEL 2 (ATOMIC)
    # =========================================================================
    print(f"Pass 1: Building Model 1 (Simultaneous Ridge) & Model 2 (Atomic Touch EPV) on {TRAIN_YEARS[0]}–{TRAIN_YEARS[-1]}...")

    # Sparse matrix accumulators for Model 1 (features: 29 tags + 6 context + 1 opp_f50_60s = 36 cols)
    # Use float32 dense chunked X^T X and X^T y! Tiny RAM (36x36 matrix = 10 KB!)
    N_FEATS = N_TAGS + 6
    xtx = np.zeros((N_FEATS, N_FEATS), dtype=np.float64)
    xty = np.zeros(N_FEATS, dtype=np.float64)
    n_train_rows = 0

    # Atomic touch state -> (sum, count) for Model 2
    atomic_state_sum = defaultdict(float)
    atomic_state_cnt = defaultdict(int)
    atomic_obs = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))

    def process_match_for_training(pbp: dict, worm: dict, yr: int):
        nonlocal xtx, xty, n_train_rows
        mi = pbp.get("matchInfo", {})
        h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
        if h_sq is None or a_sq is None:
            return
        score_at, _ = build_match_timelines(worm, wp_cfg, yr)
        trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

        # Collapse tags happening at the EXACT same (q, sec, sq, playerId) into 1 atomic touch!
        collapsed = []
        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq):
                continue
            q, sec, pid = trx.get("period"), trx.get("periodSeconds"), trx.get("playerId")
            if q is None or sec is None or pid is None:
                continue
            q, sec = int(q), int(sec)
            stats = set(trx.get("stats") or [])
            if not stats:
                continue
            if collapsed and collapsed[-1]["q"] == q and collapsed[-1]["sec"] == sec and collapsed[-1]["sq"] == sq and collapsed[-1]["pid"] == pid:
                collapsed[-1]["stats"].update(stats)
            else:
                collapsed.append({"q": q, "sec": sec, "sq": sq, "pid": pid, "stats": set(stats)})

        batch_X = []
        batch_y = []

        prev_q = None
        prev_t = -999
        last_poss_sq = None
        last_zone_sq = None
        last_zone_t = -999
        recent_f50 = deque()  # (t, sq)

        for row in collapsed:
            q, sec, sq, stats = row["q"], row["sec"], row["sq"], row["stats"]
            if prev_q != q:
                last_poss_sq = last_zone_sq = None
                last_zone_t = prev_t = -999
                recent_f50.clear()
            prev_q = q

            while recent_f50 and recent_f50[0][0] < sec - 60:
                recent_f50.popleft()

            # Prior context
            if last_poss_sq is None or (sec - prev_t > 8):
                poss_ctx = 0  # NEUTRAL
            elif last_poss_sq == sq:
                poss_ctx = 1  # OWN
            else:
                poss_ctx = -1 # OPP

            if last_zone_sq is None or (sec - last_zone_t > 18):
                zone_ctx = 0  # MID
            elif last_zone_sq == sq:
                zone_ctx = 1  # F50
            else:
                zone_ctx = -1 # D50

            own_f50_60 = sum(1 for _, zsq in recent_f50 if zsq == sq)
            opp_f50_60 = sum(1 for _, zsq in recent_f50 if zsq != sq)

            s_now = score_at(q, max(0, sec - 1))
            if s_now:
                h0, a0, q_dur = s_now
                s_fut = score_at(q, min(q_dur + 1, sec + HORIZON_SECS))
                if s_fut:
                    h1, a1, _ = s_fut
                    is_home = (sq == h_sq)
                    net_pts = ((h1 - h0) - (a1 - a0)) if is_home else ((a1 - a0) - (h1 - h0))

                    # Update Model 1 Ridge batch
                    fv = np.zeros(N_FEATS, dtype=np.float64)
                    has_tag = False
                    for s in stats:
                        if s in TAG_TO_IDX:
                            fv[TAG_TO_IDX[s]] = 1.0
                            has_tag = True
                    if has_tag:
                        fv[N_TAGS + 0] = 1.0 if poss_ctx == 1 else 0.0
                        fv[N_TAGS + 1] = 1.0 if poss_ctx == -1 else 0.0
                        fv[N_TAGS + 2] = 1.0 if zone_ctx == 1 else 0.0
                        fv[N_TAGS + 3] = 1.0 if zone_ctx == -1 else 0.0
                        fv[N_TAGS + 4] = own_f50_60 - opp_f50_60
                        fv[N_TAGS + 5] = 1.0  # intercept
                        batch_X.append(fv)
                        batch_y.append(net_pts)

                    # Update Model 2 Atomic Touch EPV
                    if not (stats & {"goal", "behind", "goalAssist", "scoreLaunch", "shotAtGoal"}):
                        ac = classify_atomic_touch(stats)
                        st = (poss_ctx, zone_ctx)
                        atomic_state_sum[st] += net_pts
                        atomic_state_cnt[st] += 1
                        atomic_obs[ac][st][0] += net_pts
                        atomic_obs[ac][st][1] += 1

            # Update context AFTER
            if stats & POSS_OWN_TAGS:
                last_poss_sq = sq
                prev_t = sec
            if stats & STOPPAGE_TAGS:
                last_poss_sq = None
            if stats & FWD50_TAGS:
                last_zone_sq = sq
                last_zone_t = sec
                recent_f50.append((sec, sq))
            elif stats & DEF50_TAGS:
                last_zone_sq = (a_sq if sq == h_sq else h_sq)
                last_zone_t = sec
            elif stats & {"goal", "behind"}:
                last_poss_sq = last_zone_sq = None
                recent_f50.clear()

        if batch_X:
            Xm = np.vstack(batch_X)
            yv = np.array(batch_y, dtype=np.float64)
            xtx += Xm.T @ Xm
            xty += Xm.T @ yv
            n_train_rows += len(yv)

    for yr in TRAIN_YEARS:
        matches = json.loads((WEB_DIR / f"matches_{yr}.json").read_text())
        worms = json.loads((WEB_DIR / f"worms_{yr}.json").read_text())
        for m, w in tqdm(zip(matches, worms), total=len(matches), desc=f"Train {yr}", leave=False):
            if not w or not w.get("ev"): continue
            mid = str(m[0]).replace("CD_M", "").strip()
            p = RAW_PBP_DIR / f"{mid}.json"
            if not p.exists(): continue
            process_match_for_training(json.loads(p.read_text(encoding="utf-8")), w, yr)

    # Solve Model 1 Simultaneous Ridge closed-form: (X^T X + alpha*I) w = X^T y
    alpha = 500.0
    reg = np.eye(N_FEATS) * alpha
    reg[-1, -1] = 0.0  # Don't regularize intercept
    w_ridge = np.linalg.solve(xtx + reg, xty)
    m1_weights = {EVENT_TAGS[i]: float(w_ridge[i]) for i in range(N_TAGS)}

    print(f"\n[Model 1 — Simultaneous Ridge Weights ({n_train_rows:,} collapsed touches)]")
    for k, v in sorted(m1_weights.items(), key=lambda x: -x[1]):
        if abs(v) >= 0.05 or k in ("centreClearance", "hitoutToAdvantage", "interceptMark", "rebound50", "spoil", "tackle", "turnover"):
            print(f"  {k:<24}: {v:+.4f}")

    # Solve Model 2 Atomic Touch Added EPV
    atomic_base = {st: atomic_state_sum[st] / atomic_state_cnt[st] for st in atomic_state_cnt}
    m2_weights = {}
    for ac, st_d in atomic_obs.items():
        tot_n = sum(n for _, n in st_d.values())
        add_s = sum(s - atomic_base[st] * n for st, (s, n) in st_d.items())
        m2_weights[ac] = add_s / tot_n if tot_n else 0.0

    print(f"\n[Model 2 — Atomic Touch Added EPV]")
    for k, v in sorted(m2_weights.items(), key=lambda x: -x[1]):
        print(f"  {k:<24}: {v:+.4f}")

    # =========================================================================
    # PASS 2: EVALUATE ALL 4 MODELS ON 2025 (GROUPED STRICTLY BY UNIQUE playerId!)
    # =========================================================================
    print(f"\nPass 2: Evaluating ALL 4 Models on {EVAL_YEAR} (by unique playerId)...")

    matches = json.loads((WEB_DIR / f"matches_{EVAL_YEAR}.json").read_text())
    worms = json.loads((WEB_DIR / f"worms_{EVAL_YEAR}.json").read_text())

    p_info = {}  # pid -> {name, team, gp, m1, m2, m4_raw, pos}
    p_m1 = defaultdict(float)
    p_m2 = defaultdict(float)
    p_m4_raw = defaultdict(float)
    p_gp = defaultdict(set)

    # For Model 3 (2-minute window player Ridge on ΔPoints in 2025)
    m3_rows, m3_cols, m3_data, m3_y = [], [], [], []
    pid_to_col = {}
    win_row_idx = 0

    for m, w in tqdm(zip(matches, worms), total=len(matches), desc=f"Eval {EVAL_YEAR}", leave=False):
        if not w or not w.get("ev"): continue
        mid = str(m[0]).replace("CD_M", "").strip()
        p_path = RAW_PBP_DIR / f"{mid}.json"
        if not p_path.exists(): continue
        pbp = json.loads(p_path.read_text(encoding="utf-8"))
        mi = pbp.get("matchInfo", {})
        h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
        if h_sq is None or a_sq is None: continue

        score_at, wp_home_at = build_match_timelines(w, wp_cfg, EVAL_YEAR)

        for pl in pbp.get("players", []):
            pid = pl["playerId"]
            pname = pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()
            p_gp[pid].add(mid)
            if pid not in p_info:
                p_info[pid] = {
                    "pid": pid,
                    "name": pname,
                    "team": pl.get("squadName", ""),
                    "pos": pos_lookup.get(pname.lower(), "MIDFIELDER"),
                }
            if pid not in pid_to_col:
                pid_to_col[pid] = len(pid_to_col)

        trxs = sorted(pbp.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

        # Collapse touches
        collapsed = []
        for trx in trxs:
            sq = trx.get("squadId")
            if sq not in (h_sq, a_sq): continue
            q, sec, pid = trx.get("period"), trx.get("periodSeconds"), trx.get("playerId")
            if q is None or sec is None or pid is None: continue
            q, sec = int(q), int(sec)
            stats = set(trx.get("stats") or [])
            if not stats: continue
            if collapsed and collapsed[-1]["q"] == q and collapsed[-1]["sec"] == sec and collapsed[-1]["sq"] == sq and collapsed[-1]["pid"] == pid:
                collapsed[-1]["stats"].update(stats)
            else:
                collapsed.append({"q": q, "sec": sec, "sq": sq, "pid": pid, "stats": set(stats)})

        # Score Model 1 & Model 2 per player
        for row in collapsed:
            pid, stats = row["pid"], row["stats"]
            p_m1[pid] += sum(m1_weights.get(s, 0.0) for s in stats)
            if not (stats & {"goal", "behind", "goalAssist", "scoreLaunch", "shotAtGoal"}):
                p_m2[pid] += m2_weights.get(classify_atomic_touch(stats), 0.0)

        # Build Model 3 (2-minute window signed action counts -> ΔScore)
        win_counts = defaultdict(lambda: defaultdict(float))  # (q, bucket2m) -> pid -> signed_actions
        for row in collapsed:
            q, sec, sq, pid, stats = row["q"], row["sec"], row["sq"], row["pid"], row["stats"]
            if stats & {"goal", "behind", "shotAtGoal"}:
                continue  # Don't leak the score itself into X!
            b = sec // 120
            sign = 1.0 if sq == h_sq else -1.0
            win_counts[(q, b)][pid] += sign

        for (q, b), pc in win_counts.items():
            s0 = score_at(q, b * 120)
            s1 = score_at(q, (b + 1) * 120)
            if not s0 or not s1:
                continue
            d_pts = (s1[0] - s0[0]) - (s1[1] - s0[1])
            for pid, val in pc.items():
                m3_rows.append(win_row_idx)
                m3_cols.append(pid_to_col[pid])
                m3_data.append(val)
            m3_y.append(d_pts)
            win_row_idx += 1

        # Build Model 4 (Uniform Chain WPA -> later converted to VORP by position!)
        curr_ch = []
        curr_sq = None
        prev_q = None
        for row in collapsed:
            q, sq, stats = row["q"], row["sq"], row["stats"]
            if prev_q is not None and q != prev_q:
                curr_ch, curr_sq = [], None
            prev_q = q
            if stats & POSS_OWN_TAGS:
                if curr_sq is not None and sq != curr_sq:
                    curr_ch = []
                curr_sq = sq
            curr_ch.append(row)
            if stats & {"goal", "behind"}:
                pids = list(dict.fromkeys([c["pid"] for c in curr_ch if c["pid"]]))
                if pids:
                    is_home = (curr_sq == h_sq)
                    wp_s = wp_home_at(curr_ch[0]["q"], max(0, curr_ch[0]["sec"] - 1))
                    wp_e = wp_home_at(q, row["sec"] + 1)
                    d_wp = (wp_e - wp_s) if is_home else ((1.0 - wp_e) - (1.0 - wp_s))
                    share = d_wp / len(pids)
                    for pid in pids:
                        p_m4_raw[pid] += share
                curr_ch, curr_sq = [], None

    # Solve Model 3 Ridge
    X3 = csr_matrix((m3_data, (m3_rows, m3_cols)), shape=(win_row_idx, len(pid_to_col)))
    y3 = np.array(m3_y, dtype=np.float64)
    ridge3 = Ridge(alpha=500.0, fit_intercept=False)
    ridge3.fit(X3, y3)
    col_to_pid = {c: pid for pid, c in pid_to_col.items()}
    p_m3 = {col_to_pid[c]: float(ridge3.coef_[c]) for c in range(len(pid_to_col))}

    # Compile 2025 evaluation DataFrame
    eval_rows = []
    for pid, info in p_info.items():
        gp = len(p_gp[pid])
        if gp < 10:
            continue
        eval_rows.append({
            "pid": pid,
            "name": info["name"],
            "team": info["team"],
            "pos": info["pos"],
            "gp": gp,
            "m1_pg": p_m1[pid] / gp,
            "m2_pg": p_m2[pid] / gp,
            "m3_rapm": p_m3.get(pid, 0.0),
            "m4_raw_pg": p_m4_raw[pid] / gp,
        })
    edf = pd.DataFrame(eval_rows)

    # Model 4 VORP: subtract each player's position-average Chain WPA/G!
    pos_avg_m4 = edf.groupby("pos")["m4_raw_pg"].transform("mean")
    edf["m4_vorp_pg"] = edf["m4_raw_pg"] - pos_avg_m4

    # Match against Official AFL Player Ratings ('rat') via unique surname+initial (only unambiguous matches)
    gt_2025["rat_pg"] = gt_2025["rat_sum"] / gt_2025["gp"]
    gt_2025["short"] = gt_2025["name"].apply(lambda x: f"{x.split()[0][0]}.{x.split()[-1]}".lower() if len(x.split()) >= 2 else x.lower())
    gt_unique = gt_2025.drop_duplicates("short", keep=False)[["short", "rat_pg", "name"]].rename(columns={"name": "full_name"})

    edf["short"] = edf["name"].str.lower()
    merged = edf.merge(gt_unique, on="short", how="inner")

    print(f"\n==================== 2025 BENCHMARK vs OFFICIAL PLAYER RATINGS (n={len(merged)} unique players, min 10 GP) ====================")
    for col, label in [
        ("m1_pg", "Model 1: Simultaneous Ridge Action EPV / G"),
        ("m2_pg", "Model 2: Atomic Collapsed Touch EPV / G"),
        ("m3_rapm", "Model 3: 2-Min Window Direct Player Ridge"),
        ("m4_vorp_pg", "Model 4: Uniform Chain WPA (Pos-VORP) / G"),
    ]:
        r_p, _ = pearsonr(merged[col], merged["rat_pg"])
        r_s, _ = spearmanr(merged[col], merged["rat_pg"])
        print(f"  {label:<44} | Pearson r = {r_p:+.3f} | Spearman ρ = {r_s:+.3f}")

    for col, label in [
        ("m1_pg", "TOP 10 — MODEL 1 (Simultaneous Ridge Action EPV / G)"),
        ("m2_pg", "TOP 10 — MODEL 2 (Atomic Touch Added EPV / G)"),
        ("m3_rapm", "TOP 10 — MODEL 3 (2-Min Window Player Ridge)"),
        ("m4_vorp_pg", "TOP 10 — MODEL 4 (Chain WPA Pos-VORP / G)"),
    ]:
        print(f"\n=== {label} ===")
        print(merged.sort_values(col, ascending=False).head(10)[
            ["full_name", "team", "pos", "gp", col, "rat_pg"]
        ].round(3).to_string(index=False))


if __name__ == "__main__":
    main()