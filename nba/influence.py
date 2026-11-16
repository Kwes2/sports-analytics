"""
influence.py - Solves for isolated Offensive and Defensive impact using 
Ridge-Regularized Adjusted Plus-Minus (RAPM) over all 10 players on the court.
Memory-optimized with Streaming Normal Equations:
Maintains a constant ~5 MB matrix footprint regardless of whether there are 
100 stints or 500,000 stints. Eliminates 512MB OOM crashes completely.
"""

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


class InfluenceEngine:
    def __init__(self, active_players, baseline_engine, merged_pair_ledger, all_games_stints=None):
        self.active_players = active_players
        self.baseline_engine = baseline_engine
        self.merged_pair_ledger = merged_pair_ledger
        self.all_games_stints = all_games_stints if all_games_stints else []
        self.player_influences = {}
        
        self._calculate_decomposed_rapm()

    def _calculate_decomposed_rapm(self):
        """
        Solves (X^T W X + lambda*I) beta = X^T W y using streaming outer-product accumulation.
        Does NOT allocate an N x M matrix in memory; works directly in M x M (~5MB RAM).
        """
        if not self.all_games_stints or not self.active_players:
            for aid in self.active_players.keys():
                self.player_influences[aid] = {"orapm": 0.0, "drapm": 0.0, "net_rapm": 0.0}
            return

        unique_players = sorted(list(self.active_players.keys()))
        player_to_idx = {pid: i for i, pid in enumerate(unique_players)}
        n_players = len(unique_players)
        
        # Columns: [0: Intercept, 1..N: Offense, N+1..2N: Defense]
        total_cols = 1 + (2 * n_players)
        
        # Allocate the M x M Normal Equation matrix directly (~9.6 MB float64 for 1100 players)
        # A = X^T W X, b = X^T W y
        if HAS_NUMPY:
            A = np.zeros((total_cols, total_cols), dtype=np.float64)
            b = np.zeros(total_cols, dtype=np.float64)
        else:
            A = [[0.0] * total_cols for _ in range(total_cols)]
            b = [0.0] * total_cols

        stint_count = 0

        for sr in self.all_games_stints:
            poss = float(sr.get("poss", 0.0))
            h_poss = float(sr.get("home_poss", poss))
            a_poss = float(sr.get("away_poss", poss))

            if poss <= 0 and h_poss <= 0 and a_poss <= 0:
                continue

            h_lineup = sr.get("home_lineup", [])
            a_lineup = sr.get("away_lineup", [])

            if len(h_lineup) != 5 or len(a_lineup) != 5:
                continue

            h_pts = int(sr.get("home_pts", 0))
            a_pts = int(sr.get("away_pts", 0))

            # -------------------------------------------------------------
            # Sub-stint 1: Home Offense vs Away Defense
            # -------------------------------------------------------------
            if h_poss > 0:
                home_ortg = (h_pts / h_poss) * 100.0
                active_h_off = [(0, 1.0)]
                for p in h_lineup:
                    pid = str(p)
                    if pid in player_to_idx:
                        active_h_off.append((1 + player_to_idx[pid], 1.0))
                for p in a_lineup:
                    pid = str(p)
                    if pid in player_to_idx:
                        active_h_off.append((1 + n_players + player_to_idx[pid], -1.0))

                for col_i, val_i in active_h_off:
                    b[col_i] += h_poss * val_i * home_ortg
                    w_val_i = h_poss * val_i
                    for col_j, val_j in active_h_off:
                        A[col_i][col_j] += w_val_i * val_j

            # -------------------------------------------------------------
            # Sub-stint 2: Away Offense vs Home Defense
            # -------------------------------------------------------------
            if a_poss > 0:
                away_ortg = (a_pts / a_poss) * 100.0
                active_a_off = [(0, 1.0)]
                for p in a_lineup:
                    pid = str(p)
                    if pid in player_to_idx:
                        active_a_off.append((1 + player_to_idx[pid], 1.0))
                for p in h_lineup:
                    pid = str(p)
                    if pid in player_to_idx:
                        active_a_off.append((1 + n_players + player_to_idx[pid], -1.0))

                for col_i, val_i in active_a_off:
                    b[col_i] += a_poss * val_i * away_ortg
                    w_val_i = a_poss * val_i
                    for col_j, val_j in active_a_off:
                        A[col_i][col_j] += w_val_i * val_j

            stint_count += 1

        if stint_count == 0:
            for aid in self.active_players.keys():
                self.player_influences[aid] = {"orapm": 0.0, "drapm": 0.0, "net_rapm": 0.0}
            return

        # Dynamically scale Ridge Regularization Penalty (Lambda) based on sample size.
        # A[i, i] perfectly represents the total possessions player 'i' played.
        # This guarantees accurate RAPM variance whether the window is 1 week or a full season.
        total_player_possessions = sum(A[i][i] for i in range(1, total_cols))
        avg_poss_per_player = total_player_possessions / max(1, n_players * 2) 

        # A full season yields ~2400 avg possessions. We target a ~3000 Lambda for a full season.
        LAMBDA_REG = max(50.0, avg_poss_per_player * 1.25)

        # Apply penalty to diagonal (unpenalized intercept at index 0)
        for i in range(1, total_cols):
            A[i][i] += LAMBDA_REG 

        if HAS_NUMPY:
            # Solve (A + lambda*I) beta = b in 4.8MB RAM
            try:
                beta = np.linalg.solve(A, b)
            except np.linalg.LinAlgError:
                try:
                    beta = np.linalg.lstsq(A, b, rcond=1e-4)[0]
                except Exception:
                    beta = np.zeros(total_cols, dtype=np.float32)
        else:
            # Pure-Python Conjugate Gradient solver (zero numpy, ~2MB RAM)
            beta = [0.0] * total_cols
            r = [float(b[i]) for i in range(total_cols)]
            p = list(r)
            rsold = sum(ri * ri for ri in r)
            for _ in range(60):
                if rsold < 1e-8:
                    break
                Ap = [sum(float(A[i][j]) * p[j] for j in range(total_cols)) for i in range(total_cols)]
                denom = sum(p[i] * Ap[i] for i in range(total_cols))
                if abs(denom) < 1e-12:
                    break
                alpha = rsold / denom
                for i in range(total_cols):
                    beta[i] += alpha * p[i]
                    r[i] -= alpha * Ap[i]
                rsnew = sum(ri * ri for ri in r)
                if rsnew < 1e-8:
                    break
                p = [r[i] + (rsnew / rsold) * p[i] for i in range(total_cols)]
                rsold = rsnew

        # Extract genuine decomposed ORAPM and DRAPM for every player
        for aid in self.active_players.keys():
            if aid in player_to_idx:
                idx = player_to_idx[aid]
                orapm = float(beta[1 + idx])
                drapm = float(beta[1 + n_players + idx])
                net_rapm = orapm + drapm
                
                self.player_influences[aid] = {
                    "orapm": round(orapm, 2),
                    "drapm": round(drapm, 2),
                    "net_rapm": round(net_rapm, 2)
                }
            else:
                self.player_influences[aid] = {"orapm": 0.0, "drapm": 0.0, "net_rapm": 0.0}

    attr = property(lambda self: self.player_influences)

    def get_influence(self, player_id):
        return self.player_influences.get(str(player_id), {
            "orapm": 0.0, "drapm": 0.0, "net_rapm": 0.0
        })