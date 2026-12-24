from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

RAW_DIR = Path("/home/kaiden/sports-analytics/afl/data/playbyplay/raw")
TARGET_YEAR = "2026"

RECEIPT_TAGS = {"mark", "uncontestedPossession", "contestedPossession", "groundBallGet", "possGain", "interceptMark"}


def classify_source(prev_trx: dict | None, curr_trx: dict, curr_sq: int, next_window: list[dict]) -> str:
    stats = set(curr_trx.get("stats") or [])
    if "kickIn" in stats:
        return "kick_in"
    if "freeFor" in stats:
        return "free_for"
    if "interceptMark" in stats:
        return "intercept_mark"

    # Clearance tag sometimes fires 1s AFTER the player's kick/handball
    pid = curr_trx.get("playerId")
    q, sec = curr_trx["period"], curr_trx["periodSeconds"]
    if "centreClearance" in stats or "stoppageClearance" in stats:
        return "clearance"
    for nt in next_window:
        if nt.get("playerId") == pid and nt["period"] == q and (nt["periodSeconds"] - sec) <= 4:
            ns = set(nt.get("stats") or [])
            if "centreClearance" in ns or "stoppageClearance" in ns:
                return "clearance"

    # Check if immediately preceded by a teammate's kick or handball
    if prev_trx and prev_trx["squadId"] == curr_sq and prev_trx["period"] == q and prev_trx.get("playerId") != pid:
        dt = sec - prev_trx["periodSeconds"]
        ps = set(prev_trx.get("stats") or [])
        if "handball" in ps and dt <= 5:
            return "hb_receive"
        if "kick" in ps and dt <= 8:
            return "kick_mark" if "mark" in stats else "kick_receive"

    if "groundBallGet" in stats or "possGain" in stats:
        return "loose_gbg"
    return "other_poss"


