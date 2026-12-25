import os
import shutil
from pathlib import Path

# ==========================================
# HARDCODED CONFIGURATION
# ==========================================
PROJECT_ROOT = Path("/home/kaiden/sports-analytics")

# Folders to scan recursively (relative to PROJECT_ROOT)
FOLDERS_TO_INCLUDE = [
    "server",
]

# Folders/patterns to skip entirely
FOLDERS_TO_EXCLUDE = [
    "afl/data",
]

# File extensions to include (include the dot, case-insensitive)
FILE_TYPES_TO_INCLUDE = [
    ".py",
    ".html",
    ".js",
    ".css",
    ".json"
]

OUTPUT_BASE_DIR = PROJECT_ROOT / "TXT"

# ==========================================
# SCRIPT LOGIC
# ==========================================
def get_next_run_dir(base_dir: Path) -> Path:
    """Finds the next integer folder (1, 2, 3...) inside TXT/"""
    base_dir.mkdir(parents=True, exist_ok=True)
    existing_runs = []
    for item in base_dir.iterdir():
        if item.is_dir() and item.name.isdigit():
            existing_runs.append(int(item.name))
    
    next_id = max(existing_runs, default=0) + 1
    run_dir = base_dir / str(next_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir

def should_exclude(dir_path: Path) -> bool:
    """Checks if any part of the path matches excluded folder names."""
    for part in dir_path.parts:
        if part in FOLDERS_TO_EXCLUDE:
            return True
    return False

def run():
    run_dir = get_next_run_dir(OUTPUT_BASE_DIR)
    print(f"=== Starting Export to: {run_dir} ===")

    files_exported = 0

    for folder_name in FOLDERS_TO_INCLUDE:
        target_dir = PROJECT_ROOT / folder_name
        if not target_dir.exists():
            print(f"Warning: Directory '{folder_name}' not found. Skipping.")
            continue

        for root, dirs, files in os.walk(target_dir):
            root_path = Path(root)

            # Prune excluded directories in-place so os.walk doesn't descend into them
            dirs[:] = [d for d in dirs if d not in FOLDERS_TO_EXCLUDE]

            for file in files:
                file_path = root_path / file
                rel_path = file_path.relative_to(PROJECT_ROOT)

                # Check extension
                if file_path.suffix.lower() not in FILE_TYPES_TO_INCLUDE:
                    continue

                # Encode the path into the filename (e.g. afl/pipelines/build.py -> afl__pipelines__build.py.txt)
                # Replacing slashes with double underscores keeps the hierarchy clear and valid on disk
                safe_name = str(rel_path).replace(os.sep, "__") + ".txt"
                dest_path = run_dir / safe_name

                # Copy file content
                try:
                    shutil.copyfile(file_path, dest_path)
                    files_exported += 1
                    print(f"  Exported: {rel_path} -> {safe_name}")
                except Exception as e:
                    print(f"  Error copying {rel_path}: {e}")

    print(f"\nDone! Successfully exported {files_exported} files to {run_dir}")

if __name__ == "__main__":
    run()