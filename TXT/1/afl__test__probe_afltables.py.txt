from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

TEST_DIR = Path(__file__).resolve().parent
CACHE_DIR = TEST_DIR / "raw_html"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {"User-Agent": "StatsWebsiteResearch/1.0 (personal analytics project)"}


def fetch_cached(url: str, filename: str) -> str:
    p = CACHE_DIR / filename
    if p.exists():
        return p.read_text(encoding="utf-8", errors="replace")
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    p.write_text(r.text, encoding="utf-8")
    return r.text


def main() -> None:
    season_url = "https://afltables.com/afl/seas/2025.html"
    season_html = fetch_cached(season_url, "seas_2025.html")
    soup = BeautifulSoup(season_html, "lxml")

    game_links = []
    for a in soup.find_all("a", href=True):
        if "stats/games/" in a["href"]:
            game_links.append(urljoin(season_url, a["href"]))
    game_links = list(dict.fromkeys(game_links))

    print(f"Found {len(game_links)} match links on 2025.html")
    print("Sample link:", game_links[0])

    # Inspect the first match page
    match_html = fetch_cached(game_links[0], "sample_match_2025.html")
    msoup = BeautifulSoup(match_html, "lxml")
    tables = msoup.find_all("table")
    print(f"\nMatch page has {len(tables)} <table> elements:")

    for idx, tbl in enumerate(tables):
        rows = tbl.find_all("tr")
        preview = []
        for tr in rows[:4]:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            preview.append(cells)
        print(f"\n--- Table {idx} ({len(rows)} rows) ---")
        for row in preview:
            print(" ", row[:10])


if __name__ == "__main__":
    main()