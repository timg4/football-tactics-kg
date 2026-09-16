"""Streamlit dashboard: team-style comparison on the football KG (LO11).

Insight-first design: plain-language labels, an auto-generated verdict per team,
and difference-vs-league pitch maps (a team's absolute maps look like every other
PL team's — the *style* is the deviation from the league average). Team crests and
the Premier League logo are loaded from src/dashboard/assets (fetch_assets.py).

Reads generated/style/metrics.csv (python -m src.dashboard.metrics) and the pattern
instances from Neo4j (docker compose up -d).

Run:  streamlit run src/dashboard/app.py
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import matplotlib.image as mpimg
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st
from matplotlib.collections import LineCollection
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.patches import Rectangle
from mplsoccer import Pitch
from scipy.cluster import hierarchy
from scipy.ndimage import gaussian_filter

from src.ingest import common

ASSETS = REPO_ROOT / "src" / "dashboard" / "assets"
CRESTS = ASSETS / "crests"

# Premier League brand palette
PL_PURPLE = "#37003C"
PL_PINK = "#E90052"
PL_GREEN = "#00FF85"

st.set_page_config(page_title="Premier League 2015/16 — Team Styles",
                   page_icon=str(ASSETS / "premier_league.png") if
                   (ASSETS / "premier_league.png").exists() else None,
                   layout="wide")

st.markdown(f"""
<style>
    #MainMenu, footer, [data-testid="stToolbar"] {{ visibility: hidden; }}
    .block-container {{ padding-top: 2.5rem; max-width: 1300px; }}
    h1, h2, h3 {{ color: {PL_PURPLE}; font-weight: 700; }}
    [data-testid="stMetricValue"] {{ font-size: 1.4rem; color: {PL_PURPLE}; }}
    [data-testid="stMetricLabel"] {{ font-weight: 600; }}
    .stTabs [data-baseweb="tab-list"] {{ gap: 32px; margin-top: 6px; }}
    .stTabs [data-baseweb="tab"] {{ font-weight: 600; font-size: 1.02rem;
                                    padding: 10px 4px; }}
    .stTabs [aria-selected="true"] {{ color: {PL_PINK} !important; }}
</style>
""", unsafe_allow_html=True)

# --- plain-language metadata for every metric --------------------------------
# key -> (short label, one-line football meaning, positive trait, negative trait)
METRICS = {
    "pressing": (
        "Pressing",
        "How often the team presses in the opponent half and wins the ball back "
        "within 5 s — per opponent possession.",
        "presses high and intensely",
        "presses little and sits back"),
    "directness": (
        "Directness",
        "How often a deep ball recovery becomes a shot within 15 s — fast, "
        "vertical transitions.",
        "plays fast and vertically",
        "plays patiently, with few transitions"),
    "wide": (
        "Wide play",
        "How often the team reaches the final third through the wings rather than "
        "centrally.",
        "builds up down the wings",
        "builds up centrally"),
    "possession_share": (
        "Possession",
        "Share of all possessions in a match that belong to the team.",
        "dominates possession",
        "cedes the ball to the opponent"),
    "avg_poss_len": (
        "Build-up patience",
        "Average length of a possession in actions — long means patient, "
        "controlled build-up.",
        "keeps the ball for long spells",
        "plays in short, quick spells"),
}
DIMS = list(METRICS)
LABEL = {k: v[0] for k, v in METRICS.items()}

PATTERN_INTRO = {
    "Pressing (P1)": "Press high and win the ball back within 5 seconds.",
    "Counter-attacks (P2)": "Win the ball deep and get a shot away within 15 seconds.",
    "Wide build-up (P3)": "Progress into the final third through the wings.",
}
PATTERN_METRIC = {"Pressing (P1)": "pressing",
                  "Counter-attacks (P2)": "directness",
                  "Wide build-up (P3)": "wide"}

N_CLUSTERS = 4

# The pressing map shows each team's press RATE deviation from the league.
# Raw press counts mislead twice: press locations look near-identical for every
# side (the geography of football dominates), and a pinned-back team racks up
# deep pressure events simply because the opponent is there more often — a
# territory effect, not a style choice. So each cell holds presses per opponent
# on-ball action in that cell ("how often do they press when the ball is
# here?"), minus the average team's rate, on one symmetric colour scale for all
# 20 teams — purple = presses more than a typical side would in the same
# situation, green = less.
# NB: EXHIBITED_BY and MATCHES both start at pi, so they must be *separate*
# MATCH clauses.
ALL_PRESSES = ("MATCH (p:Pressure)-[:BY_TEAM]->(t:Team) "
               "RETURN t.name AS team, p.x AS x, p.y AS y")

# The rate denominator: opponent on-ball actions in each team's 38 matches,
# flipped into the defending team's frame (x' = 120-x, y' = 80-y) and
# pre-binned in Cypher to the PRESS_BINS grid (same maths as mplsoccer's
# bin_statistic: cell = floor(coord / width), right edge clamped into the
# last cell; the CASE clamps also catch the handful of events logged just
# outside the pitch).
BALL_ACTIONS = ["Pass", "Ball Receipt*", "Carry", "Dribble", "Miscontrol",
                "Dispossessed", "Shot"]
PRESS_BINS = (36, 24)
PRESS_SIGMA = 2.0
# Smoothed opponent actions a cell needs before its rate counts: below this
# the cell is forced neutral. At 8 the colour scale was set by a corner cell
# with ~9 actions (pure noise); at 20 it comes from well-trafficked cells and
# only ~7% of cells (pitch-border slivers) are masked.
MIN_OPP = 20.0
OPP_ACTIONS_BINNED = """
MATCH (t:Team)-[:HOME_IN|AWAY_IN]->(m:Match)
MATCH (e:Event)-[:BY_TEAM]->(o:Team)
WHERE e.match_id = m.match_id AND o.team_id <> t.team_id
  AND e.x IS NOT NULL AND e.type IN $ballActions
