### Project & Server Architecture Context
I am self-hosting a multi-module analytics & tools hub on an Ubuntu Server laptop (4GB RAM + 8GB Swap, Python 3 `.venv` at `/home/kaiden/sports-analytics/.venv`).

**Routing & Isolation Architecture:**
1. **Caddy (Port 8000)** is the root web server and reverse proxy, exposed publicly via Tailscale Funnel (`https://kaidenserver.tail02f01a.ts.net/`).
2. Caddy serves all static files (`.html`, `.css`, `.js`, `.json`) automatically from `/home/kaiden/sports-analytics/`.
3. **100% Module Isolation Rule:** Every module lives strictly in its own folder (e.g., `/inaturalist/`, `/nba/`, `/afl/`). Modules MUST remain completely unaware of each other—do not share backend files, imports, or state across modules.

**Port Registry (if a Python backend is required):**
- `8000`: Caddy (Root Proxy & Static File Server)
- `8001`: `nba/server.py` (`/nba/api/*`)
- Next available internal port: `8002` (bind to `127.0.0.1`)

**Development Rules for This New Module (`/<module_name>/`):**
- **Frontend:** Keep it bare-bones, fast, vanilla HTML/CSS/JS (no Node/React build steps). Match the clean tabular aesthetic of the existing site. Include the global `<header><div class="sport-nav">` using relative links (`../nba/`, `../afl/`, etc.).
- **Backend (only if dynamic APIs are needed):** Run an isolated Python server (e.g., `ThreadingHTTPServer` or FastAPI) inside `/<module_name>/server.py` bound to `127.0.0.1:<port>`, handling routes `/<module_name>/api/*`. Tell me the `handle /<module_name>/api/*` block to add to `/etc/caddy/Caddyfile` and the `systemd` unit file to keep it running 24/7.
- **Static-First Preferred:** If the tool can just output static `.json` files periodically via a script, do that instead of running a persistent backend.
- **Memory & File Safety:** Keep RAM usage low (under ~500MB per task). Always write `.json` outputs atomically (write to `.tmp` then `os.replace`) so Caddy never serves half-written files.