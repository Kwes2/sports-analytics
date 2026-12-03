window.AFL = (function () {
    const STAT_OFFSET = 13; // [p, m, d, t, o, v, h, f, res, mar, r_eos, r_std, r_r20, ...stats]
    const params = new URLSearchParams(window.location.search);
    const comp = params.get("comp") === "aflw" ? "aflw" : "aflm";
    const dataBase = comp === "aflw" ? "./data/web_aflw" : "./data/web";

    const seasonCache = new Map();
    const matchCache = new Map();
    let cacheTag = "";

    function getComp() { return comp; }
    function compQuery(prefix = "?") { return comp === "aflw" ? `${prefix}comp=aflw` : ""; }

    function renderNav(activeTab) {
        const headerEl = document.getElementById("aflHeader");
        if (!headerEl) return;
        const q = compQuery("?");
        const tabs = [
            { id: "players", label: "Players & Splits", href: `./index.html${q}` },
            { id: "splits", label: "Top vs Bottom & Consistency", href: `./splits.html${q}` },
            { id: "game_finder", label: "Game Finder", href: `./afl_game_finder.html${q}` },
            { id: "teams", label: "Clubs & Ladder", href: `./teams.html${q}` },
            { id: "schedule", label: "Schedule & Box Scores", href: `./schedule.html${q}` },
        ];
        const linksHtml = tabs.map(t =>
            `<a href="${t.href}" class="${t.id === activeTab ? "active" : ""}">${t.label}</a>`
        ).join("");

        const selfPath = window.location.pathname.split("/").pop() || "index.html";
        const restParams = new URLSearchParams(window.location.search);
        restParams.delete("comp");
        const extra = restParams.toString();
        const aflmUrl = `${selfPath}${extra ? "?" + extra : ""}`;
        const aflwUrl = `${selfPath}?comp=aflw${extra ? "&" + extra : ""}`;

        headerEl.innerHTML = `
            <header>
                <div class="sport-nav">
                    <a href="../">Home</a>
                    <a href="./" class="active">AFL</a>
                    <a href="../nfl/">NFL</a>
                    <a href="../nba/">NBA</a>
                    <a href="../nhl/">NHL</a>
                    <a href="../f1/">F1</a>
                </div>
            </header>
            <div class="sub-nav">
                <div class="sub-nav-links">${linksHtml}</div>
                <div class="comp-switch">
                    <span>League:</span>
                    <a href="${aflmUrl}" class="${comp === "aflm" ? "active" : ""}">AFLM</a>
                    <a href="${aflwUrl}" class="${comp === "aflw" ? "active" : ""}">AFLW</a>
                </div>
            </div>
        `;
    }

    function escapeHtml(str) {
        return String(str ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function calcAge(dobStr, refDateStr) {
        if (!dobStr) return null;
        const dob = Date.parse(dobStr);
        const ref = Date.parse(refDateStr);
        if (Number.isNaN(dob) || Number.isNaN(ref)) return null;
        return (ref - dob) / (1000 * 60 * 60 * 24 * 365.25);
    }

    function getOppRank(row, method) {
        if (method === "eos") return row[10];
        if (method === "std") return row[11];
        return row[12]; // r20 default
    }

    function matchesTier(rank, nTeams, tier) {
        if (tier === "all") return true;
        if (rank === null || rank === undefined || !nTeams) return false;
        if (tier === "top4") return rank <= 4;
        if (tier === "top6") return rank <= 6;
        if (tier === "top8") return rank <= 8;
        if (tier === "bot4") return rank > (nTeams - 4);
        if (tier === "bot6") return rank > (nTeams - 6);
        if (tier === "bot8") return rank > (nTeams - 8);
        if (tier === "bot10") return rank > (nTeams - 10);
        return true;
    }

    async function loadCore() {
        const metaRes = await fetch(`${dataBase}/meta.json`, { cache: "no-store" });
        if (!metaRes.ok) throw new Error(`Could not load ${dataBase}/meta.json`);
        const meta = await metaRes.json();
        if (meta.schema_version !== 4) {
            throw new Error("Web dataset needs rebuild. Run 'python afl/scripts/build_web_data.py' and push afl/data/web/.");
        }
        cacheTag = meta.built_at ? `?v=${encodeURIComponent(meta.built_at)}` : "";

        const [statRes, playersRes] = await Promise.all([
            fetch(`./data/web/StatDetails.json${cacheTag}`),
            fetch(`${dataBase}/players.json${cacheTag}`),
        ]);
        const columns = await statRes.json();
        const players = await playersRes.json();
        return { meta, columns, players };
    }

    async function loadSeasonStats(year) {
        if (seasonCache.has(year)) return seasonCache.get(year);
        const res = await fetch(`${dataBase}/stats_${year}.json${cacheTag}`);
        if (!res.ok) throw new Error(`Failed to load stats_${year}.json`);
        const data = await res.json();
        seasonCache.set(year, data);
        return data;
    }

    async function loadSeasonMatches(year) {
        if (matchCache.has(year)) return matchCache.get(year);
        const res = await fetch(`${dataBase}/matches_${year}.json${cacheTag}`);
        if (!res.ok) throw new Error(`Failed to load matches_${year}.json`);
        const data = await res.json();
        matchCache.set(year, data);
        return data;
    }

    function bindTooltipEvents(container, colByKey) {
        let tooltip = document.getElementById("statTooltip");
        if (!tooltip) {
            tooltip = document.createElement("div");
            tooltip.id = "statTooltip";
            document.body.appendChild(tooltip);
        }

        function move(e) {
            const pad = 14;
            let left = e.clientX + pad;
            let top = e.clientY + pad;
            const rect = tooltip.getBoundingClientRect();
            if (left + rect.width > window.innerWidth - 10) left = Math.max(10, e.clientX - rect.width - pad);
            if (top + rect.height > window.innerHeight - 10) top = Math.max(10, e.clientY - rect.height - pad);
            tooltip.style.left = `${left}px`;
            tooltip.style.top = `${top}px`;
        }

        container.querySelectorAll("th[data-key]").forEach(th => {
            const colDef = colByKey.get(th.dataset.key);
            if (!colDef) return;
            th.addEventListener("mouseenter", e => {
                let dirHtml = '<div class="tt-dir dir-neutral">Context / Role Dependent</div>';
                if (colDef.better === "higher") dirHtml = '<div class="tt-dir dir-higher">&#9650; Higher is better</div>';
                else if (colDef.better === "lower") dirHtml = '<div class="tt-dir dir-lower">&#9660; Lower is better</div>';
                tooltip.innerHTML = `<div class="tt-title">${escapeHtml(colDef.label)} (${escapeHtml(colDef.category)})</div>${dirHtml}<div>${escapeHtml(colDef.tooltip)}</div>`;
                tooltip.style.display = "block";
                move(e);
            });
            th.addEventListener("mousemove", move);
            th.addEventListener("mouseleave", () => { tooltip.style.display = "none"; });
        });
    }

    function downloadCsv(filename, headers, rows) {
        const lines = [headers.map(h => `"${String(h).replace(/"/g, '""')}"`).join(",")];
        for (const r of rows) {
            lines.push(r.map(v => {
                if (v === null || v === undefined || v === "") return "";
                if (typeof v === "number") return String(v);
                return `"${String(v).replace(/"/g, '""')}"`;
            }).join(","));
        }
        const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        a.click();
        URL.revokeObjectURL(url);
    }

    return {
        STAT_OFFSET,
        getComp,
        compQuery,
        renderNav,
        escapeHtml,
        calcAge,
        getOppRank,
        matchesTier,
        loadCore,
        loadSeasonStats,
        loadSeasonMatches,
        bindTooltipEvents,
        downloadCsv,
    };
})();