import os
import csv
import json
import time
import hmac
import shutil
import hashlib
import secrets
import threading
import subprocess
from collections import deque, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

PROJECT_ROOT = Path("/home/kaiden/sports-analytics")
SERVER_DIR = PROJECT_ROOT / "server"
AUTH_FILE = SERVER_DIR / ".auth.json"
VISITOR_LABELS_FILE = SERVER_DIR / ".visitor_labels.json"

# All runtime state/logs live strictly in RAM (/tmp and /run tmpfs) so telemetry NEVER wakes the HDD!
STATS_CACHE_FILE = Path("/tmp/server_stats.json")
MODULES_CACHE_FILE = Path("/tmp/server_modules_cache.json")
POWER_AUDIT_CSV = Path("/tmp/power_audit.csv")
CADDY_LOG_DIR = Path("/run/caddy-logs")

BLACKLIST = {".git", "__pycache__", ".vscode", ".pytest_cache", ".idea"}
HW_CTL = "/usr/local/sbin/server-hw-ctl"
GPU_PM_STATUS = Path("/sys/class/drm/card0/device/power/runtime_status")

SESSIONS = {}  # token -> expiry_epoch
SESSIONS_LOCK = threading.Lock()

HDD_HISTORY = deque(maxlen=240)  # 240 * 15s = 60 min
HDD_HISTORY_LOCK = threading.Lock()

AUDIT_LOCK = threading.Lock()
AUDIT_STATE = {
    "running": False,
    "samples_done": 0,
    "total_samples": 144,
    "interval_secs": 600,
    "started_at": None,
    "stop_event": None,
}

MODULES_LOCK = threading.Lock()
LABELS_LOCK = threading.Lock()

ASSET_EXTS = {
    ".js", ".css", ".json", ".geojson", ".png", ".jpg", ".jpeg", ".gif",
    ".svg", ".ico", ".webp", ".woff", ".woff2", ".ttf", ".map", ".txt"
}
BOT_UA_TOKENS = (
    "bot", "crawler", "spider", "slurp", "curl/", "wget/", "python-requests",
    "python-urllib", "go-http-client", "zgrab", "masscan", "censys", "shodan",
    "nuclei", "nikto", "sqlmap", "nmap", "headlesschrome", "uptime", "probe"
)
PROBE_PATH_TOKENS = (
    "wp-login", "wp-admin", "wp-content", ".env", ".git", "phpmyadmin",
    "xmlrpc.php", "cgi-bin", ".php", "/etc/passwd", "boaform", "actuator"
)


def read_sysfs(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except Exception:
        return None


def run_hw_ctl(*args, timeout=15) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["sudo", "-n", HW_CTL, *args],
            capture_output=True, text=True, timeout=timeout
        )
        return (res.returncode == 0), (res.stdout.strip() or res.stderr.strip())
    except Exception as e:
        return False, str(e)


