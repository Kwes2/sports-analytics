window.AFL_STATS = (function () {
    const STATS = [
        // =========================================================================
        // 1. PARTICIPATION & OVERVIEW
        // =========================================================================
        {
            key: "gp", label: "Games Played", group: "avg",
            category: "Overview", type: "num", decimals: 0,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total matches played with > 0% Time on Ground.",
            formulaUsable: false, presets: ["overview", "all"]
        },
        {
            key: "tog", label: "Time on Ground %", group: "avg",
            category: "Overview", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of total match time spent on the field.",
            formulaUsable: true, presets: ["overview", "all"]
        },
        {
            key: "disp", label: "Disposals", group: "avg",
            category: "Possessions", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total kicks plus handballs.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "k", label: "Kicks", group: "avg",
            category: "Possessions", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total kicks recorded.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "hb", label: "Handballs", group: "avg",
            category: "Possessions", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total handballs recorded.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "tp", label: "Total Possessions", group: "avg",
            category: "Possessions", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Contested possessions plus uncontested possessions.",
            formulaUsable: true, presets: ["midfield", "all"]
        },

        // =========================================================================
        // 2. CONTESTED & UNCONTESTED BALL
        // =========================================================================
        {
            key: "cp", label: "Contested Possessions", group: "avg",
            category: "Contested Ball", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions won in a contest or general play dispute (ground balls, contested marks, clearances).",
            formulaUsable: true, presets: ["midfield", "ruck", "all"]
        },
        {
            key: "up", label: "Uncontested Possessions", group: "avg",
            category: "Contested Ball", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions gained with space or via uncontested marks/handball receives.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "cpr", label: "Contested Poss Rate %", group: "avg",
            category: "Contested Ball", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "neutral",
            tooltip: "Percentage of total possessions won under contest (CP / Total Possessions).",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "gbg", label: "Ground Ball Gets", group: "avg",
            category: "Contested Ball", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Disputed or loose ground balls won by a player.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "f50gbg", label: "F50 Ground Ball Gets", group: "avg",
            category: "Contested Ball", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Loose ground balls won inside the attacking 50-metre arc.",
            formulaUsable: true, presets: ["forward", "all"]
        },

        // =========================================================================
        // 3. EFFICIENCY & BALL USE
        // =========================================================================
        {
            key: "ed", label: "Effective Disposals", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Disposals that hit a teammate cleanly or gain net field advantage.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "ek", label: "Effective Kicks", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Kicks resulting in retained team possession.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "de", label: "Disposal Efficiency %", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of disposals that are effective (ED / Disposals * 100).",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "tde", label: "True Disposal Eff %", group: "avg", derived: true,
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Aggregated span Effective Disposals divided by total Disposals.",
            formulaUsable: true, presets: ["overview", "midfield", "defence", "all"]
        },
        {
            key: "ke", label: "Kick Efficiency %", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of kicks that are effective.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "khr", label: "Kick-to-Handball Ratio", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 2,
            isRate: true, isPct: false, better: "neutral",
            tooltip: "Total kicks divided by total handballs. Higher indicates kick-dominant play.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "mg", label: "Metres Gained", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Net forward metres advanced through kicks and runs.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "mg_per_disp", label: "Metres per Disposal", group: "avg", derived: true,
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: true, isPct: false, better: "higher",
            tooltip: "Average metres gained advanced on each disposal.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "bn", label: "Bounces", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Running bounces taken while carrying the ball.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "ki", label: "Kick-Ins", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Kick-ins taken from the defensive goal square after an opposition behind.",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "kipo", label: "Kick-Ins Play On", group: "avg",
            category: "Ball Use & Efficiency", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Kick-ins where the player chose to play on outside the goal square.",
            formulaUsable: true, presets: ["defence", "all"]
        },

        // =========================================================================
        // 4. MARKING
        // =========================================================================
        {
            key: "mk", label: "Marks", group: "avg",
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total marks taken from kicks.",
            formulaUsable: true, presets: ["overview", "all"]
        },
        {
            key: "cm", label: "Contested Marks", group: "avg",
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken while under direct physical contest with an opponent.",
            formulaUsable: true, presets: ["forward", "ruck", "all"]
        },
        {
            key: "uncont_mk", label: "Uncontested Marks", group: "avg", derived: true,
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken in open space (Marks minus Contested Marks).",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "mi50", label: "Marks Inside 50", group: "avg",
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken inside the attacking 50-metre arc.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "mol", label: "Marks on Lead", group: "avg",
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken while leading toward the ball kicker.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "im", label: "Intercept Marks", group: "avg",
            category: "Marking", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken by cutting off an opposition kick.",
            formulaUsable: true, presets: ["defence", "all"]
        },

        // =========================================================================
        // 5. SCORING & ATTACK
        // =========================================================================
        {
            key: "g", label: "Goals", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total 6-point goals scored.",
            formulaUsable: true, presets: ["overview", "forward", "all"]
        },
        {
            key: "b", label: "Behinds", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Total 1-point behinds scored.",
            formulaUsable: true, presets: ["overview", "forward", "all"]
        },
        {
            key: "pts", label: "Points Scored", group: "avg", derived: true,
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total score generated directly by player (6*G + B).",
            formulaUsable: true, presets: ["overview", "forward", "all"]
        },
        {
            key: "sag", label: "Shots at Goal", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "All scoring attempts aimed at goal (goals, behinds, rushed behinds, out on full).",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "ga_pct", label: "Goal Accuracy %", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Official goal accuracy percentage (G / (G + B) * 100).",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "tga", label: "True Goal Accuracy %", group: "avg", derived: true,
            category: "Scoring", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "True goal conversion against all shots taken (Goals / Shots at Goal * 100).",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "ga", label: "Goal Assists", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Disposals that directly result in a teammate kicking a goal.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "si", label: "Score Involvements", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Any touch in a possession chain that culminates in a team score.",
            formulaUsable: true, presets: ["overview", "forward", "all"]
        },
        {
            key: "sl", label: "Score Launches", group: "avg",
            category: "Scoring", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "The initial possession that starts a scoring chain.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "i50", label: "Inside 50s", group: "avg",
            category: "Territory", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Disposals kicking or handpassing the ball into the attacking 50m arc.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "r50", label: "Rebound 50s", group: "avg",
            category: "Territory", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Disposals clearing the ball out of the defensive 50m arc.",
            formulaUsable: true, presets: ["defence", "all"]
        },

        // =========================================================================
        // 6. STOPPAGES & RUCK
        // =========================================================================
        {
            key: "cc", label: "Centre Clearances", group: "avg",
            category: "Stoppages", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Clearances won directly from the centre circle bounce.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "sc", label: "Stoppage Clearances", group: "avg",
            category: "Stoppages", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Clearances won at boundary throw-ins or around-the-ground ball-ups.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "cl", label: "Total Clearances", group: "avg",
            category: "Stoppages", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Sum of centre and stoppage clearances.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "cba", label: "Centre Bounce Attendances", group: "avg",
            category: "Stoppages", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total centre bounces attended on the field.",
            formulaUsable: true, presets: ["midfield", "ruck", "all"]
        },
        {
            key: "ho", label: "Hitouts", group: "avg",
            category: "Ruck", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Ruck taps recorded at ball-ups or throw-ins.",
            formulaUsable: true, presets: ["ruck", "all"]
        },
        {
            key: "rc", label: "Ruck Contests", group: "avg",
            category: "Ruck", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total ruck contest duels attended.",
            formulaUsable: true, presets: ["ruck", "all"]
        },
        {
            key: "hta", label: "Hitouts to Advantage", group: "avg",
            category: "Ruck", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Hitouts tapped cleanly into a teammate's running path.",
            formulaUsable: true, presets: ["ruck", "all"]
        },
        {
            key: "hwp", label: "Hitout Win %", group: "avg",
            category: "Ruck", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of ruck contests won by hitout (HO / RC * 100).",
            formulaUsable: true, presets: ["ruck", "all"]
        },
        {
            key: "htar", label: "Hitout to Adv Rate %", group: "avg",
            category: "Ruck", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of hitouts tapped to teammate advantage (HTA / HO * 100).",
            formulaUsable: true, presets: ["ruck", "all"]
        },

        // =========================================================================
        // 7. DEFENCE, PRESSURE & 1-ON-1S
        // =========================================================================
        {
            key: "tk", label: "Tackles", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Tackles legally applied to an opponent in possession.",
            formulaUsable: true, presets: ["overview", "midfield", "all"]
        },
        {
            key: "ti50", label: "Tackles Inside 50", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Tackles applied inside the attacking 50m arc.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "pa", label: "Pressure Acts", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total physical or implied pressure acts applied to opposition ball-carriers.",
            formulaUsable: true, presets: ["midfield", "all"]
        },
        {
            key: "dhpa", label: "Def Half Pressure Acts", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Pressure acts applied in the defensive half of the ground.",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "int", label: "Intercepts", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total possession gains directly from cutting off an opponent's disposal.",
            formulaUsable: true, presets: ["overview", "defence", "all"]
        },
        {
            key: "one_pct", label: "One Percenters", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Team-first defensive efforts (spoils, smothers, shepherds, knock-ons).",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "sp", label: "Spoils", group: "avg",
            category: "Pressure & Defence", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Fisting or punching the ball away from an opponent in a marking contest.",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "d1o1", label: "Def 1-on-1 Contests", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Defensive isolated 1-on-1 marking contests engaged in.",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "d1o1_l", label: "Def 1-on-1 Losses", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Defensive 1-on-1 marking contests lost to an opponent.",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "d1o1_lp", label: "Def 1-on-1 Loss %", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "lower",
            tooltip: "Percentage of defensive 1-on-1 contests lost (D1o1 Losses / Total D1o1).",
            formulaUsable: true, presets: ["defence", "all"]
        },
        {
            key: "o1o1", label: "Off 1-on-1 Contests", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Offensive isolated 1-on-1 marking contests engaged in.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "o1o1_w", label: "Off 1-on-1 Wins", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Offensive 1-on-1 marking contests won against an opponent.",
            formulaUsable: true, presets: ["forward", "all"]
        },
        {
            key: "o1o1_wp", label: "Off 1-on-1 Win %", group: "avg",
            category: "Contest 1-on-1s", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of offensive 1-on-1 contests won (O1o1 Wins / Total O1o1).",
            formulaUsable: true, presets: ["forward", "all"]
        },

        // =========================================================================
        // 8. DISCIPLINE & ERRORS
        // =========================================================================
        {
            key: "ff", label: "Frees For", group: "avg",
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Free kicks awarded to the player.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "fa", label: "Frees Against", group: "avg",
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Free kicks conceded by the player.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "fk_diff", label: "Free Kick Differential", group: "avg", derived: true,
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Free kicks won minus free kicks conceded (FF - FA).",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "clg", label: "Clangers", group: "avg",
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Major skill or discipline errors (unforced turnovers, 50m penalties, frees against).",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "to", label: "Turnovers", group: "avg",
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Disposals directly turning possession over to the opposition.",
            formulaUsable: true, presets: ["all"]
        },
        {
            key: "ineff_disp", label: "Ineffective Disposals", group: "avg", derived: true,
            category: "Discipline", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Disposals that failed to hit an intended teammate cleanly (Disp - ED).",
            formulaUsable: true, presets: ["all"]
        },

        // =========================================================================
        // 9. PASSING & LINKS (PBP Vision Data)
        // =========================================================================
        {
            key: "pg", label: "Passes Given", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total kicks and handballs given cleanly to a teammate.",
            formulaUsable: true, presets: ["passing", "all"]
        },
        {
            key: "pr", label: "Passes Received", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Total passes received from a teammate (kick marks and handball receives).",
            formulaUsable: true, presets: ["passing", "all"]
        },
        {
            key: "pg_sc_pct", label: "Pass → Score %", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of passes given by this player that result in a score (goal/behind) in that unbroken chain.",
            formulaUsable: true, presets: ["passing", "all"]
        },
        {
            key: "pg_gl_pct", label: "Pass &rarr; Goal %", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of passes given by this player that result in a Goal within that possession chain.",
            formulaUsable: true, presets: ["passing", "all"]
        },
        {
            key: "pr_sc_pct", label: "Rec &rarr; Score %", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of passes received by this player that end in a score within that possession chain.",
            formulaUsable: true, presets: ["passing", "all"]
        },
        {
            key: "pr_gl_pct", label: "Rec &rarr; Goal %", group: "avg",
            category: "Passing & Links", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of passes received by this player that end in a Goal within that possession chain.",
            formulaUsable: true, presets: ["passing", "all"]
        },

        // =========================================================================
        // 10. POSSESSION SOURCES (IN)
        // =========================================================================
        {
            key: "in_hb_rec", label: "HB Receive", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions won via receiving a teammate's handball.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_hb_rec_pct", label: "HB Receive %", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "neutral",
            tooltip: "Percentage of total possession starts that came from receiving a teammate's handball.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_km", label: "Kick Mark", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Marks taken from a teammate's kick.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_km_pct", label: "Kick Mark %", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "neutral",
            tooltip: "Percentage of total possession starts from teammate kick marks.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_kr", label: "Kick Rec (Unmarked)", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Ground ball receipts immediately following a teammate's kick.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_clr", label: "Clearance Source", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions won directly at a stoppage or centre clearance.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_clr_pct", label: "Clearance Source %", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of possession starts won directly from clearances.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_gbg", label: "Loose GBG", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions won from general play loose ball gets.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_gbg_pct", label: "Loose GBG %", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "higher",
            tooltip: "Percentage of possession starts won as a loose ground ball get.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_int", label: "Intercept Mark Source", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions launched by cutting off an opposition kick.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_ff", label: "Free Kick Source", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Possessions started via receiving a free kick.",
            formulaUsable: true, presets: ["sources", "all"]
        },
        {
            key: "in_ki", label: "Kick-In Source", group: "avg",
            category: "Possession Sources", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Possessions started from taking the kick-in after an opposition behind.",
            formulaUsable: true, presets: ["sources", "all"]
        },

        // =========================================================================
        // 11. DISPOSAL OUTCOMES (OUT)
        // =========================================================================
        {
            key: "out_hb_eff", label: "Effective HB", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Handballs hitting a teammate cleanly.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_hb_ineff", label: "Ineffective HB", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Handballs failing to result in clean possession.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_hb_to", label: "HB Turnover", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Handballs directly causing an opposition turnover or clanger.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_k_eff", label: "Effective Kick", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Kicks resulting in retained team possession.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_k_ineff", label: "Ineffective Kick", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Kicks failing to hit an intended teammate cleanly.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_k_to", label: "Kick Turnover", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Kicks turned over directly to the opposition.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_to_tot", label: "Turnover Disposals", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "lower",
            tooltip: "Sum of kick turnovers and handball turnovers.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },
        {
            key: "out_to_pct", label: "Turnover Disp %", group: "avg",
            category: "Disposal Outcomes", type: "num", decimals: 1,
            isRate: true, isPct: true, better: "lower",
            tooltip: "Percentage of disposals that turn the ball over directly to the opponent.",
            formulaUsable: true, presets: ["outcomes", "all"]
        },

        // =========================================================================
        // 12. COMPOSITE RATINGS & FANTASY
        // =========================================================================
        {
            key: "af", label: "AFL Fantasy Points", group: "avg",
            category: "Fantasy & Ratings", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Official AFL Fantasy score: Kicks (3), Handballs (2), Marks (3), Tackles (4), FF (1), FA (-3), Goals (6), Behinds (1).",
            formulaUsable: true, presets: ["overview", "ratings", "all"]
        },
        {
            key: "rat", label: "Official Player Ratings", group: "avg",
            category: "Fantasy & Ratings", type: "num", decimals: 1,
            isRate: true, isPct: false, better: "higher",
            tooltip: "Champion Data Official AFL Player Ratings measuring total net equity gained through every action on the field.",
            formulaUsable: true, presets: ["overview", "ratings", "all"]
        },
        {
            key: "sc", label: "SuperCoach Points", group: "avg",
            category: "Fantasy & Ratings", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "higher",
            tooltip: "Herald Sun SuperCoach score from DFS Australia.",
            formulaUsable: true, presets: ["ratings", "all"]
        },

        // =========================================================================
        // 13. GROUND ZONES & ROLE
        // =========================================================================
        {
            key: "d50", label: "DEF 50 Disposals", group: "avg",
            category: "Ground Zones", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Disposals recorded in the defensive 50m arc.",
            formulaUsable: true, presets: ["zones", "all"]
        },
        {
            key: "dm", label: "DEF MID Disposals", group: "avg",
            category: "Ground Zones", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Disposals recorded between defensive 50 and the centre line.",
            formulaUsable: true, presets: ["zones", "all"]
        },
        {
            key: "am", label: "FWD MID Disposals", group: "avg",
            category: "Ground Zones", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Disposals recorded between the centre line and forward 50.",
            formulaUsable: true, presets: ["zones", "all"]
        },
        {
            key: "a50", label: "FWD 50 Disposals", group: "avg",
            category: "Ground Zones", type: "num", decimals: 1,
            isRate: false, isPct: false, better: "neutral",
            tooltip: "Disposals recorded inside the attacking 50m arc.",
            formulaUsable: true, presets: ["zones", "all"]
        },
        {
            key: "fpos", label: "Field Position Index", group: "avg",
            category: "Ground Zones", type: "num", decimals: 2,
            isRate: true, isPct: false, better: "neutral",
            tooltip: "Empirical ground position from 0.00 (deep defender) to 1.00 (deep forward).",
            formulaUsable: true, presets: ["zones", "all"]
        },
    ];

    const BY_KEY = new Map(STATS.map(s => [s.key, s]));

    return {
        all: STATS,
        byKey: BY_KEY,
        get: (key) => BY_KEY.get(key),
        getFormulaStats: () => STATS.filter(s => s.formulaUsable),
        getFilterableStats: () => STATS.filter(s => s.type === "num" && s.key !== "gp"),
        getPresetKeys: (presetName) => {
            const out = new Set(["name", "team", "pos"]);
            STATS.forEach(s => {
                if (s.presets && s.presets.includes(presetName)) out.add(s.key);
            });
            return out;
        },
    };
})();