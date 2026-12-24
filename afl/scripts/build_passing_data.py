from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

AFL_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = AFL_DIR / "data" / "web"
RAW_PBP_DIR = AFL_DIR / "data" / "playbyplay" / "raw"

RECEIPT_TAGS = {"mark", "uncontestedPossession", "contestedPossession", "groundBallGet", "possGain", "interceptMark"}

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


def norm_team(name: str) -> str:
    s = str(name or "").strip()
    return TEAM_ALIASES.get(s, s)


def short_name_key(full_name: str) -> str:
    parts = str(full_name or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0][0]}.{parts[-1]}".lower()
    return str(full_name or "").strip().lower()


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
    fields = meta["row_fields"]
    tog_i = fields.index("tog")

    agg = defaultdict(lambda: {"pid": "", "name": "", "team": "", "gp": 0})
    for r in stats:
        if not r[tog_i] or r[tog_i] <= 0:
            continue
        p = web_players[r[0]]
        t_name = norm_team(meta["teams"][r[3]]) if r[3] >= 0 else ""
        d = agg[(p[0], t_name)]
        d["pid"] = p[0]
        d["name"] = p[1]
        d["team"] = t_name
        d["gp"] += 1

    by_team_short: dict[tuple[str, str], dict] = {}
    by_short_candidates: dict[str, list[dict]] = defaultdict(list)
    for d in sorted(agg.values(), key=lambda x: -x["gp"]):
        sk = short_name_key(d["name"])
        tk = (d["team"], sk)
        if tk not in by_team_short:
            by_team_short[tk] = d
        by_short_candidates[sk].append(d)

    by_short = {sk: cands[0] for sk, cands in by_short_candidates.items() if len(cands) == 1}
    return by_team_short, by_short