def atomic_write_json(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def format_size(size_bytes: float) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"


def get_folder_size(path: Path) -> int:
    total = 0
    try:
        for dirpath, _, filenames in os.walk(path):
            for fname in filenames:
                fp = os.path.join(dirpath, fname)
                if not os.path.islink(fp):
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
    except Exception:
        pass
    return total


def scan_modules_to_cache() -> dict:
    module_sizes = []
    project_total_bytes = 0
    for item in PROJECT_ROOT.iterdir():
        if item.is_dir() and item.name not in BLACKLIST:
            sz = get_folder_size(item)
            project_total_bytes += sz
            module_sizes.append({
                "name": item.name,
                "size_bytes": sz,
                "size_formatted": format_size(sz),
            })
    root_files = sum(
        f.stat().st_size for f in PROJECT_ROOT.iterdir()
        if f.is_file() and not f.is_symlink()
    )
    project_total_bytes += root_files
    module_sizes.sort(key=lambda x: x["size_bytes"], reverse=True)

    payload = {
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "project_total_bytes": project_total_bytes,
        "project_total_formatted": format_size(project_total_bytes),
        "modules": module_sizes,
    }
    with MODULES_LOCK:
        atomic_write_json(MODULES_CACHE_FILE, payload)
    return payload


def load_cached_modules() -> dict:
    with MODULES_LOCK:
        if MODULES_CACHE_FILE.exists():
            try:
                return json.loads(MODULES_CACHE_FILE.read_text())
            except Exception:
                pass
    return {
        "scanned_at": None,
        "project_total_bytes": None,
        "project_total_formatted": "Not scanned (cached off)",
        "modules": [],
    }


def get_uptime() -> str:
    try:
        total_seconds = float(Path("/proc/uptime").read_text().split()[0])
        days = int(total_seconds // 86400)
        hours = int((total_seconds % 86400) // 3600)
        mins = int((total_seconds % 3600) // 60)
        return f"{days}d {hours}h {mins}m" if days > 0 else f"{hours}h {mins}m"
    except Exception:
        return "Unknown"


def get_gpu_power_state() -> str:
    return read_sysfs(GPU_PM_STATUS) or "unknown"


def get_wifi_power_save() -> str:
    try:
        out = subprocess.check_output(["iw", "dev", "wlp3s0", "get", "power_save"], text=True, timeout=3)
        return out.strip().replace("Power save: ", "").upper()
    except Exception:
        return "UNKNOWN"


def get_cpu_info() -> dict:
    freqs = []
    for f in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq"):
        val = read_sysfs(f)
        if val and val.isdigit():
            freqs.append(int(val) / 1000.0)
    avg_mhz = round(sum(freqs) / len(freqs), 0) if freqs else 0

    epp = read_sysfs(Path("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference")) or "N/A"
    gov = read_sysfs(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")) or "N/A"
    max_khz = read_sysfs(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq"))
    no_turbo = read_sysfs(Path("/sys/devices/system/cpu/intel_pstate/no_turbo"))

    max_ghz = f"{int(max_khz) / 1_000_000:.2f} GHz" if max_khz and max_khz.isdigit() else "N/A"
    turbo_str = "OFF" if no_turbo == "1" else ("ON" if no_turbo == "0" else "N/A")
    mode = "eco" if (no_turbo == "1" and max_khz and int(max_khz) <= 1600000) else "full"

    return {
        "cpu_freq": f"{avg_mhz / 1000.0:.2f} GHz" if avg_mhz else "Unknown",
        "cpu_mhz": avg_mhz,
        "cpu_max_freq": max_ghz,
        "cpu_turbo": turbo_str,
        "cpu_epp": epp,
        "cpu_governor": gov,
        "cpu_mode": mode,
    }


def get_temperatures(wake_gpu: bool = False) -> dict:
    temps = {"cpu_pkg": "N/A", "gpu": "N/A", "wifi": "N/A"}
    was_suspended = (get_gpu_power_state() == "suspended")
    woke_it = False
    if wake_gpu and was_suspended:
        ok, _ = run_hw_ctl("gpu-pm", "on", timeout=4)
        if ok:
            woke_it = True
            time.sleep(0.4)

    try:
        for hwmon in Path("/sys/class/hwmon").glob("hwmon*"):
            name = read_sysfs(hwmon / "name")
            if not name:
                continue
            raw = read_sysfs(hwmon / "temp1_input")
            if name == "coretemp" and raw and raw.isdigit():
                temps["cpu_pkg"] = f"{int(raw) / 1000.0:.1f} °C"
            elif name == "amdgpu":
                if raw and raw.isdigit():
                    suffix = " (peek)" if woke_it else ""
                    temps["gpu"] = f"{int(raw) / 1000.0:.1f} °C{suffix}"
                elif get_gpu_power_state() == "suspended":
                    temps["gpu"] = "Sleeping (0W)"
                else:
                    temps["gpu"] = "N/A"
            elif "iwlwifi" in name and raw and raw.isdigit():
                temps["wifi"] = f"{int(raw) / 1000.0:.1f} °C"
    finally:
        if woke_it:
            run_hw_ctl("gpu-pm", "auto", timeout=4)

    return temps


def get_battery_status() -> str:
    try:
        for bat in Path("/sys/class/power_supply").glob("BAT*"):
            cap = read_sysfs(bat / "capacity") or "?"
            st = read_sysfs(bat / "status") or "?"
            return f"{cap}% ({st})"
    except Exception:
        pass
    return "AC Only"


def get_battery_power_w():
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        pw = read_sysfs(bat / "power_now")
        if pw and pw.isdigit():
            return round(int(pw) / 1_000_000.0, 2)
        cur = read_sysfs(bat / "current_now")
        vol = read_sysfs(bat / "voltage_now")
        if cur and vol and cur.isdigit() and vol.isdigit():
            return round((int(cur) * int(vol)) / 1_000_000_000_000.0, 2)
    return ""


def get_service_status(service_name: str) -> str:
    try:
        res = subprocess.run(["systemctl", "is-active", service_name], capture_output=True, text=True, timeout=3)
        return "active" if res.stdout.strip() == "active" else "inactive"
    except Exception:
        return "unknown"


def get_network_info() -> dict:
    net = {
        "local_ip": "Unknown",
        "tailscale_ip": "Unknown",
        "tailscale_status": "Disconnected",
        "tailscale_dns": "Unknown",
    }
    try:
        ip_out = subprocess.check_output(["ip", "-4", "-brief", "addr"], text=True, timeout=3)
        fallback_ip = None
        for line in ip_out.splitlines():
            parts = line.split()
            if len(parts) < 3:
                continue
            iface, state = parts[0], parts[1]
            ipv4_tokens = [p.split("/")[0] for p in parts[2:] if "." in p]
            if not ipv4_tokens:
                continue
            ip = ipv4_tokens[0]
            if iface == "tailscale0":
                net["tailscale_ip"] = ip
            elif iface.startswith("wl") and state == "UP":
                net["local_ip"] = ip
            elif iface != "lo" and state == "UP" and not fallback_ip:
                fallback_ip = ip

        if net["local_ip"] == "Unknown" and fallback_ip:
            net["local_ip"] = fallback_ip

        if net["local_ip"] == "Unknown":
            rt = subprocess.check_output(["ip", "-4", "route", "get", "1.1.1.1"], text=True, timeout=3)
            toks = rt.split()
            if "src" in toks:
                net["local_ip"] = toks[toks.index("src") + 1]
    except Exception:
        pass

    try:
        ts_status = subprocess.check_output(["tailscale", "status", "--json"], text=True, timeout=4)
        ts_json = json.loads(ts_status)
        net["tailscale_status"] = ts_json.get("BackendState", "Unknown")
        net["tailscale_dns"] = ts_json.get("Self", {}).get("DNSName", "").rstrip(".")
    except Exception:
        pass
    return net


def get_system_logs() -> list[str]:
    try:
        logs = subprocess.check_output(["journalctl", "-p", "3", "-xb", "-n", "6", "--no-pager"], text=True, timeout=4)
        lines = [line.strip() for line in logs.splitlines() if line.strip() and not line.startswith("░")]
        return lines[-6:] if lines else ["No critical system errors logged."]
    except Exception:
        return ["Unable to retrieve journal logs."]


def get_sda_bytes() -> tuple[int, int]:
    try:
        for line in Path("/proc/diskstats").read_text().splitlines():
            p = line.split()
            if len(p) >= 10 and p[2] == "sda":
                return int(p[5]) * 512, int(p[9]) * 512
    except Exception:
        pass
    return 0, 0


def get_ram_swap() -> dict:
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        info[k.strip()] = int(v.strip().split()[0]) * 1024
    ram_total = info.get("MemTotal", 0)
    ram_avail = info.get("MemAvailable", 0)
    ram_used = max(0, ram_total - ram_avail)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)
    return {
        "ram_total": format_size(ram_total),
        "ram_used": format_size(ram_used),
        "ram_used_mb": round(ram_used / (1024 * 1024), 1),
        "swap_used": f"{format_size(swap_used)} / {format_size(swap_total)}",
    }


def get_hdd_status(query_smart: bool = False) -> dict:
    rt_state = read_sysfs(Path("/sys/block/sda/device/power/runtime_status")) or "unknown"
    info = {"runtime_pm": rt_state, "drive_state": "—", "apm_level": "—", "load_cycles": "—", "start_stops": "—"}
    if query_smart:
        ok, out = run_hw_ctl("hdd-status", timeout=6)
        if ok:
            for line in out.splitlines():
                if "drive state is:" in line:
                    info["drive_state"] = line.split(":", 1)[1].strip()
                elif "APM_level" in line:
                    info["apm_level"] = line.split("=", 1)[1].strip()
                elif "Load_Cycle_Count" in line:
                    info["load_cycles"] = line.split()[-1]
                elif "Start_Stop_Count" in line:
                    info["start_stops"] = line.split()[-1]
    return info


def generate_stats(wake_gpu: bool = False, scan_modules: bool = False, query_smart: bool = False) -> dict:
    disk = shutil.disk_usage(PROJECT_ROOT)
    mem = get_ram_swap()
    load_1, load_5, load_15 = os.getloadavg()
    gpu_state_before = get_gpu_power_state()
    temps = get_temperatures(wake_gpu=wake_gpu)
    cpu_info = get_cpu_info()

    mod_cache = scan_modules_to_cache() if scan_modules else load_cached_modules()
    proj_bytes = mod_cache["project_total_bytes"]
    system_used_bytes = max(0, disk.used - proj_bytes) if proj_bytes is not None else None

    services = {
        "caddy": get_service_status("caddy"),
        "nba-api": get_service_status("nba-api"),
        "server-api": get_service_status("server-api"),
        "national-parks-api": get_service_status("national-parks-api"),
    }

    data = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "hardware": {
            "uptime": get_uptime(),
            "cpu_temp": temps["cpu_pkg"],
            "gpu_temp": temps["gpu"],
            "gpu_power_state": gpu_state_before,
            "wifi_temp": temps["wifi"],
            "wifi_power_save": get_wifi_power_save(),
            **cpu_info,
            "battery": get_battery_status(),
            "load_avg": f"{load_1:.2f}, {load_5:.2f}, {load_15:.2f}",
            "ram_total": mem["ram_total"],
            "ram_used": mem["ram_used"],
            "swap_used": mem["swap_used"],
            "disk_total": format_size(disk.total),
            "disk_used": format_size(disk.used),
            "disk_free": format_size(disk.free),
            "disk_percent": f"{(disk.used / disk.total) * 100:.1f}%",
            "disk_total_bytes": disk.total,
            "disk_used_bytes": disk.used,
            "disk_free_bytes": disk.free,
            "system_used_bytes": system_used_bytes,
            "system_used_formatted": format_size(system_used_bytes) if system_used_bytes is not None else "—",
            "project_total_bytes": proj_bytes,
            "project_total_formatted": mod_cache["project_total_formatted"],
            "modules_scanned_at": mod_cache["scanned_at"],
            "hdd": get_hdd_status(query_smart=query_smart),
        },
        "network": get_network_info(),
        "services": services,
        "logs": get_system_logs(),
        "modules": mod_cache["modules"],
    }

    atomic_write_json(STATS_CACHE_FILE, data)
    return data


# ---- Traffic & Visitor Log Analytics (Reads strictly from /run/caddy-logs in RAM) ----
def load_visitor_labels() -> dict:
    with LABELS_LOCK:
        if VISITOR_LABELS_FILE.exists():
            try:
                return json.loads(VISITOR_LABELS_FILE.read_text())
            except Exception:
                pass
    return {}


def save_visitor_label(ip: str, label: str):
    with LABELS_LOCK:
        labels = {}
        if VISITOR_LABELS_FILE.exists():
            try:
                labels = json.loads(VISITOR_LABELS_FILE.read_text())
            except Exception:
                pass
        if label:
            labels[ip] = label[:60]
        else:
            labels.pop(ip, None)
        atomic_write_json(VISITOR_LABELS_FILE, labels)


def read_caddy_log_lines() -> list[str]:
    files = sorted(CADDY_LOG_DIR.glob("access*.log"), key=lambda p: p.stat().st_mtime) if CADDY_LOG_DIR.exists() else []
    if not files:
        return []
    lines = []
    try:
        for fp in files[-2:]:
            lines.extend(fp.read_text(errors="replace").splitlines())
        return lines
    except PermissionError:
        ok, out = run_hw_ctl("caddy-logs", timeout=8)
        return out.splitlines() if ok and out else []
    except Exception:
        return []


def strip_port(addr: str) -> str:
    addr = (addr or "").strip()
    if not addr:
        return "Unknown"
    if addr.startswith("[") and "]" in addr:
        return addr[1:addr.index("]")]
    if addr.count(":") == 1:
        return addr.split(":", 1)[0]
    return addr


def get_header(headers: dict, name: str) -> str:
    for k, v in headers.items():
        if k.lower() == name.lower():
            if isinstance(v, list):
                return str(v[0]) if v else ""
            return str(v)
    return ""


def parse_device(ua: str) -> str:
    if not ua:
        return "Unknown"
    low = ua.lower()
    if any(tok in low for tok in BOT_UA_TOKENS):
        return "Bot / CLI"
    os_name = "Other"
    if "iphone" in low or "ipad" in low:
        os_name = "iOS"
    elif "android" in low:
        os_name = "Android"
    elif "windows" in low:
        os_name = "Windows"
    elif "macintosh" in low or "mac os" in low:
        os_name = "macOS"
    elif "linux" in low:
        os_name = "Linux"

    browser = "Browser"
    if "edg/" in low:
        browser = "Edge"
    elif "firefox/" in low:
        browser = "Firefox"
    elif "chrome/" in low or "crios/" in low:
        browser = "Chrome"
    elif "safari/" in low:
        browser = "Safari"
    return f"{os_name} {browser}"


def classify_module(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if not parts or path == "/index.html":
        return "Hub"
    top = parts[0].lower()
    mapping = {
        "nba": "NBA", "afl": "AFL", "nfl": "NFL", "nhl": "NHL", "f1": "F1",
        "inaturalist": "iNaturalist", "national-parks": "Parks",
        "apps": "Apps", "server": "Server"
    }
    return mapping.get(top, "Other")


def classify_network(ip: str) -> str:
    if ip.startswith(("192.168.", "10.", "127.")) or ip == "::1":
        return "LAN"
    if ip.startswith("100."):
        return "Tailnet"
    return "Public"


def analyze_traffic(hours: int = 24, hide_server: bool = True, hide_bots: bool = True, include_assets: bool = False) -> dict:
    raw_lines = read_caddy_log_lines()
    labels = load_visitor_labels()
    now_ts = time.time()
    cutoff = (now_ts - hours * 3600) if hours > 0 else 0

    parsed = []
    for line in raw_lines:
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        ts = ev.get("ts")
        if not isinstance(ts, (int, float)) or ts < cutoff:
            continue

        req = ev.get("request", {})
        headers = req.get("headers", {}) or {}
        xff = get_header(headers, "X-Forwarded-For")
        ip = xff.split(",")[0].strip() if xff else strip_port(req.get("remote_ip", ""))
        ts_user = get_header(headers, "Tailscale-User-Login") or get_header(headers, "Tailscale-User-Name")
        ua = get_header(headers, "User-Agent")
        device = parse_device(ua)

        uri = req.get("uri", "/")
        path = uri.split("?", 1)[0]
        status = int(ev.get("status", 0))
        size = int(ev.get("size", 0))
        dur_ms = round(float(ev.get("duration", 0)) * 1000.0, 1)

        low_path = path.lower()
        ext = os.path.splitext(low_path)[1]
        is_bot = (device == "Bot / CLI") or any(tok in low_path for tok in PROBE_PATH_TOKENS)

        if is_bot:
            kind = "bot_probe"
        elif ext == ".apk":
            kind = "download"
        elif "/api/" in low_path:
            kind = "api"
        elif ext in ASSET_EXTS:
            kind = "asset"
        elif status >= 400:
            kind = "error"
        else:
            kind = "page_view"

        parsed.append({
            "ts": ts,
            "time_str": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
            "hour_key": datetime.fromtimestamp(ts).strftime("%m-%d %H:00"),
            "ip": ip,
            "label": labels.get(ip, ""),
            "network": classify_network(ip),
            "ts_user": ts_user,
            "device": device,
            "module": classify_module(path),
            "path": path,
            "kind": kind,
            "status": status,
            "size": size,
            "dur_ms": dur_ms,
        })

    # Compute summary & aggregates
    total_bytes = sum(e["size"] for e in parsed)
    human_views = [e for e in parsed if e["kind"] == "page_view" and not (hide_server and e["module"] == "Server")]
    downloads = [e for e in parsed if e["kind"] == "download"]
    bot_probes = [e for e in parsed if e["kind"] == "bot_probe"]

    # Group sessions (30-min inactivity window per IP) for human non-bot traffic
    interactive = [e for e in parsed if e["kind"] in ("page_view", "download", "api") and not (hide_server and e["module"] == "Server")]
    interactive_sorted = sorted(interactive, key=lambda x: x["ts"])

    visitor_map = {}
    last_session_ts = {}
    total_sessions = 0

    for e in sorted(parsed, key=lambda x: x["ts"]):
        ip = e["ip"]
        if hide_bots and e["kind"] == "bot_probe":
            continue
        if hide_server and e["module"] == "Server":
            continue

        v = visitor_map.get(ip)
        if not v:
            v = {
                "ip": ip,
                "label": e["label"],
                "network": e["network"],
                "ts_user": e["ts_user"],
                "device": e["device"],
                "sessions": 0,
                "page_views": 0,
                "downloads": 0,
                "total_hits": 0,
                "bytes": 0,
                "modules": set(),
                "first_seen": e["time_str"],
                "last_seen": e["time_str"],
                "last_ts": e["ts"],
            }
            visitor_map[ip] = v

        v["total_hits"] += 1
        v["bytes"] += e["size"]
        v["last_seen"] = e["time_str"]
        v["last_ts"] = e["ts"]
        if e["ts_user"] and not v["ts_user"]:
            v["ts_user"] = e["ts_user"]
        if e["kind"] == "page_view":
            v["page_views"] += 1
            v["modules"].add(e["module"])
        elif e["kind"] == "download":
            v["downloads"] += 1
            v["modules"].add(e["module"])

        if e["kind"] in ("page_view", "download"):
            prev = last_session_ts.get(ip)
            if prev is None or (e["ts"] - prev) > 1800:
                v["sessions"] += 1
                total_sessions += 1
            last_session_ts[ip] = e["ts"]

    visitors_list = []
    for v in visitor_map.values():
        if v["page_views"] == 0 and v["downloads"] == 0 and hide_bots:
            continue
        visitors_list.append({
            "ip": v["ip"],
            "label": v["label"],
            "network": v["network"],
            "ts_user": v["ts_user"],
            "device": v["device"],
            "sessions": v["sessions"],
            "page_views": v["page_views"],
            "downloads": v["downloads"],
            "total_hits": v["total_hits"],
            "bytes_formatted": format_size(v["bytes"]),
            "modules": sorted(v["modules"]),
            "first_seen": v["first_seen"],
            "last_seen": v["last_seen"],
            "last_ts": v["last_ts"],
        })
    visitors_list.sort(key=lambda x: x["last_ts"], reverse=True)

    # Module breakdown
    mod_stats = defaultdict(lambda: {"page_views": 0, "downloads": 0, "requests": 0, "ips": set()})
    for e in parsed:
        if hide_bots and e["kind"] == "bot_probe":
            continue
        m = mod_stats[e["module"]]
        m["requests"] += 1
        if e["kind"] == "page_view":
            m["page_views"] += 1
            m["ips"].add(e["ip"])
        elif e["kind"] == "download":
            m["downloads"] += 1
            m["ips"].add(e["ip"])

    modules_out = [
        {
            "module": name,
            "page_views": s["page_views"],
            "downloads": s["downloads"],
            "unique_ips": len(s["ips"]),
            "requests": s["requests"],
        }
        for name, s in mod_stats.items()
    ]
    modules_out.sort(key=lambda x: (x["page_views"] + x["downloads"], x["requests"]), reverse=True)

    # Hourly rollup
    hourly_map = defaultdict(lambda: {"page_views": 0, "requests": 0, "bots": 0, "ips": set()})
    for e in parsed:
        h = hourly_map[e["hour_key"]]
        h["requests"] += 1
        if e["kind"] == "bot_probe":
            h["bots"] += 1
        elif e["kind"] in ("page_view", "download") and not (hide_server and e["module"] == "Server"):
            h["page_views"] += 1
            h["ips"].add(e["ip"])

    hourly_out = [
        {
            "hour": hk,
            "page_views": hv["page_views"],
            "unique_ips": len(hv["ips"]),
            "requests": hv["requests"],
            "bots": hv["bots"],
        }
        for hk, hv in sorted(hourly_map.items(), reverse=True)[:24]
    ]

    # Recent activity stream
    recent = []
    for e in reversed(parsed):
        if not include_assets and e["kind"] == "asset":
            continue
        if hide_server and e["module"] == "Server":
            continue
        if hide_bots and e["kind"] == "bot_probe":
            continue
        recent.append({
            "time": e["time_str"],
            "ip": e["ip"],
            "label": e["label"],
            "network": e["network"],
            "ts_user": e["ts_user"],
            "module": e["module"],
            "path": e["path"],
            "kind": e["kind"],
            "status": e["status"],
            "dur_ms": e["dur_ms"],
            "device": e["device"],
        })
        if len(recent) >= 150:
            break

    return {
        "summary": {
            "total_requests": len(parsed),
            "human_page_views": len(human_views),
            "apk_downloads": len(downloads),
            "unique_visitors": len({e["ip"] for e in human_views + downloads}),
            "sessions": total_sessions,
            "bot_probes": len(bot_probes),
            "bytes_served": format_size(total_bytes),
        },
        "visitors": visitors_list,
        "modules": modules_out,
        "hourly": hourly_out,
        "recent": recent,
    }


# ---- Passive 1-Hour HDD Ring Buffer Thread ----
def hdd_monitor_loop():
    prev_r, prev_w = get_sda_bytes()
    while True:
        time.sleep(15)
        cur_r, cur_w = get_sda_bytes()
        dr_kb = round(max(0, cur_r - prev_r) / 1024.0, 1)
        dw_kb = round(max(0, cur_w - prev_w) / 1024.0, 1)
        prev_r, prev_w = cur_r, cur_w
        rt_pm = read_sysfs(Path("/sys/block/sda/device/power/runtime_status")) or "unknown"
        entry = {
            "ts": datetime.now().strftime("%H:%M:%S"),
            "read_kb": dr_kb,
            "write_kb": dw_kb,
            "runtime_pm": rt_pm,
        }
        with HDD_HISTORY_LOCK:
            HDD_HISTORY.append(entry)


def get_hdd_1h_summary() -> dict:
    with HDD_HISTORY_LOCK:
        samples = list(HDD_HISTORY)
    total_r = round(sum(s["read_kb"] for s in samples) / 1024.0, 2)
    total_w = round(sum(s["write_kb"] for s in samples) / 1024.0, 2)
    active = [s for s in samples if s["read_kb"] > 0 or s["write_kb"] > 0]
    return {
        "window_samples": len(samples),
        "window_minutes": round(len(samples) * 15 / 60.0, 1),
        "total_read_mb": total_r,
        "total_write_mb": total_w,
        "active_intervals": len(active),
        "recent_events": active[-30:][::-1],
    }


# ---- 24-Hour Power & HDD Audit Logger (RAM-only /tmp/power_audit.csv) ----
def run_audit_worker(stop_event: threading.Event, total_samples: int, interval_secs: int):
    write_header = not POWER_AUDIT_CSV.exists()
    prev_r, prev_w = get_sda_bytes()

    with open(POWER_AUDIT_CSV, "a", newline="") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow([
                "timestamp", "cpu_c", "gpu_c", "wifi_c",
                "cpu_mhz", "load_1m", "ram_used_mb",
                "disk_read_mb_delta", "disk_write_mb_delta",
                "gpu_power_state", "bat_watts", "ext_conns", "top_procs"
            ])
            f.flush()

        for i in range(total_samples):
            if stop_event.is_set():
                break
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            temps = get_temperatures(wake_gpu=False)
            cpu = get_cpu_info()
            ram_mb = get_ram_swap()["ram_used_mb"]
            load_1m = round(os.getloadavg()[0], 2)
            cur_r, cur_w = get_sda_bytes()
            dr_mb = round(max(0, cur_r - prev_r) / (1024 * 1024), 2) if i > 0 else 0.0
            dw_mb = round(max(0, cur_w - prev_w) / (1024 * 1024), 2) if i > 0 else 0.0
            prev_r, prev_w = cur_r, cur_w

            try:
                ss_out = subprocess.check_output(["ss", "-tn", "state", "established"], text=True, timeout=3)
                conns = len([l for l in ss_out.splitlines()[1:] if "127.0.0.1" not in l and "[::1]" not in l])
            except Exception:
                conns = 0

            try:
                ps_out = subprocess.check_output(["ps", "-eo", "pcpu,comm", "--sort=-pcpu", "--no-headers"], text=True, timeout=3)
                top = "; ".join(f"{p.split(None,1)[1]}({p.split(None,1)[0]}%)" for p in ps_out.splitlines()[:3] if len(p.split(None,1)) == 2)
            except Exception:
                top = ""

            writer.writerow([
                now,
                temps["cpu_pkg"].replace(" °C", ""),
                temps["gpu"].replace(" °C", ""),
                temps["wifi"].replace(" °C", ""),
                cpu["cpu_mhz"], load_1m, ram_mb, dr_mb, dw_mb,
                get_gpu_power_state(), get_battery_power_w(), conns, top
            ])
            f.flush()

            with AUDIT_LOCK:
                AUDIT_STATE["samples_done"] = i + 1

            if i < total_samples - 1:
                if stop_event.wait(interval_secs):
                    break

    with AUDIT_LOCK:
        AUDIT_STATE["running"] = False


def read_audit_rows(limit: int = 50) -> list[dict]:
    if not POWER_AUDIT_CSV.exists():
        return []
    try:
        with open(POWER_AUDIT_CSV, "r", newline="") as f:
            rows = list(csv.DictReader(f))
        return rows[-limit:][::-1]
    except Exception:
        return []


# ---- Auth Helpers ----
def verify_password(password: str) -> bool:
    if not AUTH_FILE.exists():
        return False
    try:
        cfg = json.loads(AUTH_FILE.read_text())
        salt = bytes.fromhex(cfg["salt"])
        expected = bytes.fromhex(cfg["hash"])
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def create_session() -> str:
    tok = secrets.token_urlsafe(32)
    with SESSIONS_LOCK:
        SESSIONS[tok] = time.time() + 86400
    return tok


def is_authorized(headers) -> bool:
    auth = headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    tok = auth[7:].strip()
    now = time.time()
    with SESSIONS_LOCK:
        exp = SESSIONS.get(tok)
        if exp and exp > now:
            return True
        if tok in SESSIONS:
            del SESSIONS[tok]
    return False


class ServerAPIHandler(BaseHTTPRequestHandler):
    def send_json(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > 16384:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == "/server/api/stats":
            if STATS_CACHE_FILE.exists():
                try:
                    data = json.loads(STATS_CACHE_FILE.read_text())
                except Exception:
                    data = generate_stats()
            else:
                data = generate_stats()
            data["auth_configured"] = AUTH_FILE.exists()
            data["auth_valid"] = is_authorized(self.headers)
            self.send_json(200, data)

        elif parsed.path == "/server/api/refresh":
            wake_gpu = qs.get("wake", ["0"])[0] == "1"
            scan_mod = qs.get("scan", ["0"])[0] == "1"
            smart = qs.get("smart", ["0"])[0] == "1"
            if (scan_mod or smart) and not is_authorized(self.headers):
                return self.send_json(401, {"status": "error", "message": "Unlock required for disk/SMART scan."})
            try:
                data = generate_stats(wake_gpu=wake_gpu, scan_modules=scan_mod, query_smart=smart)
                data["auth_configured"] = AUTH_FILE.exists()
                data["auth_valid"] = is_authorized(self.headers)
                self.send_json(200, data)
            except Exception as e:
                self.send_json(500, {"status": "error", "message": str(e)})

        elif parsed.path == "/server/api/logs":
            with AUDIT_LOCK:
                audit_info = {
                    "running": AUDIT_STATE["running"],
                    "samples_done": AUDIT_STATE["samples_done"],
                    "total_samples": AUDIT_STATE["total_samples"],
                    "interval_secs": AUDIT_STATE["interval_secs"],
                    "started_at": AUDIT_STATE["started_at"],
                    "csv_exists": POWER_AUDIT_CSV.exists(),
                }
            self.send_json(200, {
                "hdd_1h": get_hdd_1h_summary(),
                "audit": audit_info,
                "audit_rows": read_audit_rows(50),
                "journal": get_system_logs(),
            })

        elif parsed.path == "/server/api/traffic":
            if not is_authorized(self.headers):
                return self.send_json(401, {"status": "error", "message": "Unlock controls to view visitor traffic."})
            hours = int(qs.get("hours", ["24"])[0])
            hide_server = qs.get("hide_server", ["1"])[0] == "1"
            hide_bots = qs.get("hide_bots", ["1"])[0] == "1"
            include_assets = qs.get("include_assets", ["0"])[0] == "1"
            self.send_json(200, analyze_traffic(hours=hours, hide_server=hide_server, hide_bots=hide_bots, include_assets=include_assets))

        elif parsed.path == "/server/api/audit-csv":
            if not POWER_AUDIT_CSV.exists():
                return self.send_json(404, {"status": "error", "message": "No audit CSV yet."})
            raw = POWER_AUDIT_CSV.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", 'attachment; filename="power_audit.csv"')
            self.end_headers()
            self.wfile.write(raw)

        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self.read_json_body()

        if parsed.path == "/server/api/auth/login":
            if not AUTH_FILE.exists():
                return self.send_json(503, {"status": "error", "message": "Admin password not set up yet."})
            pw = body.get("password", "")
            if verify_password(pw):
                return self.send_json(200, {"status": "ok", "token": create_session()})
            return self.send_json(401, {"status": "error", "message": "Invalid password."})

        if not AUTH_FILE.exists():
            return self.send_json(503, {"status": "error", "message": "Set server/.auth.json first."})
        if not is_authorized(self.headers):
            return self.send_json(401, {"status": "error", "message": "Unauthorized. Please unlock controls."})

        if parsed.path == "/server/api/visitor-labels":
            ip = (body.get("ip") or "").strip()
            label = (body.get("label") or "").strip()
            if not ip:
                return self.send_json(400, {"status": "error", "message": "Missing IP"})
            save_visitor_label(ip, label)
            return self.send_json(200, {"status": "ok"})

        elif parsed.path == "/server/api/cpu-mode":
            mode = body.get("mode", "")
            if mode not in ("eco", "full"):
                return self.send_json(400, {"status": "error", "message": "Invalid mode"})
            ok, msg = run_hw_ctl("cpu-mode", mode, timeout=6)
            if ok:
                data = generate_stats()
                return self.send_json(200, {"status": "ok", "mode": mode, "hardware": data["hardware"]})
            return self.send_json(500, {"status": "error", "message": msg})

        elif parsed.path == "/server/api/suspend":
            hours = body.get("hours")
            sec_map = {1: "3600", 5: "18000", 10: "36000"}
            if hours not in sec_map:
                return self.send_json(400, {"status": "error", "message": "Hours must be 1, 5, or 10."})
            ok, msg = run_hw_ctl("suspend", sec_map[hours], timeout=6)
            if ok:
                return self.send_json(200, {"status": "suspending", "hours": hours})
            return self.send_json(500, {"status": "error", "message": msg})

        elif parsed.path == "/server/api/hdd-standby":
            ok, msg = run_hw_ctl("hdd-standby", timeout=8)
            if ok:
                return self.send_json(200, {"status": "ok", "message": "Drive flushed & put into standby."})
            return self.send_json(500, {"status": "error", "message": msg})

        elif parsed.path == "/server/api/io-trace":
            ok, out = run_hw_ctl("io-trace", "10", timeout=15)
            if ok:
                try:
                    return self.send_json(200, json.loads(out))
                except Exception:
                    return self.send_json(500, {"status": "error", "message": out})
            return self.send_json(500, {"status": "error", "message": out})

        elif parsed.path == "/server/api/logger":
            action = body.get("action", "")
            with AUDIT_LOCK:
                if action == "start":
                    if AUDIT_STATE["running"]:
                        return self.send_json(200, {"status": "already_running"})
                    if body.get("reset") and POWER_AUDIT_CSV.exists():
                        POWER_AUDIT_CSV.unlink()
                    ev = threading.Event()
                    AUDIT_STATE.update({
                        "running": True,
                        "samples_done": 0,
                        "total_samples": 144,
                        "interval_secs": 600,
                        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "stop_event": ev,
                    })
                    t = threading.Thread(target=run_audit_worker, args=(ev, 144, 600), daemon=True)
                    t.start()
                    return self.send_json(200, {"status": "started"})
                elif action == "stop":
                    if AUDIT_STATE["running"] and AUDIT_STATE["stop_event"]:
                        AUDIT_STATE["stop_event"].set()
                    AUDIT_STATE["running"] = False
                    return self.send_json(200, {"status": "stopped"})
                else:
                    return self.send_json(400, {"status": "error", "message": "Invalid logger action"})

        else:
            self.send_json(404, {"status": "error", "message": "Not found"})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=hdd_monitor_loop, daemon=True).start()
    generate_stats(wake_gpu=False, scan_modules=False, query_smart=False)
    server = ThreadingHTTPServer(("127.0.0.1", 8002), ServerAPIHandler)
    print("Server API running on port 8002...")
    server.serve_forever()