def main() -> None:
    files = sorted(RAW_DIR.glob(f"{TARGET_YEAR}*.json"))
    print(f"Scanning {len(files)} matches from {TARGET_YEAR}...")

    # Global accumulators keyed by (pid_str, team_name) or pid
    p_meta = {}
    p_sources = defaultdict(Counter)       # pid -> source_type -> count
    p_outs = defaultdict(Counter)          # pid -> out_type -> count
    edge_counts = defaultdict(lambda: {"total": 0, "kick": 0, "hb": 0, "score_chain": 0, "goal_chain": 0})
    # edge key: (from_pid, to_pid, team_name)

    for fpath in files:
        d = json.loads(fpath.read_text(encoding="utf-8"))
        mi = d.get("matchInfo", {})
        h_sq, a_sq = mi.get("homeSquadId"), mi.get("awaySquadId")
        if h_sq is None or a_sq is None:
            continue

        for p in d.get("players", []):
            p_meta[p["playerId"]] = {
                "name": p.get("displayName") or f"{p.get('firstname','')} {p.get('surname','')}".strip(),
                "team": p.get("squadName", ""),
            }

        trxs = sorted(d.get("matchTrxs", []), key=lambda x: (x.get("period", 0), x.get("periodSeconds", 0)))

        # First pass: tag every transaction with whether its unbroken team chain ends in a Goal / Behind
        n = len(trxs)
        chain_outcome = [None] * n  # 'goal', 'behind', or None
        chain_start = 0
        chain_sq = None
        prev_q = None

        for i, t in enumerate(trxs):
            sq = t.get("squadId")
            q = t.get("period")
            st = set(t.get("stats") or [])
            if prev_q is not None and q != prev_q:
                chain_start = i
                chain_sq = None
            prev_q = q

            if st & (RECEIPT_TAGS | {"disposal", "kick", "handball"}):
                if chain_sq is not None and sq != chain_sq:
                    chain_start = i
                chain_sq = sq

            if "goal" in st:
                for j in range(chain_start, i + 1):
                    if trxs[j].get("squadId") == sq:
                        chain_outcome[j] = "goal"
                chain_start = i + 1
                chain_sq = None
            elif "behind" in st:
                for j in range(chain_start, i + 1):
                    if trxs[j].get("squadId") == sq:
                        chain_outcome[j] = "behind"
                chain_start = i + 1
                chain_sq = None

        # Second pass: find directional passes (A -> B) & possession sources/outcomes
        last_disp_idx = None  # Index of most recent kick/handball
        for i, t in enumerate(trxs):
            sq = t.get("squadId")
            if sq not in (h_sq, a_sq):
                continue
            pid = t.get("playerId")
            if not pid:
                continue
            st = set(t.get("stats") or [])

            # Record possession receipt source
            if st & (RECEIPT_TAGS | {"kickIn", "freeFor"}):
                prev_d = trxs[last_disp_idx] if last_disp_idx is not None else None
                next_win = trxs[i + 1 : i + 5]
                src = classify_source(prev_d, t, sq, next_win)
                p_sources[pid][src] += 1

                if prev_d and prev_d["squadId"] == sq and prev_d["period"] == t["period"] and prev_d.get("playerId") != pid:
                    dt = t["periodSeconds"] - prev_d["periodSeconds"]
                    ps = set(prev_d.get("stats") or [])
                    a_pid = prev_d["playerId"]
                    team_name = p_meta.get(pid, {}).get("team", "")

                    kind = None
                    if "handball" in ps and dt <= 5:
                        kind = "hb"
                    elif "kick" in ps and dt <= 8:
                        kind = "kick"

                    if kind:
                        e = edge_counts[(a_pid, pid, team_name)]
                        e["total"] += 1
                        e[kind] += 1
                        if chain_outcome[i] in ("goal", "behind"):
                            e["score_chain"] += 1
                        if chain_outcome[i] == "goal":
                            e["goal_chain"] += 1

            # Record outgoing disposal outcome
            if "kick" in st or "handball" in st:
                is_k = "kick" in st
                if "turnover" in st or "clanger" in st:
                    p_outs[pid]["kick_to" if is_k else "hb_to"] += 1
                elif "effectiveDisposal" in st:
                    p_outs[pid]["kick_eff" if is_k else "hb_eff"] += 1
                else:
                    p_outs[pid]["kick_ineff" if is_k else "hb_ineff"] += 1
                last_disp_idx = i
            elif "shotAtGoal" in st or "goal" in st or "behind" in st:
                if "goal" in st:
                    p_outs[pid]["goal"] += 1
                elif "behind" in st:
                    p_outs[pid]["behind"] += 1

    # 1. Inspect Nick Daicos's complete 2026 profile
    nd_pid = next((pid for pid, m in p_meta.items() if m["name"] == "N.Daicos"), None)
    if nd_pid:
        print(f"\n=== 1. N.DAICOS ({TARGET_YEAR}) POSSESSION SOURCES & OUTPUTS ===")
        tot_src = sum(p_sources[nd_pid].values())
        for k, v in p_sources[nd_pid].most_common():
            print(f"  IN  {k:<16}: {v:>4} ({v/tot_src*100:4.1f}%)")
        print("")
        tot_out = sum(p_outs[nd_pid].values())
        for k, v in p_outs[nd_pid].most_common():
            print(f"  OUT {k:<16}: {v:>4} ({v/tot_out*100:4.1f}%)")

        out_edges = [(p_meta[b]["name"], e) for (a, b, _), e in edge_counts.items() if a == nd_pid]
        out_edges.sort(key=lambda x: -x[1]["total"])
        print("\n  Top 10 Targets (N.Daicos -> Teammate):")
        for nm, e in out_edges[:10]:
            sc_pct = e["score_chain"] / e["total"] * 100
            print(f"    -> {nm:<18}: {e['total']:>3} (K:{e['kick']:>2}, HB:{e['hb']:>2}) | ScoreChain: {sc_pct:4.1f}%")

        in_edges = [(p_meta[a]["name"], e) for (a, b, _), e in edge_counts.items() if b == nd_pid]
        in_edges.sort(key=lambda x: -x[1]["total"])
        print("\n  Top 10 Suppliers (Teammate -> N.Daicos):")
        for nm, e in in_edges[:10]:
            sc_pct = e["score_chain"] / e["total"] * 100
            print(f"    <- {nm:<18}: {e['total']:>3} (K:{e['kick']:>2}, HB:{e['hb']:>2}) | ScoreChain: {sc_pct:4.1f}%")

    # 2. Top 20 Directional Links Across the Entire AFL (2026)
    print(f"\n=== 2. TOP 20 DIRECTIONAL TEAMMATE PASSES ({TARGET_YEAR}) ===")
    top_edges = sorted(edge_counts.items(), key=lambda x: -x[1]["total"])[:20]
    for (a, b, team), e in top_edges:
        sc_pct = e["score_chain"] / e["total"] * 100
        g_pct = e["goal_chain"] / e["total"] * 100
        print(f"  {p_meta[a]['name']:<16} -> {p_meta[b]['name']:<16} ({team:<17}) | "
              f"Tot:{e['total']:>3} (K:{e['kick']:>2}, HB:{e['hb']:>2}) | Score:{sc_pct:4.1f}% | Goal:{g_pct:4.1f}%")

    # 3. Top 10 Highest-Scoring-Chain Pass Links (min 25 passes!)
    print(f"\n=== 3. MOST DANGEROUS LINKS BY % ENDING IN A SCORE ({TARGET_YEAR}, min 25 passes) ===")
    qual = [(k, e) for k, e in edge_counts.items() if e["total"] >= 25]
    qual.sort(key=lambda x: -(x[1]["score_chain"] / x[1]["total"]))
    for (a, b, team), e in qual[:10]:
        sc_pct = e["score_chain"] / e["total"] * 100
        g_pct = e["goal_chain"] / e["total"] * 100
        print(f"  {p_meta[a]['name']:<16} -> {p_meta[b]['name']:<16} ({team:<17}) | "
              f"Tot:{e['total']:>3} (K:{e['kick']:>2}, HB:{e['hb']:>2}) | Score:{sc_pct:4.1f}% | Goal:{g_pct:4.1f}%")


if __name__ == "__main__":
    main()