WITH t.name AS team,
     toInteger(floor((120.0 - e.x) / (120.0 / {nx}))) AS bx0,
     toInteger(floor((80.0 - e.y) / (80.0 / {ny}))) AS by0
WITH team,
     CASE WHEN bx0 < 0 THEN 0 WHEN bx0 > {mx} THEN {mx} ELSE bx0 END AS bx,
     CASE WHEN by0 < 0 THEN 0 WHEN by0 > {my} THEN {my} ELSE by0 END AS by,
     count(*) AS n
RETURN team, bx, by, n
""".format(nx=PRESS_BINS[0], ny=PRESS_BINS[1],
           mx=PRESS_BINS[0] - 1, my=PRESS_BINS[1] - 1)
LEAGUE_P2_DURS = ("MATCH (pi:PatternInstance {pattern:'P2'}) "
                  "RETURN pi.t_end - pi.t_start AS dur")
# Final-third entries: the first own event of each Regular-Play possession in
# the final third, with the KG zone channel it entered through. The wide map
# compares each channel's entry share against the league's.
FT_ENTRIES = """
MATCH (po:Possession {play_pattern:'Regular Play'})-[:POSSESSION_BY]->(t:Team)
MATCH (e:Event)-[:PART_OF]->(po)
WHERE (e)-[:BY_TEAM]->(t)
MATCH (e)-[:IN_ZONE]->(z:Zone {third:'final'})
WITH t, po, e, z ORDER BY e.idx
WITH t, po, collect({x: e.x, y: e.y, channel: z.channel})[0] AS en
RETURN t.name AS team, en.x AS x, en.y AS y, en.channel AS channel
"""
# y-bands of the ingest zone grid's channels (src/ingest/common.py: zone_id)
CHANNEL_BANDS = {"left": (0, 18), "central": (18, 62), "right": (62, 80)}
P2_RUNS = """
    MATCH (pi:PatternInstance {pattern:'P2'})-[:EXHIBITED_BY]->(:Team {name:$team})
    MATCH (pi)-[:MATCHES]->(e:Event)
    WITH pi, e ORDER BY e.idx
    WITH pi, collect(e) AS es
    RETURN es[0].x AS x1, es[0].y AS y1, es[-1].x AS x2, es[-1].y AS y2,
           pi.t_end - pi.t_start AS dur, es[-1].outcome AS outcome
"""
# Signature moment: one real goal that epitomizes the team's strongest pattern,
# with the ball path reconstructed by walking the possession's event chain.
# All three queries return the same columns so the rendering code is shared.
COUNTER_SIG = """
    MATCH (pi:PatternInstance {pattern:'P2'})-[:EXHIBITED_BY]->(t:Team {name:$team})
    MATCH (pi)-[:MATCHES]->(s:Shot) WHERE s.outcome = 'Goal'
    MATCH (pi)-[:MATCHES]->(po:Possession)
    MATCH (pi)-[:FOUND_IN]->(m:Match)
    MATCH (o:Team)-[:HOME_IN|AWAY_IN]->(m) WHERE o.team_id <> t.team_id
    OPTIONAL MATCH (s)-[:BY_PLAYER]->(pl:Player)
    RETURN pi.match_id AS mid, po.possession AS poss, s.idx AS shot_idx,
           0 AS start_idx, null AS press_x, null AS press_y,
           m.week AS week, o.name AS opponent, s.minute AS minute, s.xg AS xg,
           pl.name AS scorer, pi.t_end - pi.t_start AS dur, null AS actions
    ORDER BY dur LIMIT 1
"""
# the most patient wide build-up that ended in a goal (most team actions);
# the drawn path starts at the final-third entry — the full 40+ action
# possession would be unreadable spaghetti, the actions metric tells that story
WIDE_SIG = """
    MATCH (pi:PatternInstance {pattern:'P3'})-[:EXHIBITED_BY]->(t:Team {name:$team})
    MATCH (pi)-[:MATCHES]->(po:Possession)
    MATCH (pi)-[:MATCHES]->(en:Event)-[:IN_ZONE]->(:Zone {third:'final'})
    MATCH (s:Shot {outcome:'Goal'})-[:PART_OF]->(po)
    WHERE (s)-[:BY_TEAM]->(t) AND s.idx >= en.idx
    MATCH (pi)-[:FOUND_IN]->(m:Match)
    MATCH (o:Team)-[:HOME_IN|AWAY_IN]->(m) WHERE o.team_id <> t.team_id
    OPTIONAL MATCH (s)-[:BY_PLAYER]->(pl:Player)
    MATCH (e:Event)-[:PART_OF]->(po)
    WHERE (e)-[:BY_TEAM]->(t) AND e.idx <= s.idx
    WITH pi, po, en, s, m, o, pl, count(e) AS actions
    ORDER BY actions DESC LIMIT 1
    RETURN pi.match_id AS mid, po.possession AS poss, s.idx AS shot_idx,
           en.idx AS start_idx, null AS press_x, null AS press_y,
           m.week AS week, o.name AS opponent, s.minute AS minute, s.xg AS xg,
           pl.name AS scorer, null AS dur, actions
