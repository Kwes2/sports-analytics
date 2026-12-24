import os
import json
import shutil
import subprocess
from pathlib import Path

PROJECT_ROOT = Path("/home/kaiden/sports-analytics")

def get_folder_size(path):
    """Calculates total size of a folder in bytes."""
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
    """Converts bytes to human readable string."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"

def get_system_stats():
    # Disk Root Usage
    disk = shutil.disk_usage(PROJECT_ROOT)
    
    # RAM Usage via free command
    free_output = subprocess.check_output(['free', '-b']).decode('utf-8').splitlines()
    mem_line = free_output[1].split()
    total_ram = int(mem_line[1])
    used_ram = int(mem_line[2])
    
    # CPU Model
    cpu_model = "Unknown"
    with open("/proc/cpuinfo") as f:
        for line in f:
            if "model name" in line:
                cpu_model = line.split(":")[1].strip()
                break

    # Module Sizes
    modules = ['nba', 'afl', 'nfl', 'nhl', 'f1', 'inaturalist', '.venv']
    module_sizes = []
    for mod in modules:
        mod_path = PROJECT_ROOT / mod
        if mod_path.exists():
            size_bytes = get_folder_size(mod_path)
            module_sizes.append({
                "name": mod,
                "size_bytes": size_bytes,
                "size_formatted": format_size(size_bytes)
            })

    data = {
        "hardware": {
            "cpu": cpu_model,
            "ram_total": format_size(total_ram),
            "ram_used": format_size(used_ram),
            "disk_total": format_size(disk.total),
            "disk_used": format_size(disk.used),
            "disk_free": format_size(disk.free),
            "disk_percent": f"{(disk.used / disk.total) * 100:.1f}%"
        },
        "modules": module_sizes
    }
    
    # Atomic write
    json_path = PROJECT_ROOT / "server" / "stats.json"
    temp_path = json_path.with_suffix(".tmp")
    with open(temp_path, "w") as f:
        json.dump(data, f, indent=4)
    os.replace(temp_path, json_path)
    print("Stats updated successfully.")

if __name__ == "__main__":
    get_system_stats()