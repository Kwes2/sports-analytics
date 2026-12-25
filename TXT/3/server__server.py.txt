import os
import json
import time
import shutil
import subprocess
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

PROJECT_ROOT = Path("/home/kaiden/sports-analytics")

# Blacklist of directories to ignore when listing top-level modules
BLACKLIST = {".git", "__pycache__", ".vscode", ".pytest_cache", ".idea"}

GPU_PM_CTRL = Path("/sys/class/drm/card0/device/power/control")
GPU_PM_STATUS = Path("/sys/class/drm/card0/device/power/runtime_status")


def read_sysfs(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except Exception:
        return None


def get_folder_size(path):
    total_size = 0
    try:
        for dirpath, dirnames, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                if not os.path.islink(fp):
                    total_size += os.path.getsize(fp)
    except Exception:
        pass
    return total_size


def format_size(size_bytes):
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"


def get_uptime():
    try:
        with open("/proc/uptime", "r") as f:
            total_seconds = float(f.readline().split()[0])
            days = int(total_seconds // (24 * 3600))
            hours = int((total_seconds % (24 * 3600)) // 3600)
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


def get_cpu_epp() -> str:
    return read_sysfs(Path("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference")) or "N/A"


def set_gpu_pm(mode: str) -> bool:
    """Attempts to toggle card0 runtime PM control ('on' or 'auto')."""
    try:
        subprocess.run(
            ["sudo", "-n", "tee", str(GPU_PM_CTRL)],
            input=f"{mode}\n", text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=3, check=True
        )
        return True
    except Exception:
        return False


def get_temperatures(wake_gpu: bool = False):
    temps = {"cpu_pkg": "N/A", "gpu": "N/A", "wifi": "N/A"}

    was_suspended = (get_gpu_power_state() == "suspended")
    woke_it = False
    if wake_gpu and was_suspended:
        if set_gpu_pm("on"):
            woke_it = True
            time.sleep(0.4)  # Give amdgpu a moment to resume sensors

    try:
        for hwmon in Path("/sys/class/hwmon").glob("hwmon*"):
            name = read_sysfs(hwmon / "name")
            if not name:
                continue

            # Wrap EACH sensor independently so a suspended GPU doesn't block Wi-Fi/CPU!
            if name == "coretemp":
                raw = read_sysfs(hwmon / "temp1_input")
                if raw and raw.isdigit():
                    temps["cpu_pkg"] = f"{int(raw) / 1000.0:.1f} °C"
            elif name == "amdgpu":
                raw = read_sysfs(hwmon / "temp1_input")
                if raw and raw.isdigit():
                    suffix = " (peek)" if woke_it else ""
                    temps["gpu"] = f"{int(raw) / 1000.0:.1f} °C{suffix}"
                elif get_gpu_power_state() == "suspended":
                    temps["gpu"] = "Sleeping (0W)"
                else:
                    temps["gpu"] = "N/A"
            elif "iwlwifi" in name:
                raw = read_sysfs(hwmon / "temp1_input")
                if raw and raw.isdigit():
                    temps["wifi"] = f"{int(raw) / 1000.0:.1f} °C"
    finally:
        # Immediately put GPU back into auto-sleep!
        if woke_it:
            set_gpu_pm("auto")

    return temps


def get_cpu_freq():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if "cpu MHz" in line:
                    mhz = float(line.split(":")[1].strip())
                    return f"{mhz / 1000.0:.2f} GHz"
    except Exception:
        pass
    return "Unknown"


def get_battery_status():
    try:
        for bat in Path("/sys/class/power_supply").glob("BAT*"):
            capacity = (bat / "capacity").read_text().strip()
            status = (bat / "status").read_text().strip()
            return f"{capacity}% ({status})"
    except Exception:
        pass
    return "AC Only"


def get_service_status(service_name):
    try:
        res = subprocess.run(["systemctl", "is-active", service_name], capture_output=True, text=True)
        return "active" if res.stdout.strip() == "active" else "inactive"
    except Exception:
        return "unknown"


def get_network_info():
    net = {"local_ip": "Unknown", "tailscale_ip": "Unknown", "tailscale_status": "Disconnected", "tailscale_dns": "Unknown"}
    try:
        ip_out = subprocess.check_output(["ip", "-brief", "addr"], text=True)
        for line in ip_out.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                iface, state, ip = parts[0], parts[1], parts[2]
                if iface.startswith("wl") and state == "UP":
                    net["local_ip"] = ip.split("/")[0]
                elif iface == "tailscale0":
                    net["tailscale_ip"] = ip.split("/")[0]

        ts_status = subprocess.check_output(["tailscale", "status", "--json"], text=True)
        ts_json = json.loads(ts_status)
        net["tailscale_status"] = ts_json.get("BackendState", "Unknown")
        net["tailscale_dns"] = ts_json.get("Self", {}).get("DNSName", "").rstrip(".")
    except Exception:
        pass
    return net


def get_system_logs():
    try:
        logs = subprocess.check_output(["journalctl", "-p", "3", "-xb", "-n", "4", "--no-pager"], text=True)
        lines = [line.strip() for line in logs.splitlines() if line.strip() and not line.startswith("░")]
        return lines[-4:] if lines else ["No critical system errors logged."]
    except Exception:
        return ["Unable to retrieve journal logs."]


def generate_stats(wake_gpu: bool = False):
    disk = shutil.disk_usage(PROJECT_ROOT)

    free_output = subprocess.check_output(['free', '-b']).decode('utf-8').splitlines()
    mem_line = free_output[1].split()
    swap_line = free_output[2].split()

    total_ram = int(mem_line[1])
    used_ram = int(mem_line[2])
    total_swap = int(swap_line[1])
    used_swap = int(swap_line[2])

    load_1, load_5, load_15 = os.getloadavg()
    gpu_state_before = get_gpu_power_state()
    temps = get_temperatures(wake_gpu=wake_gpu)

    module_sizes = []
    project_total_bytes = 0

    for item in PROJECT_ROOT.iterdir():
        if item.is_dir() and item.name not in BLACKLIST:
            size_bytes = get_folder_size(item)
            project_total_bytes += size_bytes
            module_sizes.append({
                "name": item.name,
                "size_bytes": size_bytes,
                "size_formatted": format_size(size_bytes)
            })

    root_files_bytes = sum(f.stat().st_size for f in PROJECT_ROOT.iterdir() if f.is_file() and not f.is_symlink())
    project_total_bytes += root_files_bytes
    system_used_bytes = max(0, disk.used - project_total_bytes)
    module_sizes.sort(key=lambda x: x['size_bytes'], reverse=True)

    services = {
        "caddy": get_service_status("caddy"),
        "nba-api": get_service_status("nba-api"),
        "server-api": get_service_status("server-api"),
        "national-parks-api": get_service_status("national-parks-api")
    }

    data = {
        "hardware": {
            "uptime": get_uptime(),
            "cpu_temp": temps["cpu_pkg"],
            "gpu_temp": temps["gpu"],
            "gpu_power_state": gpu_state_before,
            "wifi_temp": temps["wifi"],
            "wifi_power_save": get_wifi_power_save(),
            "cpu_freq": get_cpu_freq(),
            "cpu_epp": get_cpu_epp(),
            "battery": get_battery_status(),
            "load_avg": f"{load_1:.2f}, {load_5:.2f}, {load_15:.2f}",
            "ram_total": format_size(total_ram),
            "ram_used": format_size(used_ram),
            "swap_used": f"{format_size(used_swap)} / {format_size(total_swap)}",
            "disk_total": format_size(disk.total),
            "disk_used": format_size(disk.used),
            "disk_free": format_size(disk.free),
            "disk_percent": f"{(disk.used / disk.total) * 100:.1f}%",
            "disk_total_bytes": disk.total,
            "disk_used_bytes": disk.used,
            "disk_free_bytes": disk.free,
            "system_used_bytes": system_used_bytes,
            "system_used_formatted": format_size(system_used_bytes),
            "project_total_bytes": project_total_bytes,
            "project_total_formatted": format_size(project_total_bytes)
        },
        "network": get_network_info(),
        "services": services,
        "logs": get_system_logs(),
        "modules": module_sizes
    }

    json_path = PROJECT_ROOT / "server" / "stats.json"
    temp_path = json_path.with_suffix(".tmp")
    with open(temp_path, "w") as f:
        json.dump(data, f, indent=4)
    os.replace(temp_path, json_path)


class ServerAPIHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == '/server/api/refresh':
            qs = parse_qs(parsed.query)
            wake_gpu = qs.get("wake", ["0"])[0] == "1"
            try:
                generate_stats(wake_gpu=wake_gpu)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success"}).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode('utf-8'))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    generate_stats(wake_gpu=False)
    server = HTTPServer(('127.0.0.1', 8002), ServerAPIHandler)
    print("Server API running on port 8002...")
    server.serve_forever()