"""
# a high press (P1) whose regain turned into a goal within 20 s
PRESS_SIG = """
    MATCH (pi:PatternInstance {pattern:'P1'})-[:EXHIBITED_BY]->(t:Team {name:$team})
    MATCH (pi)-[:MATCHES]->(r:Event) WHERE r.event_id <> pi.anchor
    MATCH (r)-[:PART_OF]->(po:Possession)-[:POSSESSION_BY]->(t)
    MATCH (s:Shot {outcome:'Goal'})-[:PART_OF]->(po)
    WHERE (s)-[:BY_TEAM]->(t) AND s.idx >= r.idx AND s.period = r.period
      AND s.timestamp_s - pi.t_start <= 20
    MATCH (p:Event {event_id: pi.anchor})
    MATCH (pi)-[:FOUND_IN]->(m:Match)
    MATCH (o:Team)-[:HOME_IN|AWAY_IN]->(m) WHERE o.team_id <> t.team_id
    OPTIONAL MATCH (s)-[:BY_PLAYER]->(pl:Player)
    RETURN pi.match_id AS mid, po.possession AS poss, s.idx AS shot_idx,
           r.idx AS start_idx, p.x AS press_x, p.y AS press_y,
           m.week AS week, o.name AS opponent, s.minute AS minute, s.xg AS xg,
           pl.name AS scorer, s.timestamp_s - pi.t_start AS dur, null AS actions
    ORDER BY dur LIMIT 1
"""
POSSESSION_PATH = """
    MATCH (po:Possession {match_id:$mid, possession:$poss})
    MATCH (e:Event)-[:PART_OF]->(po)
    WHERE e.x IS NOT NULL AND e.idx <= $shot_idx AND e.idx >= $start_idx
      AND e.type <> 'Pressure'  // presser location, not the ball
      AND (e)-[:BY_TEAM]->(:Team {name:$team})
    RETURN e.x AS x, e.y AS y
    ORDER BY e.idx
