#!/usr/bin/env python3
import os
import sys
import json
import time
import requests
from datetime import datetime, timedelta, timezone

# Resolve directories relative to this script's location
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KEYS_FILE = os.path.join(SCRIPT_DIR, "ApiKeys.JSON")
REGISTRY_FILE = os.path.join(SCRIPT_DIR, "fetched_registry.json")
BASE_DATA_DIR = SCRIPT_DIR  # Data outputs go directly into SCRIPT_DIR/NBA, SCRIPT_DIR/NFL, etc.

# --- Custom Timeframes per Sport-Market Configuration ---
SPORTS_CONFIG = [
    {
        "sport_title": "NBA",
        "sport_key_fallback": "basketball_nba",
        "output_subdir": "NBA",
        "markets": {
            "h2h": 24, "spreads": 24, "totals": 24, "team_totals": 24,
            "alternate_spreads": 24, "alternate_totals": 24,
            "h2h_h1": 24, "spreads_h1": 24, "totals_h1": 24,
            "h2h_q1": 12, "spreads_q1": 12, "totals_q1": 12,
            "player_points": 12, "player_rebounds": 12, "player_assists": 12, "player_threes": 12, 
            "player_blocks": 12, "player_steals": 12, "player_points_rebounds_assists": 12,
            "player_points_alternate": 12, "player_rebounds_alternate": 12, 
            "player_assists_alternate": 12, "player_threes_alternate": 12
        }
    },
    {
        "sport_title": "NHL",
        "sport_key_fallback": "icehockey_nhl",
        "output_subdir": "NHL",
        "markets": {
            "h2h": 24, "spreads": 24, "totals": 24, "team_totals": 24,
            "h2h_p1": 24, "spreads_p1": 24, "totals_p1": 24,
            "player_points": 12, "player_goals": 12, "player_assists": 12, 
            "player_shots_on_goal": 12, "player_total_saves": 12, "player_goal_scorer_anytime": 12,
            "player_points_alternate": 12, "player_shots_on_goal_alternate": 12
        }
    },
    {
        "sport_title": "MLB",
        "sport_key_fallback": "baseball_mlb",
        "output_subdir": "MLB",
        "markets": {
            "h2h": 24, "spreads": 24, "totals": 24, "team_totals": 24,
            "h2h_1st_5_innings": 24, "spreads_1st_5_innings": 24, "totals_1st_5_innings": 24,
            "batter_home_runs": 12, "batter_hits": 12, "batter_total_bases": 12, 
            "batter_rbis": 12, "batter_runs_scored": 12, "batter_stolen_bases": 12,
            "pitcher_strikeouts": 12, "pitcher_outs": 12, "pitcher_hits_allowed": 12, "pitcher_earned_runs": 12,
            "batter_total_bases_alternate": 12, "pitcher_strikeouts_alternate": 12
        }
    },
    {
        "sport_title": "NFL",
        "sport_key_fallback": "americanfootball_nfl",
        "output_subdir": "NFL",
        "markets": {
            "h2h": 24, "spreads": 24, "totals": 24, "team_totals": 24,
            "alternate_spreads": 24, "alternate_totals": 24,
            "h2h_h1": 24, "spreads_h1": 24, "totals_h1": 24,
            "player_pass_yds": 18, "player_pass_tds": 18, "player_pass_completions": 18, 
            "player_pass_attempts": 18, "player_pass_interceptions": 18,
            "player_rush_yds": 18, "player_rush_attempts": 18, "player_reception_yds": 18, "player_receptions": 18,
            "player_anytime_td": 18, "player_1st_td": 18, "player_kicking_points": 18,
            "player_pass_yds_alternate": 18, "player_rush_yds_alternate": 18, "player_reception_yds_alternate": 18
        }
    },
    {
        "sport_title": "AFL",
        "sport_key_fallback": "aussierules_afl",
        "output_subdir": "AFL",
        "markets": {
            "h2h": 24, "spreads": 24, "totals": 24,
            "player_disposals": 5, "player_disposals_over": 5,
            "player_goal_scorer_anytime": 5, "player_goals_scored_over": 5,
            "player_tackles_over": 5
        }
    }
]

