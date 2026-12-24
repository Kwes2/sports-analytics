#!/usr/bin/env python3
import os
import sys
import json
import calendar
import requests
from datetime import datetime

# Resolve relative paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KEYS_FILE = os.path.join(SCRIPT_DIR, "ApiKeys.JSON")

BASE_URL = "https://api.the-odds-api.com/v4"
ASSUMED_MONTHLY_QUOTA_PER_KEY = 500


def load_api_keys():
    if not os.path.exists(KEYS_FILE):
        print(f"[ERROR] API keys file not found at: {KEYS_FILE}")
        sys.exit(1)
    try:
        with open(KEYS_FILE, 'r') as f:
            keys = json.load(f)
            for key in keys:
                if "api_key" in key:
                    key["api_key"] = key["api_key"].strip()
            return keys
    except Exception as e:
        print(f"[ERROR] Error reading API keys from JSON: {e}")
        sys.exit(1)


def get_usage_bar(percentage, width=20):
    filled_blocks = int(width * percentage / 100)
    bar = '█' * filled_blocks + '─' * (width - filled_blocks)
    return f"|{bar}|"


def check_all_api_keys_usage():
    print("=" * 110)
    print(" " * 38 + "The Odds API - Key Usage Analysis")
    print("=" * 110)

    configs = load_api_keys()
    key_stats = []
    endpoint = f"{BASE_URL}/sports"

    print("Fetching status for each key...")
    for config in configs:
        api_key = config.get("api_key", "").strip()
        description = config.get("description", "N/A")
        stat_entry = {"description": description, "api_key": api_key}

        if not api_key or "YOUR_API_KEY" in api_key:
            stat_entry.update({"status": "INVALID CONFIG", "used": 0, "remaining": 0})
            key_stats.append(stat_entry)
            continue

        try:
            response = requests.get(endpoint, params={"apiKey": api_key}, timeout=10)
            used_str = response.headers.get('x-requests-used')
            rem_str = response.headers.get('x-requests-remaining')

            if response.status_code == 200 and used_str and rem_str:
                stat_entry.update({
                    "status": "OK",
                    "used": int(used_str),
                    "remaining": int(rem_str)
                })
            elif response.status_code == 401:
                stat_entry.update({"status": "FAILED (Invalid)", "used": 0, "remaining": 0})
            else:
                stat_entry.update({"status": f"FAILED ({response.status_code})", "used": 0, "remaining": 0})
        except requests.exceptions.RequestException:
            stat_entry.update({"status": "FAILED (Network)", "used": 0, "remaining": 0})
        
        key_stats.append(stat_entry)
    
    # Sort remaining requests ascending to list depleted keys first
    key_stats.sort(key=lambda x: (x['status'] != 'OK', x.get('remaining', 0)))

    print("\n--- Detailed Key Status (Sorted by Remaining Requests) ---")
    header = (f"{'Description':<15} {'API Key Prefix':<15} {'Status':<18} "
              f"{'Used':>8} {'Remaining':>10} {'Total':>8} {'Usage %':>8} {'Visual Usage'}")
    print(header)
    print("-" * len(header))

    total_used = 0
    total_capacity = 0
    valid_keys_count = 0

    for stat in key_stats:
        key_prefix = f"{stat['api_key'][:8]}..." if stat['api_key'] else "N/A"
        
        if stat['status'] == 'OK':
            valid_keys_count += 1
            total_used += stat['used']
            key_total_quota = stat['used'] + stat['remaining']
            if key_total_quota == 0:
                key_total_quota = ASSUMED_MONTHLY_QUOTA_PER_KEY
                
            total_capacity += key_total_quota
            usage_percent = (stat['used'] / key_total_quota * 100) if key_total_quota > 0 else 0
            bar = get_usage_bar(usage_percent)
            print(f"{stat['description']:<15} {key_prefix:<15} {stat['status']:<18} "
                  f"{stat['used']:>8} {stat['remaining']:>10} {key_total_quota:>8} "
                  f"{usage_percent:>6.1f}% {bar}")
        else:
            print(f"{stat['description']:<15} {key_prefix:<15} {stat['status']:<18} "
                  f"{'-':>8} {'-':>10} {'-':>8} {'-':>8} {'N/A'}")

    now = datetime.now()
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    days_passed = now.day
    days_remaining_in_month = days_in_month - days_passed

    avg_daily_usage = total_used / days_passed if days_passed > 0 else 0
    projected_monthly_usage = avg_daily_usage * days_in_month
    overall_usage_percent = (total_used / total_capacity * 100) if total_capacity > 0 else 0
    ideal_usage_percent = (days_passed / days_in_month * 100) if days_in_month > 0 else 0

    print("\n" + "=" * 60)
    print(" " * 19 + "Overall Usage Summary")
    print("=" * 60)
    print(f"{'Valid API Keys Found:':<35} {valid_keys_count} / {len(configs)}")
    print(f"{'Total Requests Used This Period:':<35} {total_used:,}")
    print(f"{'Total Pool Capacity This Period:':<35} {total_capacity:,}")
    print(f"{'Overall Pool Usage:':<35} {overall_usage_percent:.2f}%")
    print("-" * 60)
    print(" " * 17 + "Monthly Pace and Projections")
    print("-" * 60)
    print(f"{'Month Progress:':<35} Day {days_passed} of {days_in_month} ({ideal_usage_percent:.1f}% through)")
    print(f"{'Days Remaining in Month:':<35} {days_remaining_in_month}")
    print(f"{'Average Daily Usage (So Far):':<35} {avg_daily_usage:,.1f} requests/day")
    print(f"{'Projected End-of-Month Usage:':<35} {projected_monthly_usage:,.0f} / {total_capacity:,} requests")
    print("=" * 60)

    print(" " * 26 + "ANALYSIS")
    print("-" * 60)
    if total_capacity == 0:
        print("STATUS: No valid keys found to analyze.")
    elif projected_monthly_usage > total_capacity:
        overage = projected_monthly_usage - total_capacity
        print(f"🔴 RISK: At your current pace, you are projected to")
        print(f"   exceed your total capacity by ~{overage:,.0f} requests.")
        print("   -> ACTION: Reduce script run frequency or add more keys.")
    elif overall_usage_percent > (ideal_usage_percent + 10):
        print(f"🟡 CAUTION: Your usage ({overall_usage_percent:.1f}%) is significantly")
        print(f"   ahead of the ideal pace for this month ({ideal_usage_percent:.1f}%).")
        print("   -> ACTION: Monitor usage closely to avoid future issues.")
    else:
        print(f"🟢 ON TRACK: Your usage ({overall_usage_percent:.1f}%) is at or below")
        print(f"   the ideal pace for this month ({ideal_usage_percent:.1f}%).")
        print("   -> ACTION: No action needed. Operations are sustainable.")
    print("=" * 60)


if __name__ == "__main__":
    check_all_api_keys_usage()