"""
SIGNATURES = {
    # style dim -> (query, section headline, duration-metric label)
    "pressing": (PRESS_SIG,
                 "Signature press — won the ball high, scored within seconds",
                 "Press to goal"),
    "directness": (COUNTER_SIG,
                   "Signature counter-attack — the fastest counter goal of "
                   "the season",
                   "Recovery to goal"),
    "wide": (WIDE_SIG,
             "Signature wide build-up — the most patient build-up goal",
             None),
}


@st.cache_data
def load_metrics():
    path = REPO_ROOT / "generated" / "style" / "metrics.csv"
    if not path.exists():
        st.error("metrics.csv missing — run `python -m src.dashboard.metrics` first.")
        st.stop()
    df = pd.read_csv(path).sort_values("team").reset_index(drop=True)
    z = (df[DIMS] - df[DIMS].mean()) / df[DIMS].std()
    return df, z


@st.cache_data
def fetch(query, **params):
    driver = common.get_driver()
    try:
        with driver.session() as s:
            rows = [dict(r) for r in s.run(query, **params)]
    except Exception as e:  # Neo4j down — maps degrade gracefully, metrics still work
        st.warning(f"Neo4j unreachable ({e}). Pitch maps hidden — run "
                   "`docker compose up -d`.")
        return pd.DataFrame()
    finally:
        driver.close()
    return pd.DataFrame(rows)


def ordinal(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


@st.cache_data
def standings():
    """Final league table computed from the match scores in the KG."""
    rows = fetch("MATCH (h:Team)-[:HOME_IN]->(m:Match)<-[:AWAY_IN]-(a:Team) "
                 "RETURN h.team_id AS home, a.team_id AS away, "
                 "m.home_score AS hs, m.away_score AS asc")
    if rows.empty:
        return None
    from collections import defaultdict
    t = defaultdict(lambda: dict(points=0, W=0, D=0, L=0, gf=0, ga=0))
    for _, r in rows.iterrows():
        h, a, hs, as_ = int(r.home), int(r.away), int(r.hs), int(r.asc)
        t[h]["gf"] += hs; t[h]["ga"] += as_
        t[a]["gf"] += as_; t[a]["ga"] += hs
        if hs > as_:
            t[h]["points"] += 3; t[h]["W"] += 1; t[a]["L"] += 1
        elif hs < as_:
            t[a]["points"] += 3; t[a]["W"] += 1; t[h]["L"] += 1
        else:
            t[h]["points"] += 1; t[a]["points"] += 1
            t[h]["D"] += 1; t[a]["D"] += 1
    tbl = pd.DataFrame([{"team_id": k, "points": v["points"], "W": v["W"],
                         "D": v["D"], "L": v["L"], "gd": v["gf"] - v["ga"]}
                        for k, v in t.items()])
    tbl = tbl.sort_values(["points", "gd"], ascending=False).reset_index(drop=True)
    tbl["position"] = tbl.index + 1
    return tbl


def crest_path(team_id):
    p = CRESTS / f"{team_id}.png"
    return str(p) if p.exists() else None


@st.cache_data
def crest_img(team_id):
    p = CRESTS / f"{team_id}.png"
    return mpimg.imread(str(p)) if p.exists() else None


def team_id_of(df, team):
    return int(df.loc[df.team == team, "team_id"].iloc[0])


def team_header(df, team, level="##"):
    c1, c2 = st.columns([1, 11])
    path = crest_path(team_id_of(df, team))
    if path:
        c1.image(path, width=52)
    c2.markdown(f"{level} {team}")


@st.cache_data
def entry_shares():
    """League-wide final-third entries, per-team channel shares, the average
    team's share per channel, and one shared symmetric scale for the deviation
    shading (same idea as press_rates)."""
    d = fetch(FT_ENTRIES)
    if d.empty:
        return None
    shares = (d.groupby("team").channel
                .value_counts(normalize=True)
                .unstack(fill_value=0.0))
    league = shares.mean()
    vmax = float((shares - league).abs().max().max())
    return d, shares, league, vmax


@st.cache_data
def press_rates():
    """Per-team press-rate deviation grids: presses per opponent on-ball action
    in each cell, minus the average team's rate there. Both the press and the
    opportunity grid are smoothed before dividing; cells with too little ball
    traffic (opp < MIN_OPP) are forced neutral instead of showing noisy rates.
    One shared symmetric colour scale keeps all 20 maps comparable."""
    d = fetch(ALL_PRESSES)
    o = fetch(OPP_ACTIONS_BINNED, ballActions=BALL_ACTIONS)
    if d.empty or o.empty:
        return None
    pitch = Pitch(pitch_type="statsbomb")
    nx, ny = PRESS_BINS
    grids, template = {}, None
    for team, grp in d.groupby("team"):
        stat = pitch.bin_statistic(grp.x, grp.y, statistic="count",
                                   bins=PRESS_BINS)
        press = gaussian_filter(stat["statistic"], PRESS_SIGMA)
        raw = np.zeros((ny, nx))  # bin_statistic layout: [y row, x col]
        ob = o[o.team == team]
        raw[ob.by, ob.bx] = ob.n
        opp = gaussian_filter(raw, PRESS_SIGMA)
        grids[team] = (press, opp)
        template = stat
    rates = {t: p / np.maximum(g, MIN_OPP) for t, (p, g) in grids.items()}
    league = np.mean(list(rates.values()), axis=0)
    devs = {}
    for t, (p, g) in grids.items():
        dv = rates[t] - league
        dv[g < MIN_OPP] = 0.0
        devs[t] = dv
    vmax = max(float(np.abs(dv).max()) for dv in devs.values())
    return d, devs, vmax, template


@st.cache_data
def league_p2_median():
    d = fetch(LEAGUE_P2_DURS)
    return float(d.dur.median()) if len(d) else None


def rank_of(df, dim, value):
    """1 = highest in the league."""
    return int((df[dim] > value).sum()) + 1


def verdict(team, row, zrow, df):
    """Auto-generated plain-language style summary from the z-scores.

    All trait phrases are main-clause ("<team> presses high"), so they read
    correctly whether used as a headline or a bullet.
    """
    order = sorted(DIMS, key=lambda d: -abs(zrow[d]))
    lead = order[0]
    _, _, pos, neg = METRICS[lead]
    phrase = pos if zrow[lead] > 0 else neg
    r = rank_of(df, lead, row[lead])
    if r == 1:
        head = f"**League-leading:** {team} {phrase}."
    elif r == len(df):
        head = f"**League-trailing:** {team} {phrase}."
    else:
        head = f"{team} {phrase}."

    bullets = []
    for d in order:
        z = zrow[d]
        if abs(z) < 0.8 or d == lead:
            continue
        _, _, pos, neg = METRICS[d]
        bullets.append(f"{pos if z > 0 else neg} "
                       f"(rank {rank_of(df, d, row[d])}/{len(df)})")
    return head, bullets[:3]


def show(fig, **kwargs):
    """st.pyplot + close: streamlit reruns the whole script per interaction, so
    unclosed figures pile up in memory and slow everything down."""
    st.pyplot(fig, **kwargs)
    plt.close(fig)


def draw_pitch():
    pitch = Pitch(pitch_type="statsbomb", line_color="#999", line_zorder=2,
                  pitch_color="none")
    fig, ax = pitch.draw(figsize=(6, 4))
    return pitch, fig, ax


def pressing_map(team):
    """Where this team presses more (red) or less (blue) than the average
    team would with the ball in the same spot: press-rate deviation from the
    league, plus the team's average pressing height vs the league's."""
    data = press_rates()
    pitch, fig, ax = draw_pitch()
    if data is None:
        return fig, "No pressing actions found."
    allp, devs, vmax, template = data
    if team not in devs:
        return fig, "No pressing actions found for this team."
    stat = dict(template)
    stat["statistic"] = devs[team]
    # diverging data (the rate deviation) needs a diverging map, but the hues
    # must carry the meaning: red reads as "more/hotter", blue as "less/colder".
    # RdBu is ColorBrewer's colour-blind-safe diverging pair with a neutral
    # near-white midpoint, so zero deviation disappears into the pitch.
    mesh = pitch.heatmap(stat, ax=ax, cmap="RdBu_r", vmin=-vmax, vmax=vmax,
                         zorder=1, alpha=0.92)
    cbar = fig.colorbar(mesh, ax=ax, orientation="horizontal", fraction=0.05,
                        pad=0.02)
    cbar.set_ticks([])
    cbar.outline.set_visible(False)
    cbar.ax.text(0.01, 0.5, "presses less", ha="left", va="center",
                 fontsize=6.5, color="white", fontweight="bold",
                 transform=cbar.ax.transAxes)
    cbar.ax.text(0.99, 0.5, "presses more", ha="right", va="center",
                 fontsize=6.5, color="white", fontweight="bold",
                 transform=cbar.ax.transAxes)
    # average press height: how far up the pitch the team engages on average
    tx = float(allp.loc[allp.team == team, "x"].mean())
    lx = float(allp.x.mean())
    # near-black, so the line stays visible over both poles of the red/blue map
    ax.axvline(tx, color=PL_PURPLE, lw=2, zorder=4)
    ax.axvline(lx, color="#555", lw=1.2, ls="--", zorder=4)
    # both labels above the pitch, anchored away from each other so they stay
    # readable however close the two lines are
    ta, la = ("left", "right") if tx >= lx else ("right", "left")
    ax.text(tx + (1.2 if ta == "left" else -1.2), -2.5, "avg press height",
            color=PL_PURPLE, fontsize=7, ha=ta, fontweight="bold")
    ax.text(lx + (1.2 if la == "left" else -1.2), -2.5, "league avg",
            color="#555", fontsize=7, ha=la)
    dh = allp[(allp.team == team) & (allp.x >= 60)]
    succ = int(df.loc[df.team == team, "P1"].iloc[0]) / len(dh)
    lg_succ = df["P1"].sum() / int((allp.x >= 60).sum())
    ax.set_title(f"{len(dh):,} presses in the opponent's half · {succ:.0%} win "
                 f"the ball within 5 s (league: {lg_succ:.0%})", fontsize=9,
                 color="#333")
    cap = ("Chance-adjusted deviation from the league: for every spot, the "
           "team's pressing rate (pressure events per opponent on-ball action "
           "there) is compared with the average side's \u2014 red = presses more "
           "than a typical team would in the same situation, blue = less, white "
           "= just like everyone else; one scale for all 20 teams. Solid dark "
           "line: the team's average pressing height; dashed grey: the "
           "league's.")
    return fig, cap


def counter_map(team):
    """Counters on the pitch: recoveries (green), shots (pink), goals (stars),
    one average arrow. Density of dots and stars IS the difference."""
    d = fetch(P2_RUNS, team=team).dropna(subset=["x1", "x2"])
    pitch, fig, ax = draw_pitch()
    if not len(d):
        return fig, "No counter-attacks found for this team."
    goals = d[d.outcome == "Goal"]
    other = d[d.outcome != "Goal"]
    pitch.scatter(d.x1, d.y1, ax=ax, s=30, color=PL_GREEN,
                  edgecolors="#1a8a55", linewidth=0.8, alpha=0.85, zorder=3)
    pitch.scatter(other.x2, other.y2, ax=ax, s=30, color=PL_PINK,
                  edgecolors="#90003a", linewidth=0.8, alpha=0.85, zorder=3)
    if len(goals):
        pitch.scatter(goals.x2, goals.y2, ax=ax, s=170, marker="*",
                      color="#FFD700", edgecolors="#8a6d00", linewidth=0.8,
                      zorder=5)
    pitch.arrows(d.x1.mean(), d.y1.mean(), d.x2.mean(), d.y2.mean(), ax=ax,
                 width=3, headwidth=7, color=PL_PURPLE, zorder=4)
    med, lg_med = float(d.dur.median()), league_p2_median()
    n_goals = len(goals)
    goal_word = "goal" if n_goals == 1 else "goals"
    lg_txt = f" (league: {lg_med:.1f}s)" if lg_med else ""
    ax.set_title(f"{len(d)} counter-attacks · median {med:.1f}s to the "
                 f"shot{lg_txt} · {n_goals} {goal_word}", fontsize=9,
                 color="#333")
    cap = ("Green = ball won, pink = shot, gold star = goal; the purple arrow "
           "runs from the average recovery to the average shot. More dots and "
           "stars = a real counter-attacking side.")
    return fig, cap


def wide_map(team):
    """Which channel the team enters the final third through, vs the league:
    each zone-grid channel is shaded by the team's entry share minus the
    league's (purple = more, green = less), dots mark the entry points."""
    data = entry_shares()
    pitch, fig, ax = draw_pitch()
    if data is None:
        return fig, "No final-third entries found."
    d, shares, league, vmax = data
    if team not in shares.index:
        return fig, "No final-third entries found for this team."
    mine = shares.loc[team]
    cmap, norm = plt.colormaps["PRGn_r"], plt.Normalize(-vmax, vmax)
    for ch, (y0, y1) in CHANNEL_BANDS.items():
        diff = float(mine[ch] - league[ch])
        ax.add_patch(Rectangle((80, y0), 40, y1 - y0, zorder=1,
                               facecolor=cmap(norm(diff)), alpha=0.8))
        ax.text(100, (y0 + y1) / 2, f"{mine[ch]:.0%}\nleague {league[ch]:.0%}",
                fontsize=8.5, ha="center", va="center", color="#222", zorder=5,
                linespacing=1.5,
                bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="none",
                          alpha=0.88))
    pts = d[d.team == team]
    pitch.scatter(pts.x, pts.y, ax=ax, s=14, color=PL_PURPLE, alpha=0.25,
                  zorder=3)
    wide_t = float(mine["left"] + mine["right"])
    wide_l = float(league["left"] + league["right"])
    ax.set_title(f"{len(pts)} open-play entries into the final third · "
                 f"{wide_t:.0%} through the wings (league: {wide_l:.0%})",
                 fontsize=9, color="#333")
    cap = ("Where the team's open-play moves first enter the final third, split "
           "by the graph's three pitch channels. Each channel is shaded by how "
           "the team's share of entries through it compares with the average "
           "side's (purple = more, green = less; one scale for all 20 teams); "
           "dots mark the entry events.")
    return fig, cap