BASE_URL = "https://api.the-odds-api.com/v4"
REGIONS = "us"
ODDS_FORMAT = "decimal"
LOOP_INTERVAL_MINUTES = 60


class APIKeyManager:
    """Handles sequential key exhaustion using definitions loaded from ApiKeys.JSON."""
    def __init__(self, configs):
        self.configs = configs
        self.current_index = 0

    def get_active_key(self):
        if self.current_index >= len(self.configs):
            return None
        return self.configs[self.current_index]["api_key"]

    def get_active_desc(self):
        if self.current_index >= len(self.configs):
            return "NO VALID KEYS REMAINING"
        cfg = self.configs[self.current_index]
        return f"{cfg['description']} ({cfg['email']})"

    def handle_exhaustion(self, response_code=None, headers=None):
        exhausted = False
        if response_code == 429:
            exhausted = True
        elif headers:
            remaining = headers.get('x-requests-remaining')
            if remaining is not None:
                try:
                    if int(remaining) <= 1:
                        exhausted = True
                except ValueError:
                    pass

        if exhausted:
            print(f"[KEY MANAGER] Quota depleted/Rate-Limited on {self.get_active_desc()}.")
            self.current_index += 1
            if self.current_index < len(self.configs):
                print(f"[KEY MANAGER] Switching sequentially to: {self.get_active_desc()}")
                return True
            else:
                print("[KEY MANAGER] Critical: All API keys have been exhausted.")
                return False
        return False


def load_api_keys():
    if not os.path.exists(KEYS_FILE):
        print(f"[CRITICAL] API keys file not found at: {KEYS_FILE}")
        sys.exit(1)
    try:
        with open(KEYS_FILE, 'r') as f:
            keys = json.load(f)
            # Standardize whitespace
            for key in keys:
                if "api_key" in key:
                    key["api_key"] = key["api_key"].strip()
            return keys
    except Exception as e:
        print(f"[CRITICAL] Error reading API keys from JSON: {e}")
        sys.exit(1)


def load_registry():
    if os.path.exists(REGISTRY_FILE):
        try:
            with open(REGISTRY_FILE, 'r') as f:
                return json.load(f)
        except json.JSONDecodeError:
            print("[WARNING] Could not parse registry file. Starting with a fresh state.")
            return {}
    return {}


def save_registry(registry):
    try:
        with open(REGISTRY_FILE, 'w') as f:
            json.dump(registry, f, indent=4)
    except IOError as e:
        print(f"[ERROR] Failed to save registry: {e}")


def api_get(endpoint, params, key_manager):
    while True:
        api_key = key_manager.get_active_key()
        if not api_key:
            return None, False

        params["apiKey"] = api_key
        try:
            response = requests.get(endpoint, params=params, timeout=20)
            if key_manager.handle_exhaustion(response_code=response.status_code, headers=response.headers):
                continue
            
            if response.status_code == 429:
                return None, False

            response.raise_for_status()
            return response.json(), True

        except requests.exceptions.HTTPError as e:
            print(f"    HTTP Error with {key_manager.get_active_desc()}: {e}")
            return None, True
        except Exception as e:
            print(f"    Network Exception: {e}")
            return None, True


