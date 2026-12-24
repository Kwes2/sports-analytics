import os
import time
import csv
import subprocess
from datetime import datetime
from pathlib import Path

# Write to /tmp (tmpfs in RAM) so the logger NEVER spins up the HDD!
LOG_FILE = Path("/tmp/power_audit.csv")
INTERVAL_SECS = 600  # 10 minutes
TOTAL_SAMPLES = 144  # 24 hours (144 * 10m = 1440m)

def read_text(path: Path, default="N/A"):
    try:
        return path.read_text().strip()
    except Exception:
        return default

def get_temps():
    temps = {"cpu_c": "", "gpu_c": "", "wifi_c": ""}
    for hwmon in Path("/sys/class/hwmon").glob("hwmon*"):
        name = read_text(hwmon / "name", "")
        t_raw = read_text(hwmon / "temp1_input", "")
        if not t_raw.isdigit():
            continue
        val = round(int(t_raw) / 1000.0, 1)
        if name == "coretemp":
            temps["cpu_c"] = val
        elif name == "amdgpu":
            temps["gpu_c"] = val
        elif "iwlwifi" in name:
            temps["wifi_c"] = val
    return temps

def get_cpu_mhz():
    # Average current MHz across cores from scaling_cur_freq (doesn't touch disk)
    freqs = []
    for f in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq"):
        val = read_text(f, "")
        if val.isdigit():
            freqs.append(int(val) / 1000.0)
    return round(sum(freqs) / len(freqs), 0) if freqs else 0

def get_disk_sectors():
    # Read /proc/diskstats for sda (sectors read, sectors written)
    try:
        for line in Path("/proc/diskstats").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 10 and parts[2] == "sda":
                return int(parts[5]), int(parts[9])
    except Exception:
        pass
    return 0, 0

def get_ram_used_mb():
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            info[k.strip()] = int(v.strip().split()[0])
        used_kb = info["MemTotal"] - info["MemAvailable"]
        return round(used_kb / 1024.0, 1)
    except Exception:
        return 0

def get_gpu_state():
    for d in Path("/sys/class/drm").glob("card*/device"):
        if read_text(d / "vendor", "") == "0x1002":  # AMD
            return read_text(d / "power/runtime_status", "N/A")
    return "N/A"

def get_top_procs():
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pcpu,comm", "--sort=-pcpu", "--no-headers"],
            text=True, timeout=5
        )
        top = []
        for line in out.splitlines()[:3]:
            parts = line.split(None, 1)
            if len(parts) == 2:
                top.append(f"{parts[1]}({parts[0]}%)")
        return "; ".join(top)
    except Exception:
        return ""

def get_active_web_conns():
    try:
        out = subprocess.check_output(
            ["ss", "-tn", "state", "established"],
            text=True, timeout=5
        )
        # Count non-localhost established connections
        conns = [l for l in out.splitlines()[1:] if "127.0.0.1" not in l and "[::1]" not in l]
        return len(conns)
    except Exception:
        return 0

def get_battery_power_w():
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        pw = read_text(bat / "power_now", "")
        if pw.isdigit():
            return round(int(pw) / 1_000_000.0, 2)
        cur = read_text(bat / "current_now", "")
        vol = read_text(bat / "voltage_now", "")
        if cur.isdigit() and vol.isdigit():
            return round((int(cur) * int(vol)) / 1_000_000_000_000.0, 2)
    return ""

def main():
    write_header = not LOG_FILE.exists()
    prev_r, prev_w = get_disk_sectors()

    with open(LOG_FILE, "a", newline="") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow([
                "timestamp", "cpu_c", "gpu_c", "wifi_c",
                "cpu_mhz", "load_1m", "ram_used_mb",
                "disk_read_mb_delta", "disk_write_mb_delta",
                "gpu_power_state", "bat_watts", "ext_conns", "top_procs"
            ])
            f.flush()

        for i in range(TOTAL_SAMPLES):
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            temps = get_temps()
            mhz = get_cpu_mhz()
            load_1m = round(os.getloadavg()[0], 2)
            ram_mb = get_ram_used_mb()
            cur_r, cur_w = get_disk_sectors()

            # Sectors are 512 bytes each
            dr_mb = round(((cur_r - prev_r) * 512) / (1024 * 1024), 2) if i > 0 else 0.0
            dw_mb = round(((cur_w - prev_w) * 512) / (1024 * 1024), 2) if i > 0 else 0.0
            prev_r, prev_w = cur_r, cur_w

            gpu_state = get_gpu_state()
            watts = get_battery_power_w()
            conns = get_active_web_conns()
            top = get_top_procs()

            writer.writerow([
                now, temps["cpu_c"], temps["gpu_c"], temps["wifi_c"],
                mhz, load_1m, ram_mb, dr_mb, dw_mb,
                gpu_state, watts, conns, top
            ])
            f.flush()

            if i < TOTAL_SAMPLES - 1:
                time.sleep(INTERVAL_SECS)

if __name__ == "__main__":
    main()