def pattern_map(choice, team):
    if choice.startswith("Pressing"):
        return pressing_map(team)
    if choice.startswith("Counter"):
        return counter_map(team)
    return wide_map(team)


SIG_MAX_STATIONS = 8


def signature_fig(team, b):
    """Draw the finishing sequence of one signature goal: the last few stations
    before the goal, numbered in playing order. Long patient build-ups are
    truncated — 50 stations are spaghetti, the finish is the story."""
    ev = fetch(POSSESSION_PATH, team=team, mid=int(b.mid), poss=int(b.poss),
               shot_idx=int(b.shot_idx), start_idx=int(b.start_idx))
    pitch, fig, ax = draw_pitch()
    if len(ev) < 2:
        return None, None
    total = len(ev)
    seg = ev.iloc[-SIG_MAX_STATIONS:].reset_index(drop=True)
    # ONE continuous trail thickening from start to goal (per-segment comets
    # restart thin->thick each hop and read like a mix of arrows and cones)
    pts = np.column_stack([seg.x, seg.y])
    lc = LineCollection(np.stack([pts[:-1], pts[1:]], axis=1),
                        linewidths=np.linspace(1.2, 6, len(pts) - 1),
                        color=PL_PURPLE, alpha=0.75, zorder=3,
                        capstyle="round")
    ax.add_collection(lc)
    pitch.scatter([seg.x.iloc[0]], [seg.y.iloc[0]], ax=ax, s=100, color=PL_GREEN,
                  edgecolors="#1a8a55", linewidth=1, zorder=4)
    if pd.notna(b.press_x):  # where the press was applied (pressing signature)
        pitch.scatter([b.press_x], [b.press_y], ax=ax, s=110, marker="X",
                      color=PL_PINK, edgecolors="#90003a", linewidth=1, zorder=4)
    pitch.scatter([seg.x.iloc[-1]], [seg.y.iloc[-1]], ax=ax, s=300, marker="*",
                  color="#FFD700", edgecolors="#8a6d00", linewidth=0.8, zorder=6)
    note = (f"Final {len(seg) - 1} stations of a {total}-action move shown."
            if total > SIG_MAX_STATIONS else None)
    return fig, note