def fetch_upcoming_events(sport_key, max_window_hours, key_manager):
    endpoint = f"{BASE_URL}/sports/{sport_key}/events"
    now_utc = datetime.now(timezone.utc)
    window_end_utc = now_utc + timedelta(hours=max_window_hours)
    
    params = {
        "dateFormat": "iso",
        "commenceTimeFrom": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commenceTimeTo": window_end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    
    print(f"  [RUN] Querying events up to {max_window_hours}h out for {sport_key}...")
    data, success = api_get(endpoint, params, key_manager)
    return data if success else []


def fetch_odds_for_market(sport_key, event_id, market_key, key_manager):
    endpoint = f"{BASE_URL}/sports/{sport_key}/events/{event_id}/odds"
    params = {
        "regions": REGIONS,
        "markets": market_key,
        "oddsFormat": ODDS_FORMAT,
        "dateFormat": "iso"
    }
    data, success = api_get(endpoint, params, key_manager)
    return data


def process_pipeline(key_manager):
    run_start = datetime.now(timezone.utc)
    print("\n" + "=" * 90)
    print(f"[SESSION START] {run_start.strftime('%Y-%m-%d %H:%M:%S UTC')} | Key: {key_manager.get_active_desc()}")
    print("=" * 90)

    registry = load_registry()

    for config in SPORTS_CONFIG:
        sport_title = config["sport_title"]
        sport_key = config["sport_key_fallback"]
        output_subdir = config["output_subdir"]
        markets_dict = config["markets"]

        max_window_hours = max(markets_dict.values())
        print(f"\n---> Evaluating Sport: {sport_title}")

        events = fetch_upcoming_events(sport_key, max_window_hours, key_manager)
        if not events:
            print(f"  No upcoming events located inside dynamic limits.")
            continue

        print(f"  Located {len(events)} matches in the overall {max_window_hours}h window.")

        for event in events:
            event_id = event["id"]
            teams_label = f"{event.get('home_team', 'N/A')} vs {event.get('away_team', 'N/A')}"

            try:
                commence_time = datetime.fromisoformat(event["commence_time"].replace("Z", "+00:00"))
            except Exception:
                print(f"    [SKIP] Could not parse commence_time for game {event_id}.")
                continue

            now_utc = datetime.now(timezone.utc)
            time_until_commence = commence_time - now_utc
            hours_until_commence = time_until_commence.total_seconds() / 3600.0

            game_directory = os.path.join(BASE_DATA_DIR, output_subdir, event_id)

            for market, target_window in markets_dict.items():
                registry_key = f"{event_id}::{market}"

                if registry_key in registry:
                    continue

                if hours_until_commence <= 0:
                    continue

                if hours_until_commence > target_window:
                    continue

                print(f"    [FETCH] {market} ({hours_until_commence:.1f}h until start, window {target_window}h) for {teams_label}")
                
                odds_data = fetch_odds_for_market(sport_key, event_id, market, key_manager)
                
                if odds_data:
                    os.makedirs(game_directory, exist_ok=True)
                    timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_UTC")
                    file_path = os.path.join(game_directory, f"{market}_{timestamp_str}.json")
                    
                    try:
                        with open(file_path, 'w') as out_file:
                            json.dump(odds_data, out_file, indent=4)
                        
                        registry[registry_key] = {
                            "fetched_at": datetime.now(timezone.utc).isoformat(),
                            "game_commence": event["commence_time"]
                        }
                        save_registry(registry)
                    except IOError as e:
                        print(f"      [ERROR] Disk write failure: {e}")
                else:
                    print(f"      [WARNING] API did not return odds data for {market}.")

    run_end = datetime.now(timezone.utc)
    print("\n" + "=" * 90)
    print(f"[SESSION COMPLETED] at {run_end.strftime('%Y-%m-%d %H:%M:%S UTC')} | Duration: {run_end - run_start}")
    print("=" * 90)


def main():
    keys_config = load_api_keys()
    key_manager = APIKeyManager(keys_config)

    print("=" * 90)
    print("            The Odds API - Multi-Timeframe Scraper Service")
    print("=" * 90)
    print(f"Active Key pointer starts at: {key_manager.get_active_desc()}")
    print(f"Project Workspace Directory: {SCRIPT_DIR}")
    print("=" * 90)

    try:
        while True:
            if not key_manager.get_active_key():
                print(f"\n[CRITICAL ERROR] No available keys remain. Pausing service for 1 hour.")
                time.sleep(3600)
                continue

            process_pipeline(key_manager)
            
            print(f"\n[SLEEP] Standing by for {LOOP_INTERVAL_MINUTES} minutes before next cycle...")
            time.sleep(LOOP_INTERVAL_MINUTES * 60)
            
    except KeyboardInterrupt:
        print("\n[STOP] Scraper service stopped manually by administrative command.")
        sys.exit(0)


if __name__ == "__main__":
    main()