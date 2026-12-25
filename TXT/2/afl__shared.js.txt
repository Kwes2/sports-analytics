window.AFL = (function () {
    const STAT_OFFSET = 13; // [p, m, d, t, o, v, h, f, res, mar, r_eos, r_std, r_r20, ...stats]
    const CUSTOM_STATS_KEY = "afl_custom_stats_v1";
    const params = new URLSearchParams(window.location.search);
    const comp = params.get("comp") === "aflw" ? "aflw" : "aflm";
    const dataBase = comp === "aflw" ? "./data/web_aflw" : "./data/web";

    const seasonCache = new Map();
    const matchCache = new Map();
    let cacheTag = "";

    const TEAM_ALIASES = {
        "GWS Giants": "GWS GIANTS",
        "Greater Western Sydney": "GWS GIANTS",
        "Gold Coast Suns": "Gold Coast SUNS",
        "Gold Coast": "Gold Coast SUNS",
        "Adelaide": "Adelaide Crows",
        "Geelong": "Geelong Cats",
        "Sydney": "Sydney Swans",
        "West Coast": "West Coast Eagles",
        "Footscray": "Western Bulldogs",
        "Kangaroos": "North Melbourne",
        "South Melbourne": "Sydney Swans",
        "Brisbane Bears": "Brisbane Lions",
    };

    function normTeam(name) {
        const s = String(name || "").trim();
        return TEAM_ALIASES[s] || s;
    }

    function getComp() { return comp; }
    function compQuery(prefix = "?") { return comp === "aflw" ? `${prefix}comp=aflw` : ""; }

    function renderNav(activeTab) {
        const headerEl = document.getElementById("aflHeader");
        if (!headerEl) return;
        const q = compQuery("?");

        const ADVANCED_IDS = new Set(["advanced", "compare", "splits", "game_finder", "tactics"]);
        const isAdvanced = ADVANCED_IDS.has(activeTab);

        const pillars = [
            { id: "players", label: "Players", href: `./index.html${q}` },
            { id: "teams", label: "Teams", href: `./teams.html${q}` },
            { id: "schedule", label: "Matches", href: `./schedule.html${q}` },
            { id: "lists", label: "Team Lists", href: `./lists.html${q}` },
            { id: "ratings", label: "Ratings", href: `./ratings.html${q}` },
            { id: "advanced", label: "Advanced", href: `./compare.html${q}` },
        ];

        const advancedTabs = [
            { id: "compare", label: "Player Compare", href: `./compare.html${q}` },
            { id: "splits", label: "Splits & Consistency", href: `./splits.html${q}` },
            { id: "game_finder", label: "Game Finder", href: `./game_finder.html${q}` },
            { id: "tactics", label: "Strategies & Tactics", href: `./tactics.html${q}` },
        ];

        const linksHtml = pillars.map(t => {
            const active = (t.id === activeTab) || (t.id === "advanced" && isAdvanced);
            return `<a href="${t.href}" class="${active ? "active" : ""}">${t.label}</a>`;
        }).join("");

        const advBarHtml = isAdvanced ? `
            <div class="adv-sub-nav">
                <span class="adv-label">Advanced:</span>
                ${advancedTabs.map(t =>
                    `<a href="${t.href}" class="${t.id === activeTab ? "active" : ""}">${t.label}</a>`
                ).join("")}
            </div>
        ` : "";

        const selfPath = window.location.pathname.split("/").pop() || "index.html";
        const restParams = new URLSearchParams(window.location.search);
        restParams.delete("comp");
        const extra = restParams.toString();
        const aflmUrl = `${selfPath}${extra ? "?" + extra : ""}`;
        const aflwUrl = `${selfPath}?comp=aflw${extra ? "&" + extra : ""}`;

        headerEl.innerHTML = `
            <header>
                <div class="sport-nav">
                    <a href="../" class="home-link">&larr; Home</a>
                    <span class="module-title">AFL Reference</span>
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
            ${advBarHtml}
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
        return row[12];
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

    function getCustomStats() {
        try {
            const raw = localStorage.getItem(CUSTOM_STATS_KEY);
            return raw ? JSON.parse(raw) : [];
        } catch {
            return [];
        }
    }

    function saveCustomStats(list) {
        localStorage.setItem(CUSTOM_STATS_KEY, JSON.stringify(list));
    }

    function customStatToColDef(cs) {
        const isCounting = (cs.op === "+" || cs.op === "-");
        return {
            key: cs.key,
            label: cs.label,
            group: "avg",
            category: "Custom Stats",
            align: "right",
            type: "num",
            decimals: isCounting ? 1 : 2,
            isRate: !isCounting,
            isPct: false,
            custom: true,
            a: cs.a,
            op: cs.op,
            b: cs.b,
            better: "higher",
            tooltip: `Custom formula stat: ${cs.label}`,
            formulaUsable: true,
        };
    }

    function getMergedColumns(baseColumns) {
        const existingKeys = new Set(baseColumns.map(c => c.key));
        const registryAdditions = [];

        if (window.AFL_STATS && window.AFL_STATS.all) {
            window.AFL_STATS.all.forEach(s => {
                if (!existingKeys.has(s.key)) {
                    registryAdditions.push(s);
                    existingKeys.add(s.key);
                }
            });
        }

        const customAdditions = getCustomStats().map(customStatToColDef);
        return [...baseColumns, ...registryAdditions, ...customAdditions];
    }

    function evalOp(va, op, vb) {
        if (va === null || va === undefined || vb === null || vb === undefined) return null;
        if (op === "/") return vb !== 0 ? va / vb : null;
        if (op === "*") return va * vb;
        if (op === "+") return va + vb;
        if (op === "-") return va - vb;
        return null;
    }

    function extractSingleGameValues(r, idxMap, baseStatCols, customStats, dob = null) {
        const vals = {};
        if (dob !== null) vals.age = calcAge(dob, r[2]);
        for (const c of baseStatCols) {
            if (c.derived || c.custom || c.key === "age") continue;
            const i = idxMap[c.key];
            vals[c.key] = i !== undefined ? r[STAT_OFFSET + i] : null;
        }

        if (r._pass) {
            const pa = r._pass;
            vals.pg = pa.pg; vals.pr = pa.pr;
            vals.pg_sc_pct = pa.pg > 0 ? (pa.pg_sc / pa.pg * 100) : null;
            vals.pg_gl_pct = pa.pg > 0 ? (pa.pg_gl / pa.pg * 100) : null;
            vals.pr_sc_pct = pa.pr > 0 ? (pa.pr_sc / pa.pr * 100) : null;
            vals.pr_gl_pct = pa.pr > 0 ? (pa.pr_gl / pa.pr * 100) : null;

            vals.in_hb_rec = pa.in_hb_rec;
            vals.in_hb_rec_pct = pa.in_tot > 0 ? (pa.in_hb_rec / pa.in_tot * 100) : null;
            vals.in_km = pa.in_km;
            vals.in_km_pct = pa.in_tot > 0 ? (pa.in_km / pa.in_tot * 100) : null;
            vals.in_kr = pa.in_kr;
            vals.in_clr = pa.in_clr;
            vals.in_clr_pct = pa.in_tot > 0 ? (pa.in_clr / pa.in_tot * 100) : null;
            vals.in_gbg = pa.in_gbg;
            vals.in_gbg_pct = pa.in_tot > 0 ? (pa.in_gbg / pa.in_tot * 100) : null;
            vals.in_int = pa.in_int;
            vals.in_ff = pa.in_ff;
            vals.in_ki = pa.in_ki;

            vals.out_hb_eff = pa.out_hb_eff;
            vals.out_hb_ineff = pa.out_hb_ineff;
            vals.out_hb_to = pa.out_hb_to;
            vals.out_k_eff = pa.out_k_eff;
            vals.out_k_ineff = pa.out_k_ineff;
            vals.out_k_to = pa.out_k_to;
            const totTo = (pa.out_hb_to + pa.out_k_to);
            vals.out_to_tot = totTo;
            vals.out_to_pct = pa.out_tot > 0 ? (totTo / pa.out_tot * 100) : null;
        }

        if (r._zone) {
            const za = r._zone;
            vals.d50 = za.d50; vals.dm = za.dm; vals.am = za.am; vals.a50 = za.a50; vals.sc = za.sc;
            const totZ = (za.d50 || 0) + (za.dm || 0) + (za.am || 0) + (za.a50 || 0);
            vals.fpos = totZ > 0 ? ((0 * za.d50 + 1 * za.dm + 2 * za.am + 3 * za.a50) / (3.0 * totZ)) : null;
        }

        for (const [k, v] of Object.entries(r)) {
            if (typeof v === "number" && vals[k] === undefined) {
                vals[k] = v;
            }
        }

        vals.pts = (vals.g !== null && vals.b !== null) ? vals.g * 6 + vals.b : null;
        vals.fk_diff = (vals.ff !== null && vals.fa !== null) ? vals.ff - vals.fa : null;
        vals.ineff_disp = (vals.disp !== null && vals.ed !== null) ? vals.disp - vals.ed : null;
        vals.uncont_mk = (vals.mk !== null && vals.cm !== null) ? vals.mk - vals.cm : null;
        vals.tga = (vals.g !== null && vals.sag > 0) ? (vals.g / vals.sag) * 100 : null;
        vals.tde = (vals.ed !== null && vals.disp > 0) ? (vals.ed / vals.disp) * 100 : null;
        vals.mg_per_disp = (vals.mg !== null && vals.disp > 0) ? (vals.mg / vals.disp) : null;

        for (const cs of (customStats || [])) {
            vals[cs.key] = evalOp(vals[cs.a], cs.op, vals[cs.b]);
        }
        return vals;
    }

    function computeAggStatsMap(sums, cnts, idxMap, gp, mode, allColumns) {
        const togSum = sums[idxMap["tog"]];
        const getSum = k => (idxMap[k] !== undefined && cnts[idxMap[k]] > 0) ? sums[idxMap[k]] : null;
        const getCnt = k => (idxMap[k] !== undefined) ? cnts[idxMap[k]] : 0;

        const avgCols = allColumns.filter(c => c.group === "avg" && c.key !== "gp");
        const out = { gp };

        const spanTotals = {};
        const spanCounts = {};

        for (const col of avgCols) {
            if (col.derived || col.custom) continue;
            const s = getSum(col.key), c = getCnt(col.key);
            spanTotals[col.key] = s;
            spanCounts[col.key] = c;
            if (s === null || c === 0) { out[col.key] = null; continue; }
            if (mode === "total") out[col.key] = col.isRate ? (s / c) : s;
            else if (mode === "per100") out[col.key] = col.isRate ? (s / c) : (togSum > 0 ? (s / togSum) * 100 : null);
            else out[col.key] = s / c;
        }

        const gS = getSum("g"), bS = getSum("b"), sagS = getSum("sag");
        const dispS = getSum("disp"), edS = getSum("ed"), mkS = getSum("mk"), cmS = getSum("cm");
        const ffS = getSum("ff"), faS = getSum("fa"), mgS = getSum("mg");

        spanTotals.pts = (gS !== null && bS !== null) ? gS * 6 + bS : null;
        spanCounts.pts = getCnt("g");
        spanTotals.fk_diff = (ffS !== null && faS !== null) ? ffS - faS : null;
        spanCounts.fk_diff = getCnt("ff");
        spanTotals.ineff_disp = (dispS !== null && edS !== null) ? dispS - edS : null;
        spanCounts.ineff_disp = getCnt("ed");
        spanTotals.uncont_mk = (mkS !== null && cmS !== null) ? mkS - cmS : null;
        spanCounts.uncont_mk = getCnt("cm");

        const scaleCounting = (tot, cnt) => {
            if (tot === null || cnt === 0) return null;
            if (mode === "total") return tot;
            if (mode === "per100") return togSum > 0 ? (tot / togSum) * 100 : null;
            return tot / cnt;
        };

        out.pts = scaleCounting(spanTotals.pts, spanCounts.pts);
        out.fk_diff = scaleCounting(spanTotals.fk_diff, spanCounts.fk_diff);
        out.ineff_disp = scaleCounting(spanTotals.ineff_disp, spanCounts.ineff_disp);
        out.uncont_mk = scaleCounting(spanTotals.uncont_mk, spanCounts.uncont_mk);
        out.tga = (gS !== null && sagS > 0) ? (gS / sagS) * 100 : null;
        out.tde = (edS !== null && dispS > 0) ? (edS / dispS) * 100 : null;
        out.mg_per_disp = (mgS !== null && dispS > 0) ? (mgS / dispS) : null;

        for (const col of avgCols) {
            if (!col.custom) continue;
            const tA = spanTotals[col.a], tB = spanTotals[col.b];
            const cA = spanCounts[col.a], cB = spanCounts[col.b];
            if (col.op === "/" && tA !== undefined && tB !== undefined) {
                out[col.key] = (tA !== null && tB !== null && tB !== 0) ? (tA / tB) : null;
            } else if ((col.op === "+" || col.op === "-") && tA !== undefined && tB !== undefined) {
                if (tA === null || tB === null) { out[col.key] = null; continue; }
                const comb = col.op === "+" ? (tA + tB) : (tA - tB);
                out[col.key] = scaleCounting(comb, Math.min(cA, cB));
            } else {
                out[col.key] = evalOp(out[col.a], col.op, out[col.b]);
            }
        }
        return out;
    }

    function formatCsvNum(val, colDef, dec, mode = "avg") {
        if (val === null || val === undefined || val === "") return "";
        if (colDef && colDef.isPct && mode !== "pct") {
            return Number((Number(val) / 100).toFixed(dec + 2));
        }
        return Number(Number(val).toFixed(dec));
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
            const key = th.dataset.key;
            let colDef = colByKey && colByKey.get ? colByKey.get(key) : null;
            if (!colDef && window.AFL_STATS) {
                colDef = window.AFL_STATS.get(key);
            }
            if (!colDef) return;

            th.addEventListener("mouseenter", e => {
                let dirHtml = '<div class="tt-dir dir-neutral">Context / Role Dependent</div>';
                if (colDef.better === "higher") dirHtml = '<div class="tt-dir dir-higher">&#9650; Higher is better</div>';
                else if (colDef.better === "lower") dirHtml = '<div class="tt-dir dir-lower">&#9660; Lower is better</div>';
                const catStr = colDef.category ? ` (${escapeHtml(colDef.category)})` : "";
                tooltip.innerHTML = `<div class="tt-title">${escapeHtml(colDef.label)}${catStr}</div>${dirHtml}<div>${escapeHtml(colDef.tooltip || "")}</div>`;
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

    function getAllStats() {
        return window.AFL_STATS ? window.AFL_STATS.all : [];
    }

    function getFormulaStats() {
        if (!window.AFL_STATS) return [];
        const baseFormula = window.AFL_STATS.getFormulaStats();
        const customFormula = getCustomStats().map(customStatToColDef);
        return [...baseFormula, ...customFormula];
    }

    function getFilterableStats() {
        if (!window.AFL_STATS) return [];
        const baseFilt = window.AFL_STATS.getFilterableStats();
        const customFilt = getCustomStats().map(customStatToColDef);
        return [...baseFilt, ...customFilt];
    }

    function getPresetKeys(presetName) {
        return window.AFL_STATS ? window.AFL_STATS.getPresetKeys(presetName) : new Set();
    }

    return {
        STAT_OFFSET,
        normTeam,
        getComp,
        compQuery,
        renderNav,
        escapeHtml,
        calcAge,
        getOppRank,
        matchesTier,
        getCustomStats,
        saveCustomStats,
        getMergedColumns,
        getAllStats,
        getFormulaStats,
        getFilterableStats,
        getPresetKeys,
        evalOp,
        extractSingleGameValues,
        computeAggStatsMap,
        formatCsvNum,
        loadCore,
        loadSeasonStats,
        loadSeasonMatches,
        bindTooltipEvents,
        downloadCsv,
    };
})();