def radar(ax, zrow, label, color):
    ang = np.linspace(0, 2 * np.pi, len(DIMS), endpoint=False)
    val = np.clip(zrow.to_numpy(), -2.5, 2.5)
    ang = np.concatenate([ang, ang[:1]])
    val = np.concatenate([val, val[:1]])
    ax.plot(ang, val, color=color, label=label, linewidth=2)
    ax.fill(ang, val, color=color, alpha=0.15)
    ax.set_xticks(ang[:-1])
    ax.set_xticklabels([LABEL[d] for d in DIMS], fontsize=8)
    ax.tick_params(axis="x", pad=13)  # keep labels clear of the web
    ax.set_ylim(-2.5, 2.5)
    ax.set_yticks([-2, -1, 0, 1, 2])
    ax.set_yticklabels(["--", "-", "avg", "+", "++"], fontsize=7, color="#999")
    ax.axhline(0, color="#ccc", lw=0.5)


def style_families(df, z, teams):
    link = hierarchy.linkage(z, method="ward")
    labels = hierarchy.fcluster(link, N_CLUSTERS, criterion="maxclust")
    fams = []
    for c in sorted(set(labels)):
        idx = [i for i in range(len(teams)) if labels[i] == c]
        mean_z = z.iloc[idx].mean()
        traits = [f"{'high' if mean_z[d] > 0 else 'low'} {LABEL[d].lower()}"
                  for d in mean_z.abs().sort_values(ascending=False).index[:2]]
        fams.append((", ".join(traits), [teams[i] for i in idx],
                     [int(df.iloc[i].team_id) for i in idx]))
    return fams


def scatter_crests(df, xdim, ydim):
    fig, ax = plt.subplots(figsize=(9, 6))
    for _, r in df.iterrows():
        img = crest_img(int(r.team_id))
        if img is not None:
            ab = AnnotationBbox(OffsetImage(img, zoom=0.055), (r[xdim], r[ydim]),
                                frameon=False)
            ax.add_artist(ab)
        else:
            ax.scatter(r[xdim], r[ydim], s=40, color=PL_PURPLE)
        if HAS_TABLE and not pd.isna(r.get("position")):
            ax.annotate(ordinal(int(r["position"])), (r[xdim], r[ydim]),
                        fontsize=6, color="#999", ha="center",
                        xytext=(0, -12), textcoords="offset points")
    ax.update_datalim(df[[xdim, ydim]].to_numpy())
    ax.autoscale_view()
    ax.margins(0.08)
    ax.axvline(df[xdim].mean(), color="#ccc", lw=0.8, ls="--")
    ax.axhline(df[ydim].mean(), color="#ccc", lw=0.8, ls="--")
    ax.set_xlabel(LABEL[xdim])
    ax.set_ylabel(LABEL[ydim])
    ax.spines[["top", "right"]].set_visible(False)
    return fig


# =============================================================================
df, z = load_metrics()
_tbl = standings()
if _tbl is not None:
    df = df.merge(_tbl, on="team_id", how="left")  # preserves order → z stays aligned
HAS_TABLE = _tbl is not None
teams = df["team"].tolist()


def finish_line(row):
    if not HAS_TABLE or pd.isna(row.get("position")):
        return None
    return (f"Finished **{ordinal(int(row['position']))}** · {int(row['points'])} pts "
            f"· {int(row['W'])}W–{int(row['D'])}D–{int(row['L'])}L · GD {int(row['gd']):+d}")

_pl_logo = ASSETS / "premier_league.png"
_b1, _b2 = st.columns([1, 13], vertical_alignment="center")
if _pl_logo.exists():
    _b1.image(str(_pl_logo), width=72)
_b2.markdown(f"""
<div style="background: linear-gradient(100deg, {PL_PURPLE} 0%, #59095f 55%, {PL_PINK} 140%);
            border-radius: 14px; padding: 20px 28px;">
  <div style="color: #ffffff; font-size: 1.8rem; font-weight: 800; line-height: 1.15;">
    Premier League 2015/16 — Team Playing Styles</div>
  <div style="color: #ffffffbb; font-size: 0.95rem; margin-top: 6px;">
    Three tactical patterns, mined from a knowledge graph as rules and compared
    across all 20 teams &nbsp;·&nbsp; StatsBomb Open Data</div>
</div>
""", unsafe_allow_html=True)

tab_league, tab_team, tab_cmp = st.tabs(
    ["League overview", "Team profile", "Compare teams"])