def main() -> None:
    meta = json.loads((WEB_DIR / "meta.json").read_text(encoding="utf-8"))
    web_players = json.loads((WEB_DIR / "players.json").read_text(encoding="utf-8"))

    seasons_built: list[int] = []
    matches_by_year: dict[str, int] = {}

    for yr in meta["seasons"]:
        if yr < 2017:
            continue
        files = sorted(RAW_PBP_DIR.glob(f"{yr}*.json"))
        s_path = WEB_DIR / f"stats_{yr}.json"
        if not files or not s_path.exists():
            continue

        by_team_short, by_short = build_season_player_lookup(yr, meta, web_players)

        # Canonical player key per season (web CD_I pid if matched, else f"pbp_{pbp_pid}")
        p_info: dict[str, dict] = {}
        p_gp: dict[str, set[str]] = defaultdict(set)
        p_in: dict[str, Counter] = defaultdict(Counter)
        p_out: dict[str, Counter] = defaultdict(Counter)
        p_pass_stats: dict[str, dict] = defaultdict(
            lambda: {"pg": 0, "pg_sc": 0, "pg_gl": 0, "pr": 0, "pr_sc": 0, "pr_gl": 0}
        )
        edge_counts: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0])
        # edge value: [total, kick, hb, score_chain, goal_chain]

        yr_matches = 0
        for fpath in files:
            try:
                d = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception:
                continue
            mi = d.get("matchInfo", {})
            h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
            if h_sq is None or a_sq is None:
                continue

            mid = fpath.stem
            pbp_to_key: dict[int, str] = {}

            for pl in (d.get("players") or []):
                pbp_pid = pl["playerId"]
                dname = (pl.get("displayName") or f"{pl.get('firstname','')} {pl.get('surname','')}".strip()).strip()
                t_norm = norm_team(pl.get("squadName", ""))
                sk = dname.lower()

                hit = by_team_short.get((t_norm, sk)) or by_short.get(sk)
                if hit:
                    key = hit["pid"]
                    full_name = hit["name"]
                    web_pid = hit["pid"]
                else:
                    key = f"pbp_{pbp_pid}"
                    full_name = dname
                    web_pid = ""

                pbp_to_key[pbp_pid] = key
                p_gp[key].add(mid)
                if key not in p_info:
                    p_info[key] = {"pid": web_pid, "name": full_name, "team": t_norm}
                else:
                    p_info[key]["team"] = t_norm

            trxs = sorted(d.get("matchTrxs") or [], key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

            # Pass 1: tag unbroken team chains ending in goal/behind
            n = len(trxs)
            chain_outcome = [None] * n
            chain_start = 0
            chain_sq = None
            prev_q = None
            for i, t in enumerate(trxs):
                sq, q = t.get("squadId"), t.get("period")
                st = set(t.get("stats") or [])
                if prev_q is not None and q != prev_q:
                    chain_start, chain_sq = i, None
                prev_q = q

                if st & (RECEIPT_TAGS | {"disposal", "kick", "handball"}):
                    if chain_sq is not None and sq != chain_sq:
                        chain_start = i
                    chain_sq = sq

                if "goal" in st:
                    for j in range(chain_start, i + 1):
                        if trxs[j].get("squadId") == sq:
                            chain_outcome[j] = "goal"
                    chain_start, chain_sq = i + 1, None
                elif "behind" in st:
                    for j in range(chain_start, i + 1):
                        if trxs[j].get("squadId") == sq:
                            chain_outcome[j] = "behind"
                    chain_start, chain_sq = i + 1, None

            # Pass 2: sources, outcomes, and directional A -> B edges
            last_disp_idx = None
            for i, t in enumerate(trxs):
                sq = t.get("squadId")
                if sq not in (h_sq, a_sq):
                    continue
                pbp_pid = t.get("playerId")
                key = pbp_to_key.get(pbp_pid)
                if not key:
                    continue
                st = set(t.get("stats") or [])

                if st & (RECEIPT_TAGS | {"kickIn", "freeFor"}):
                    prev_d = trxs[last_disp_idx] if last_disp_idx is not None else None
                    src = classify_source(prev_d, t, sq, trxs[i + 1 : i + 5])
                    p_in[key][src] += 1

                    if prev_d and prev_d["squadId"] == sq and prev_d["period"] == t["period"] and prev_d.get("playerId") != pbp_pid:
                        dt = t["periodSeconds"] - prev_d["periodSeconds"]
                        ps = set(prev_d.get("stats") or [])
                        a_key = pbp_to_key.get(prev_d.get("playerId"))
                        if a_key and a_key != key:
                            kind_idx = 2 if ("handball" in ps and dt <= 5) else (1 if ("kick" in ps and dt <= 8) else 0)
                            if kind_idx:
                                team_name = p_info[key]["team"]
                                ev = edge_counts[(a_key, key, team_name)]
                                ev[0] += 1
                                ev[kind_idx] += 1
                                is_sc = chain_outcome[i] in ("goal", "behind")
                                is_gl = chain_outcome[i] == "goal"
                                if is_sc:
                                    ev[3] += 1
                                if is_gl:
                                    ev[4] += 1

                                ps_a = p_pass_stats[a_key]
                                ps_b = p_pass_stats[key]
                                ps_a["pg"] += 1
                                ps_b["pr"] += 1
                                if is_sc:
                                    ps_a["pg_sc"] += 1
                                    ps_b["pr_sc"] += 1
                                if is_gl:
                                    ps_a["pg_gl"] += 1
                                    ps_b["pr_gl"] += 1

                if "kick" in st or "handball" in st:
                    is_k = "kick" in st
                    if "turnover" in st or "clanger" in st:
                        p_out[key]["kick_to" if is_k else "hb_to"] += 1
                    elif "effectiveDisposal" in st:
                        p_out[key]["kick_eff" if is_k else "hb_eff"] += 1
                    else:
                        p_out[key]["kick_ineff" if is_k else "hb_ineff"] += 1
                    last_disp_idx = i
                elif "goal" in st:
                    p_out[key]["goal"] += 1
                elif "behind" in st:
                    p_out[key]["behind"] += 1

            yr_matches += 1

        # Build compact output for season
        players_dict = {}
        for key, info in p_info.items():
            gp = len(p_gp[key])
            if gp == 0:
                continue
            players_dict[key] = {
                "pid": info["pid"],
                "name": info["name"],
                "team": info["team"],
                "gp": gp,
                "in": dict(p_in[key]),
                "out": dict(p_out[key]),
                "ps": p_pass_stats[key],
            }

        # Keep edges with total >= 2 to keep files fast & lean
        edges_list = [
            [a, b, team, v[0], v[1], v[2], v[3], v[4]]
            for (a, b, team), v in sorted(edge_counts.items(), key=lambda x: -x[1][0])
            if v[0] >= 2
        ]

        out_path = WEB_DIR / f"passing_{yr}.json"
        tmp = out_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"year": yr, "matches": yr_matches, "players": players_dict, "edges": edges_list}, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, out_path)

        seasons_built.append(yr)
        matches_by_year[str(yr)] = yr_matches
        print(f"[{yr}] {yr_matches} matches | {len(players_dict)} players | {len(edges_list):,} edges -> {out_path.stat().st_size / 1024:.1f} KB")

    meta_out = WEB_DIR / "passing_meta.json"
    tmp_m = meta_out.with_suffix(".tmp")
    tmp_m.write_text(
        json.dumps(
            {
                "built_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                "seasons": seasons_built,
                "matches_by_year": matches_by_year,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    os.replace(tmp_m, meta_out)
    print(f"\n[Done] Built {len(seasons_built)} passing network files -> {WEB_DIR}")


if __name__ == "__main__":
    main()