# --- LEAGUE ------------------------------------------------------------------
with tab_league:
    st.subheader("The three playing patterns")
    st.write("Each team is described by how often it creates these three recurring "
             "situations — always **relative to its opportunities**, so possession "
             "differences do not distort the numbers.")
    cols = st.columns(3)
    for col, (name, desc) in zip(cols, PATTERN_INTRO.items()):
        leader = df.loc[df[PATTERN_METRIC[name]].idxmax(), "team"]
        with col:
            st.markdown(f"**{name}**")
            st.caption(desc)
            lc1, lc2 = st.columns([1, 4])
            path = crest_path(team_id_of(df, leader))
            if path:
                lc1.image(path, width=34)
            lc2.metric("League leader", leader)

    if HAS_TABLE:
        st.divider()
        st.subheader("The season at a glance")
        st.caption("Final table with each team's style profile. Style bars are "
                   "scaled between the league's lowest and highest value.")
        view = df.sort_values("position")[
            ["position", "team", "points", "W", "D", "L", "gd"] + DIMS]
        colcfg = {
            "position": st.column_config.NumberColumn("Pos", width="small"),
            "team": st.column_config.TextColumn("Team", width="medium"),
            "points": st.column_config.NumberColumn("Pts", width="small"),
            "W": st.column_config.NumberColumn("W", width="small"),
            "D": st.column_config.NumberColumn("D", width="small"),
            "L": st.column_config.NumberColumn("L", width="small"),
            "gd": st.column_config.NumberColumn("GD", width="small"),
        }
        for d in DIMS:
            colcfg[d] = st.column_config.ProgressColumn(
                LABEL[d], help=METRICS[d][1],
                format="%.1f" if d == "avg_poss_len" else "%.3f",
                min_value=float(df[d].min()), max_value=float(df[d].max()))
        st.dataframe(view, column_config=colcfg, hide_index=True, height=738)

    st.divider()
    st.subheader("Who stands out?")
    metric = st.selectbox("Metric", DIMS, format_func=lambda d: LABEL[d])
    st.markdown(f"*{METRICS[metric][1]}*")
    ranked = df.sort_values(metric)
    fig, ax = plt.subplots(figsize=(8, 7))
    if HAS_TABLE:
        norm = plt.Normalize(vmin=1, vmax=len(df))
        cmap = plt.cm.RdYlGn_r
        ax.barh(ranked["team"], ranked[metric],
                color=[cmap(norm(p)) for p in ranked["position"]])
        sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
        sm.set_array([])
        cb = fig.colorbar(sm, ax=ax, pad=0.02, fraction=0.046)
        cb.set_label("Final league position", fontsize=8)
        cb.set_ticks([1, len(df)])
        cb.set_ticklabels(["1st", f"{len(df)}th"])
    else:
        ax.barh(ranked["team"], ranked[metric], color=PL_PURPLE)
    for j, (tid, val) in enumerate(zip(ranked["team_id"], ranked[metric])):
        img = crest_img(int(tid))
        if img is not None:
            ab = AnnotationBbox(OffsetImage(img, zoom=0.026), (val, j),
                                frameon=False, box_alignment=(-0.3, 0.5))
            ax.add_artist(ab)
    ax.set_xlim(0, ranked[metric].max() * 1.12)
    ax.margins(y=0.02)
    ax.set_xlabel(LABEL[metric])
    ax.spines[["top", "right"]].set_visible(False)
    show(fig, width="stretch")
    if HAS_TABLE:
        with st.expander("How to read this chart"):
            st.write("Bar length shows how much of this the team does, always "
                     "normalized per opportunity rather than raw counts. The bar "
                     "colour is the team's final league position — green finished "
                     "top, red finished bottom — so you can see at a glance "
                     "whether the style paid off.")

    st.divider()
    st.subheader("Style map")
    st.markdown("*Each crest is one team; pick the two axes. Dashed lines mark the "
                "league average — teams in the same corner play similarly.*")
    c1, c2 = st.columns(2)
    xdim = c1.selectbox("X axis", DIMS, index=0, format_func=lambda d: LABEL[d])
    ydim = c2.selectbox("Y axis", DIMS, index=1, format_func=lambda d: LABEL[d])
    show(scatter_crests(df, xdim, ydim), width="content")

    st.divider()
    st.subheader("Style families")
    st.caption("Teams automatically grouped by their overall profile "
               "(hierarchical clustering over all five metrics).")
    fams = style_families(df, z, teams)
    fam_cols = st.columns(len(fams))
    for col, (traits, members, ids) in zip(fam_cols, fams):
        with col:
            st.markdown(f"**{traits.capitalize()}**")
            paths = [p for p in (crest_path(t) for t in ids) if p]
            if paths:
                st.image(paths, width=34)
            st.caption(", ".join(members))

# --- TEAM --------------------------------------------------------------------
with tab_team:
    team = st.selectbox("Team", teams, key="profile")
    i = df.index[df.team == team][0]
    row, zrow = df.iloc[i], z.iloc[i]

    team_header(df, team)
    fl = finish_line(row)
    if fl:
        st.markdown(fl)
    head, bullets = verdict(team, row, zrow, df)
    st.markdown(f"### {head}")
    for b in bullets:
        st.markdown(f"- {b}")
    st.caption(f"Season: {int(row.P1)} pressing · {int(row.P2)} counter · "
               f"{int(row.P3)} wide-build-up situations.")

    st.divider()
    cols = st.columns(len(DIMS))
    for c, d in zip(cols, DIMS):
        r = rank_of(df, d, row[d])
        # delta vs league average in percent: its sign drives the arrow direction
        diff = 100 * (row[d] - df[d].mean()) / df[d].mean()
        c.metric(LABEL[d], f"Rank {r}/{len(df)}", f"{diff:+.0f}% vs league",
                 delta_color="off", help=METRICS[d][1])

    st.divider()
    left, right = st.columns([1, 1])
    with left:
        st.markdown("**Style profile vs. league**")
        fig = plt.figure(figsize=(4.2, 4.2))
        ax = fig.add_subplot(polar=True)
        radar(ax, zrow, team, PL_PURPLE)
        show(fig, width="stretch")
        st.caption("avg = league average, ++ = well above, -- = well below.")

        # nearest neighbours in style space (cosine on z-scored vectors)
        zm = z.to_numpy()
        zn = zm / np.linalg.norm(zm, axis=1, keepdims=True)
        sims = zn @ zn[i]
        closest = [j for j in np.argsort(-sims) if j != i][:2]
        st.markdown("**Plays most like**")
        sim_cols = st.columns(2)
        for c, j in zip(sim_cols, closest):
            other_row = df.iloc[j]
            with c:
                s1, s2 = st.columns([1, 3])
                p = crest_path(int(other_row.team_id))
                if p:
                    s1.image(p, width=34)
                s2.markdown(f"{other_row.team}  \n"
                            f"<span style='color:#888; font-size:0.85rem;'>"
                            f"{sims[j]:.0%} style match</span>",
                            unsafe_allow_html=True)
    with right:
        st.markdown("**Where on the pitch?**")
        choice = st.radio("Pattern", list(PATTERN_INTRO), horizontal=True)
        fig, cap = pattern_map(choice, team)
        show(fig, width="stretch")
        with st.expander("How to read this map"):
            st.write(cap + " Attacking direction: left to right.")

    # signature moment for the team's most distinctive pattern (with fallback
    # to the next-strongest pattern if that one never produced a goal)
    sig, sig_dim = None, None
    for dim in sorted(SIGNATURES, key=lambda d: -zrow[d]):
        found = fetch(SIGNATURES[dim][0], team=team)
        if len(found):
            sig, sig_dim = found.iloc[0], dim
            break
    if sig is not None:
        b = sig
        query, headline, dur_label = SIGNATURES[sig_dim]
        sfig, trunc_note = signature_fig(team, b)
        if sfig is not None:
            st.divider()
            st.markdown(f"**{headline}**")
            s1, s2 = st.columns([2, 1], vertical_alignment="center")
            with s1:
                show(sfig, width="stretch")
            with s2:
                scorer = b.scorer if pd.notna(b.scorer) else "Unknown scorer"
                st.markdown(f"### {scorer}")
                st.markdown(f"vs **{b.opponent}** · matchweek {int(b.week)} · "
                            f"minute {int(b.minute)}")
                m1, m2 = st.columns(2)
                if dur_label and pd.notna(b.dur):
                    m1.metric(dur_label, f"{b.dur:.1f}s")
                elif pd.notna(b.actions):
                    m1.metric("Actions in build-up", int(b.actions))
                if pd.notna(b.xg):
                    m2.metric("Shot quality (xG)", f"{b.xg:.2f}")
                cap = ("Reconstructed from the possession's event chain in the "
                       "knowledge graph. The trail thickens towards the goal: "
                       "green dot = start, gold star = the goal.")
                if trunc_note:
                    cap += f" {trunc_note}"
                if pd.notna(b.press_x):
                    cap += " Pink X: where the press won the ball."
                st.caption(cap)


# --- COMPARE -----------------------------------------------------------------
with tab_cmp:
    c1, c2 = st.columns(2)
    a = c1.selectbox("Team A", teams, index=0, key="a")
    b = c2.selectbox("Team B", teams, index=1, key="b")
    ia, ib = df.index[df.team == a][0], df.index[df.team == b][0]

    col_a, col_b = st.columns(2)
    for col, team_x, idx in [(col_a, a, ia), (col_b, b, ib)]:
        with col:
            team_header(df, team_x, level="###")
            fl = finish_line(df.iloc[idx])
            if fl:
                st.caption(fl)
            head, bullets = verdict(team_x, df.iloc[idx], z.iloc[idx], df)
            st.markdown(head)
            for bl in bullets:
                st.markdown(f"- {bl}")

    st.divider()
    left, right = st.columns([1, 1])
    with left:
        st.markdown("**Style profiles overlaid**")
        fig = plt.figure(figsize=(4.6, 4.6))
        ax = fig.add_subplot(polar=True)
        radar(ax, z.iloc[ia], a, PL_PURPLE)
        radar(ax, z.iloc[ib], b, PL_PINK)
        ax.legend(loc="upper right", bbox_to_anchor=(1.3, 1.1), fontsize=8)
        show(fig, width="stretch")
    with right:
        st.markdown("**Metrics side by side**")
        data = {}
        if HAS_TABLE:
            data["Final position"] = [ordinal(int(df.iloc[ia]["position"])),
                                      ordinal(int(df.iloc[ib]["position"]))]
            data["Points"] = [int(df.iloc[ia]["points"]), int(df.iloc[ib]["points"])]
        for d in DIMS:
            data[f"{LABEL[d]} (rank)"] = [ordinal(rank_of(df, d, df.iloc[ia][d])),
                                          ordinal(rank_of(df, d, df.iloc[ib][d]))]
        cmp = pd.DataFrame(data, index=[a, b]).T
        cmp.columns = [a, b]
        st.table(cmp)
        st.caption("Final league position, points, and league rank per style metric "
                   "(1 = highest value in the league).")

    st.divider()
    pattern = st.radio("Pitch map", list(PATTERN_INTRO), horizontal=True,
                       key="cmpp")
    st.markdown(f"*{PATTERN_INTRO[pattern]}*")
    m1, m2 = st.columns(2)
    cap = None
    for col, team_x in [(m1, a), (m2, b)]:
        with col:
            st.markdown(f"**{team_x}**")
            fig, cap = pattern_map(pattern, team_x)
            show(fig, width="stretch")
    if cap:
        with st.expander("How to read these maps"):
            st.write(cap + " Attacking direction: left to right.")

st.divider()
st.caption("Data: StatsBomb Open Data (github.com/statsbomb/open-data). Patterns "
           "P1–P3 materialized as PatternInstance nodes in the Neo4j graph. Club "
           "crests are trademarks of their respective clubs.")
