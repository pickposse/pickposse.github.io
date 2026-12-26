#!/usr/bin/env python3
"""
Builds the weekly NFL preview data for the site from nflverse.

Every run rebuilds every week of the current season from scratch, each week
using only games played BEFORE that week (so past weeks look exactly like they
did going in). It also keeps a running history of the betting line for games
that haven't been played yet.

Output goes to docs/data/, which GitHub Pages serves with docs/index.html.
Run locally with:  python build.py         (downloads fresh data)
                   OFFLINE=1 python build.py   (re-uses files already in raw/)
"""
import datetime as dt
import json
import math
import os
import sys
import urllib.error
import urllib.request

import pandas as pd

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
RAW = os.environ.get("RAW_DIR", "raw")
OUT = os.environ.get("OUT_DIR", "docs/data")
OFFLINE = os.environ.get("OFFLINE") == "1"

WEEK_LABELS = {19: "Wild Card", 20: "Divisional", 21: "Conference Championships", 22: "Super Bowl"}
STATUS_ORDER = {"Out": 0, "Doubtful": 1, "Questionable": 2}


# ---------------------------------------------------------------- download
def fetch(release, name, required=True):
    """Download one nflverse file into raw/ and return its path (None if missing)."""
    os.makedirs(RAW, exist_ok=True)
    path = os.path.join(RAW, name)
    if OFFLINE and os.path.exists(path):
        return path
    url = f"{BASE}/{release}/{name}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "nfl-picks-site"})
        with urllib.request.urlopen(req, timeout=120) as r, open(path + ".part", "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(path + ".part", path)
        print(f"  downloaded {name}")
        return path
    except urllib.error.HTTPError as e:
        if e.code == 404 and not required:
            print(f"  {name} not published yet, skipping")
            return None
        raise


def read_csv(path, **kw):
    if not path or not os.path.exists(path):
        return pd.DataFrame()
    return pd.read_csv(path, low_memory=False, **kw)


# ---------------------------------------------------------------- helpers
def ordinal(n):
    n = int(n)
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def rec_str(w, l, t=0):
    return f"{w}-{l}" + (f"-{t}" if t else "")


def num(x):
    try:
        f = float(x)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def line_str(x):
    """A spread from one team's point of view: -3 means favored by 3."""
    x = num(x)
    if x is None:
        return ""
    if x == 0:
        return "PK"
    s = f"{x:+.1f}".replace(".0", "")
    return s


def week_label(week):
    return WEEK_LABELS.get(int(week), f"Week {int(week)}")


def short_week(season, week, current_season):
    w = WEEK_LABELS.get(int(week), f"Wk {int(week)}")
    return w if season == current_season else f"{season} {w}"


def kickoff_str(gameday, gametime):
    try:
        d = dt.datetime.strptime(f"{gameday} {gametime}", "%Y-%m-%d %H:%M")
        return d.strftime("%a %b %-d, %-I:%M %p ET")
    except Exception:
        return str(gameday)


def passer_rating(cmp, att, yds, td, ints):
    if not att:
        return None
    a = max(0, min(2.375, (cmp / att - 0.3) * 5))
    b = max(0, min(2.375, (yds / att - 3) * 0.25))
    c = max(0, min(2.375, td / att * 20))
    d = max(0, min(2.375, 2.375 - ints / att * 25))
    return round((a + b + c + d) / 6 * 100, 1)


# ---------------------------------------------------------------- load
FIRST_SITE_SEASON = int(os.environ.get("FIRST_SITE_SEASON", "2025"))


def past_to_build(season):
    """Finished seasons shown on the site that haven't been built yet (built once, then left alone)."""
    force = os.environ.get("REBUILD_PAST") == "1"
    return [s for s in range(FIRST_SITE_SEASON, season)
            if force or not os.path.exists(os.path.join(OUT, str(s), "week-1.json"))]


def load():
    print("Downloading nflverse data…")
    games = read_csv(fetch("schedules", "games.csv"))
    teams = read_csv(fetch("teams", "teams_colors_logos.csv"))
    season = int(games["season"].max())
    past = past_to_build(season)
    need = sorted({season - 1, season} | {x for p in past for x in (p - 1, p)})
    data = {"games": games, "teams": teams, "season": season, "past": past,
            "team_week": [], "player_week": [], "inj": [], "pbp": [], "depth": []}
    for s in sorted({season} | set(past)):
        p = fetch("depth_charts", f"depth_charts_{s}.csv", required=False)
        if p:
            d = read_csv(p, usecols=["dt", "team", "player_name", "gsis_id", "pos_grp", "pos_abb", "pos_slot", "pos_rank"])
            d["day"] = d["dt"].astype(str).str[:10]
            data["depth"].append(d[d["pos_rank"] <= 12])
    for s in need:
        data["team_week"].append(read_csv(fetch("stats_team", f"stats_team_week_{s}.csv", required=False)))
        data["player_week"].append(read_csv(fetch("stats_player", f"stats_player_week_{s}.csv", required=False)))
        data["inj"].append(read_csv(fetch("injuries", f"injuries_{s}.csv", required=False)))
        pbp_cols = ["game_id", "season", "week", "posteam", "defteam", "third_down_converted",
                    "third_down_failed", "yardline_100", "fixed_drive", "fixed_drive_result", "weather", "temp", "wind"]
        p = fetch("pbp", f"play_by_play_{s}.csv.gz", required=False)
        data["pbp"].append(read_csv(p, usecols=lambda c: c in pbp_cols) if p else pd.DataFrame())
    data["snaps"] = [read_csv(fetch("snap_counts", f"snap_counts_{s}.csv", required=False),
                              usecols=lambda c: c in ("season", "week", "team", "player", "offense_snaps", "offense_pct",
                                                      "defense_snaps", "defense_pct", "st_pct")) for s in need]
    for k in ("team_week", "player_week", "inj", "pbp", "depth", "snaps"):
        frames = [f for f in data[k] if not f.empty]
        data[k] = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    pw = data["player_week"]
    if not pw.empty:  # keep only the columns the site uses; makes row loops much faster
        keep = ["player_id", "player_display_name", "position", "team", "opponent_team", "season", "season_type",
                "week", "game_id", "def_fumbles_forced"] + STAT_COLS
        data["player_week"] = pw[[c for c in dict.fromkeys(keep) if c in pw]].copy()
    return data


# ---------------------------------------------------------------- team-game table
def team_games(games, conf, wx=None):
    wx = wx or {}
    """One row per team per finished game, with ATS and over/under results."""
    g = games[games["result"].notna()].copy()
    rows = []
    for r in g.itertuples(index=False):
        for side in ("home", "away"):
            home = side == "home"
            team = r.home_team if home else r.away_team
            opp = r.away_team if home else r.home_team
            pf = r.home_score if home else r.away_score
            pa = r.away_score if home else r.home_score
            sl = num(r.spread_line)
            line = (-sl if home else sl) if sl is not None else None
            margin = pf - pa
            ats = None
            if line is not None:
                c = margin + line
                ats = "W" if c > 0 else "L" if c < 0 else "P"
            tl = num(r.total_line)
            ou = None
            if tl is not None:
                tot = pf + pa
                ou = "O" if tot > tl else "U" if tot < tl else "P"
            rows.append({
                "season": r.season, "week": r.week, "game_type": r.game_type, "gameday": r.gameday,
                "game_id": r.game_id, "team": team, "opp": opp, "home": home,
                "neutral": r.location == "Neutral", "pf": pf, "pa": pa,
                "res": "W" if margin > 0 else "L" if margin < 0 else "T",
                "line": line, "ats": ats, "ou": ou,
                "div": bool(r.div_game), "conf": conf.get(team) == conf.get(opp),
                "wx": "Indoors" if r.roof in ("dome", "closed") else wx.get(r.game_id, ""),
            })
    return pd.DataFrame(rows)


def wlt(df, col="res", w="W", l="L", t="T"):
    return rec_str((df[col] == w).sum(), (df[col] == l).sum(), (df[col] == t).sum())


def records(tg):
    """Records and ATS splits for one team's rows."""
    ats = tg[tg["ats"].notna()]
    ou = tg[tg["ou"].notna()]
    home = tg[tg["home"] & ~tg["neutral"]]
    away = tg[~tg["home"] & ~tg["neutral"]]
    fav = ats[ats["line"] < 0]
    dog = ats[ats["line"] > 0]
    last5 = tg.sort_values(["season", "week"]).tail(5)
    return {
        "record": wlt(tg), "home": wlt(home), "away": wlt(away),
        "division": wlt(tg[tg["div"]]), "conference": wlt(tg[tg["conf"]]),
        "last5": wlt(last5),
        "ats": wlt(ats, "ats", "W", "L", "P"),
        "atsHome": wlt(ats[ats["home"] & ~ats["neutral"]], "ats", "W", "L", "P"),
        "atsAway": wlt(ats[~ats["home"] & ~ats["neutral"]], "ats", "W", "L", "P"),
        "atsFav": wlt(fav, "ats", "W", "L", "P"),
        "atsDog": wlt(dog, "ats", "W", "L", "P"),
        "atsDiv": wlt(ats[ats["div"]], "ats", "W", "L", "P"),
        "atsLast5": wlt(ats.sort_values(["season", "week"]).tail(5), "ats", "W", "L", "P"),
        "ou": wlt(ou, "ou", "O", "U", "P"),
    }


# ---------------------------------------------------------------- league rankings
METRICS = [
    # side, key, label, higher is better, kind
    ("off", "ppg", "Points / game", True, "avg"),
    ("off", "ypg", "Total yards / game", True, "avg"),
    ("off", "passYpg", "Passing yards / game", True, "avg"),
    ("off", "rushYpg", "Rushing yards / game", True, "avg"),
    ("off", "third", "3rd down %", True, "pct"),
    ("off", "redZone", "Red zone TD %", True, "pct"),
    ("off", "giveaways", "Giveaways", False, "total"),
    ("def", "ppg", "Points allowed / game", False, "avg"),
    ("def", "ypg", "Yards allowed / game", False, "avg"),
    ("def", "passYpg", "Pass yards allowed / game", False, "avg"),
    ("def", "rushYpg", "Rush yards allowed / game", False, "avg"),
    ("def", "sacks", "Sacks", True, "total"),
    ("def", "takeaways", "Takeaways", True, "total"),
    ("def", "third", "Opp. 3rd down %", False, "pct"),
    ("tot", "toDiff", "Turnover differential", True, "total"),
]


def league_table(data, tg_all, season, before_week):
    """Per-team stats and NFL ranks using games of `season` before `before_week`."""
    tw = data["team_week"]
    if tw.empty:
        return None
    tw = tw[(tw["season"] == season) & (tw["week"] < before_week)].copy()
    if tw.empty:
        return None
    tw["net_pass"] = tw["passing_yards"].fillna(0) - tw["sack_yards_lost"].fillna(0)
    tw["rush"] = tw["rushing_yards"].fillna(0)
    tw["fum_lost"] = (tw["sack_fumbles_lost"].fillna(0) + tw["rushing_fumbles_lost"].fillna(0)
                      + tw["receiving_fumbles_lost"].fillna(0))
    tw["give"] = tw["passing_interceptions"].fillna(0) + tw["fum_lost"]
    opp = tw[["game_id", "team", "net_pass", "rush", "fum_lost", "give"]].rename(
        columns={"team": "opponent_team", "net_pass": "o_pass", "rush": "o_rush", "fum_lost": "o_fum", "give": "o_give"})
    tw = tw.merge(opp, on=["game_id", "opponent_team"], how="left")
    tw["take"] = tw["def_interceptions"].fillna(0) + tw["o_fum"].fillna(0)

    pts = tg_all[(tg_all["season"] == season) & (tg_all["week"] < before_week)][["game_id", "team", "pf", "pa"]]
    tw = tw.merge(pts, on=["game_id", "team"], how="left")

    agg = tw.groupby("team").agg(
        g=("game_id", "nunique"), pf=("pf", "sum"), pa=("pa", "sum"),
        pas=("net_pass", "sum"), rus=("rush", "sum"), opas=("o_pass", "sum"), orus=("o_rush", "sum"),
        give=("give", "sum"), take=("take", "sum"), sacks=("def_sacks", "sum"))

    t = pd.DataFrame(index=agg.index)
    t["off.ppg"] = agg["pf"] / agg["g"]
    t["off.passYpg"] = agg["pas"] / agg["g"]
    t["off.rushYpg"] = agg["rus"] / agg["g"]
    t["off.ypg"] = (agg["pas"] + agg["rus"]) / agg["g"]
    t["off.giveaways"] = agg["give"]
    t["def.ppg"] = agg["pa"] / agg["g"]
    t["def.passYpg"] = agg["opas"] / agg["g"]
    t["def.rushYpg"] = agg["orus"] / agg["g"]
    t["def.ypg"] = (agg["opas"] + agg["orus"]) / agg["g"]
    t["def.sacks"] = agg["sacks"]
    t["def.takeaways"] = agg["take"]
    t["tot.toDiff"] = agg["take"] - agg["give"]

    pbp = data["pbp"]
    if not pbp.empty:
        p = pbp[(pbp["season"] == season) & (pbp["week"] < before_week)]
        conv = p.groupby("posteam")[["third_down_converted", "third_down_failed"]].sum()
        t["off.third"] = conv.third_down_converted / (conv.third_down_converted + conv.third_down_failed) * 100
        dconv = p.groupby("defteam")[["third_down_converted", "third_down_failed"]].sum()
        t["def.third"] = dconv.third_down_converted / (dconv.third_down_converted + dconv.third_down_failed) * 100
        d = p[p["fixed_drive"].notna() & p["posteam"].notna()]
        drives = d.groupby(["game_id", "posteam", "fixed_drive"]).agg(
            yl=("yardline_100", "min"), res=("fixed_drive_result", "first"))
        rz = drives[drives.yl <= 20].reset_index()
        rz["td"] = rz.res == "Touchdown"
        rzt = rz.groupby("posteam").td.mean() * 100
        t["off.redZone"] = rzt

    ranks = {}
    for side, key, _, hib, _ in METRICS:
        col = f"{side}.{key}"
        if col in t:
            ranks[col] = t[col].rank(ascending=not hib, method="min")
    return {"t": t, "r": ranks}


def team_rankings(lt, team):
    out = {"off": {}, "def": {}, "tot": {}}
    if lt is None or team not in lt["t"].index:
        return out
    t = lt["t"].loc[team]
    for side, key, _, _, kind in METRICS:
        col = f"{side}.{key}"
        v = num(t.get(col)) if col in t else None
        if v is None:
            continue
        if kind == "avg":
            vs = f"{v:.1f}"
        elif kind == "pct":
            vs = f"{v:.1f}%"
        else:
            vs = f"{v:+.0f}" if key == "toDiff" else f"{v:.0f}"
        r = num(lt["r"][col].get(team))
        out[side][key] = {"v": vs, "r": ordinal(r) if r else ""}
    return out


# ---------------------------------------------------------------- players
def player_block(pw, team, season, before_week, cur_season):
    p = pw[(pw["team"] == team) & (pw["season"] == season) & (pw["week"] < before_week)]
    if p.empty:
        return []
    out = []

    def recent(rows, fmt):
        last = rows.sort_values("week").tail(3)
        return " · ".join(f"Wk{int(r.week)} {fmt(r)}" for r in last.itertuples())

    s = lambda df, c: float(df[c].fillna(0).sum()) if c in df else 0.0

    qbs = p[p["position"] == "QB"].groupby("player_id")
    if len(qbs):
        pid = qbs["attempts"].sum().idxmax()
        q = p[p["player_id"] == pid]
        cmp_, att, yds, td, it = s(q, "completions"), s(q, "attempts"), s(q, "passing_yards"), s(q, "passing_tds"), s(q, "passing_interceptions")
        rate = passer_rating(cmp_, att, yds, td, it)
        out.append({
            "name": q["player_display_name"].iloc[0], "pos": "QB", "g": int(q["week"].nunique()),
            "season": f"{int(cmp_)}/{int(att)}, {int(yds):,} yds, {int(td)} TD, {int(it)} INT" + (f", {rate} rtg" if rate else "")
                      + (f" · {int(s(q, 'rushing_yards'))} rush yds" if s(q, "rushing_yards") >= 100 else ""),
            "recent": recent(q, lambda r: f"{int(r.passing_yards or 0)} yds {int(r.passing_tds or 0)} TD {int(r.passing_interceptions or 0)} INT"),
        })

    rbs = p[p["position"] == "RB"].groupby("player_id")["carries"].sum().sort_values(ascending=False).head(2)
    for pid in rbs.index:
        q = p[p["player_id"] == pid]
        car, yds, td = s(q, "carries"), s(q, "rushing_yards"), s(q, "rushing_tds")
        if car < 10:
            continue
        out.append({
            "name": q["player_display_name"].iloc[0], "pos": "RB", "g": int(q["week"].nunique()),
            "season": f"{int(car)} car, {int(yds):,} yds ({yds / car:.1f} ypc), {int(td)} TD · {int(s(q, 'receptions'))} rec, {int(s(q, 'receiving_yards'))} yds",
            "recent": recent(q, lambda r: f"{int(r.carries or 0)}-{int(r.rushing_yards or 0)}"),
        })

    wr = p[p["position"].isin(["WR", "TE"])].groupby("player_id")["receiving_yards"].sum().sort_values(ascending=False).head(3)
    for pid in wr.index:
        q = p[p["player_id"] == pid]
        out.append({
            "name": q["player_display_name"].iloc[0], "pos": q["position"].iloc[0], "g": int(q["week"].nunique()),
            "season": f"{int(s(q, 'receptions'))} rec ({int(s(q, 'targets'))} tgt), {int(s(q, 'receiving_yards')):,} yds, {int(s(q, 'receiving_tds'))} TD",
            "recent": recent(q, lambda r: f"{int(r.receptions or 0)}-{int(r.receiving_yards or 0)}"),
        })

    d = p.copy()
    d["tk"] = d["def_tackles_solo"].fillna(0) + d["def_tackle_assists"].fillna(0)
    g = d.groupby("player_id").agg(tk=("tk", "sum"), sk=("def_sacks", "sum"), it=("def_interceptions", "sum"),
                                   pd_=("def_pass_defended", "sum"), ff=("def_fumbles_forced", "sum"))
    g["score"] = g.sk * 4 + g.it * 4 + g.ff * 2 + g.pd_ * 0.7 + g.tk * 0.15
    for pid in g.sort_values("score", ascending=False).head(3).index:
        q = d[d["player_id"] == pid]
        r = g.loc[pid]
        if r.score <= 0:
            continue
        parts = [f"{int(r.tk)} tkl", f"{r.sk:g} sacks", f"{int(r.it)} INT"]
        if r.pd_:
            parts.append(f"{int(r.pd_)} PD")
        if r.ff:
            parts.append(f"{int(r.ff)} FF")
        out.append({"name": q["player_display_name"].iloc[0], "pos": q["position"].iloc[0],
                    "g": int(q["week"].nunique()), "season": ", ".join(parts), "recent": ""})
    return out


def injury_block(inj, team, season, week):
    if inj.empty:
        return []
    i = inj[(inj["team"] == team) & (inj["season"] == season) & (inj["week"] == week)]
    out = []
    for r in i.itertuples():
        status = r.report_status if isinstance(r.report_status, str) else ""
        prac = r.practice_status if isinstance(r.practice_status, str) else ""
        if not status and (not prac or prac.startswith("Full")):
            continue
        injury = next((x for x in (r.report_primary_injury, r.practice_primary_injury) if isinstance(x, str)), "")
        prac_short = {"Did Not Participate In Practice": "DNP", "Limited Participation in Practice": "Limited",
                      "Full Participation in Practice": "Full"}.get(prac, prac)
        out.append({"name": r.full_name, "pos": r.position, "injury": injury,
                    "status": status or "No game status", "practice": prac_short})
    out.sort(key=lambda x: (STATUS_ORDER.get(x["status"], 3), x["name"]))
    return out


# ---------------------------------------------------------------- per game
def recent_games(tg_team, season, n=6, opp_rank=None):
    rows = tg_team.sort_values(["season", "week"]).tail(n).iloc[::-1]
    out = []
    for r in rows.itertuples():
        od, oo = opp_rank(r.season, r.opp) if opp_rank else ("", "")
        out.append({
            "week": short_week(r.season, r.week, season),
            "opp": ("vs " if r.home else "@ ") + r.opp,
            "result": f"{r.res} {int(r.pf)}-{int(r.pa)}",
            "line": line_str(r.line), "ats": r.ats or "", "ou": r.ou or "", "wx": r.wx,
            "oppD": od, "oppO": oo,
        })
    return out


def h2h(games, a, h, before_day, n=5):
    g = games[(((games.home_team == a) & (games.away_team == h)) | ((games.home_team == h) & (games.away_team == a)))
              & games.result.notna() & (games.gameday < before_day)].sort_values("gameday").tail(n).iloc[::-1]
    out = []
    for r in g.itertuples():
        hs, as_ = int(r.home_score), int(r.away_score)
        winner = r.home_team if hs > as_ else r.away_team if as_ > hs else "Tie"
        sl = num(r.spread_line)
        cover = ""
        if sl is not None:
            c = (hs - as_) - sl
            cover = r.home_team if c > 0 else r.away_team if c < 0 else "Push"
        out.append({"date": f"{r.season} {WEEK_LABELS.get(int(r.week), 'Wk ' + str(int(r.week)))}",
                    "winner": winner, "score": f"{r.away_team} {as_} @ {r.home_team} {hs}", "ats": cover})
    return out


def trends(name, rec, role_fav, is_home, div):
    t = []
    if rec["atsLast5"] != "0-0":
        t.append(f"{name} are {rec['atsLast5']} ATS in their last 5 games.")
    if role_fav is True and rec["atsFav"] != "0-0":
        t.append(f"{name} are {rec['atsFav']} ATS as a favorite this season.")
    if role_fav is False and rec["atsDog"] != "0-0":
        t.append(f"{name} are {rec['atsDog']} ATS as an underdog this season.")
    loc = rec["atsHome"] if is_home else rec["atsAway"]
    if loc != "0-0":
        t.append(f"{name} are {loc} ATS {'at home' if is_home else 'on the road'}.")
    if div and rec["atsDiv"] != "0-0":
        t.append(f"{name} are {rec['atsDiv']} ATS in division games.")
    if rec["ou"] != "0-0":
        t.append(f"{name} games: {rec['ou']} over/under (O-U-P).")
    return t


def game_info(r, wx_actual, forecasts):
    sl, tl = num(r.spread_line), num(r.total_line)
    if sl is None:
        spread = ""
    elif sl > 0:
        spread = f"{r.home_team} -{sl:g}"
    elif sl < 0:
        spread = f"{r.away_team} -{-sl:g}"
    else:
        spread = "PK"
    info = {
        "id": r.game_id, "away": r.away_team, "home": r.home_team,
        "kickoff": kickoff_str(r.gameday, r.gametime), "gameday": r.gameday,
        "spread": spread, "spreadLine": sl, "total": f"{tl:g}" if tl is not None else "",
        "awayML": int(r.away_moneyline) if num(r.away_moneyline) is not None else None,
        "homeML": int(r.home_moneyline) if num(r.home_moneyline) is not None else None,
        "div": bool(r.div_game), "neutral": r.location == "Neutral",
        "stadium": r.stadium if isinstance(r.stadium, str) else "",
        "roof": r.roof if isinstance(r.roof, str) else "",
        "temp": int(r.temp) if num(r.temp) is not None else None,
        "wind": int(r.wind) if num(r.wind) is not None else None,
        "awayRest": int(r.away_rest) if num(r.away_rest) is not None else None,
        "homeRest": int(r.home_rest) if num(r.home_rest) is not None else None,
        "awayQB": r.away_qb_name if isinstance(r.away_qb_name, str) else "",
        "homeQB": r.home_qb_name if isinstance(r.home_qb_name, str) else "",
        "awayQBId": r.away_qb_id if isinstance(r.away_qb_id, str) else "",
        "homeQBId": r.home_qb_id if isinstance(r.home_qb_id, str) else "",
        "final": None,
    }
    roof = info["roof"]
    if roof in ("dome", "closed"):
        info["weather"] = {"kind": "indoors", "text": "Indoors" + (" (roof closed)" if roof == "closed" else " (dome)")}
    elif num(r.result) is not None and wx_actual.get(r.game_id):
        info["weather"] = {"kind": "actual", "text": wx_actual[r.game_id]}
    elif r.game_id in forecasts:
        f = forecasts[r.game_id]
        info["weather"] = {"kind": "forecast", "text": f["text"], "asOf": f["asOf"],
                           "temp": f.get("temp"), "wind": f.get("wind"), "pop": f.get("pop"), "snow": f.get("snow"),
                           "note": "Retractable roof, may be closed" if roof == "open" or r.stadium_id in RETRACTABLE else ""}
    else:
        info["weather"] = None
    if num(r.result) is not None:
        hs, as_ = int(r.home_score), int(r.away_score)
        f = {"score": f"{r.away_team} {as_}, {r.home_team} {hs}"}
        if sl is not None:
            c = (hs - as_) - sl
            f["cover"] = r.home_team if c > 0 else r.away_team if c < 0 else "Push"
        if tl is not None:
            f["ou"] = "Over" if hs + as_ > tl else "Under" if hs + as_ < tl else "Push"
        info["final"] = f
    return info



# ---------------------------------------------------------------- weather
STADIUMS = {  # stadium_id: (lat, lon)
    "ATL97": (33.7554, -84.4008), "BAL00": (39.2780, -76.6227), "BOS00": (42.0909, -71.2643),
    "BUF00": (42.7738, -78.7870), "BUF01": (42.7738, -78.7870), "CAR00": (35.2258, -80.8528),
    "CHI98": (41.8623, -87.6167), "CIN00": (39.0955, -84.5161), "CLE00": (41.5061, -81.6995),
    "DAL00": (32.7473, -97.0945), "DEN00": (39.7439, -105.0201), "DET00": (42.3400, -83.0456),
    "GNB00": (44.5013, -88.0622), "HOU00": (29.6847, -95.4107), "IND00": (39.7601, -86.1639),
    "JAX00": (30.3239, -81.6373), "KAN00": (39.0489, -94.4839), "LAX01": (33.9535, -118.3392),
    "MIA00": (25.9580, -80.2389), "MIN01": (44.9737, -93.2577), "NAS00": (36.1665, -86.7713),
    "NOR00": (29.9511, -90.0812), "NYC01": (40.8135, -74.0745), "PHI00": (39.9008, -75.1675),
    "PHO00": (33.5276, -112.2626), "PIT00": (40.4468, -80.0158), "SEA00": (47.5952, -122.3316),
    "SFO01": (37.4030, -121.9700), "TAM00": (27.9759, -82.5033), "VEG00": (36.0909, -115.1833),
    "WAS00": (38.9077, -76.8645), "LON00": (51.5560, -0.2796), "LON02": (51.6043, -0.0664),
    "MEX00": (19.3029, -99.1505), "MUN01": (48.2188, 11.6247), "MAD01": (40.4531, -3.6883),
    "PAR00": (48.9245, 2.3602), "RIO00": (-22.9122, -43.2302), "MEL00": (-37.8200, 144.9834),
}
RETRACTABLE = {"ATL97", "HOU00", "IND00", "PHO00", "DAL00"}
WX_CODES = [(0, "Clear"), (1, "Mostly clear"), (2, "Partly cloudy"), (3, "Cloudy"), (48, "Fog"),
            (57, "Drizzle"), (67, "Rain"), (77, "Snow"), (82, "Rain showers"), (86, "Snow showers"),
            (99, "Thunderstorms")]


def wx_word(code):
    for top, word in WX_CODES:
        if code <= top:
            return word
    return ""


def short_weather(w):
    """'Sunny Temp: 78° F, Humidity: 70%, Wind: SW 6 mph' -> 'Sunny, 78°F, wind SW 6'"""
    if not isinstance(w, str) or not w.strip():
        return ""
    import re
    cond = w.split("Temp:")[0].strip(" ,")
    t = re.search(r"Temp:\s*(-?\d+)", w)
    wd = re.search(r"Wind:\s*([A-Za-z]*)\s*(\d+)", w)
    parts = [cond] if cond else []
    if t:
        parts.append(f"{t.group(1)}°F")
    if wd:
        parts.append(f"wind {(wd.group(1) + ' ') if wd.group(1) else ''}{wd.group(2)} mph")
    elif re.search(r"Wind:\s*(calm|0)", w, re.I):
        parts.append("calm")
    return ", ".join(parts)


def fetch_forecasts(games, season):
    """Open-Meteo forecast at kickoff for upcoming outdoor/retractable games in the next 7 days."""
    path = os.path.join(OUT, f"weather_{season}.json")
    try:
        cache = json.load(open(path))
    except Exception:
        cache = {}
    today = dt.date.today()
    up = games[(games.season == season) & games.result.isna()].copy()
    up["d"] = pd.to_datetime(up.gameday).dt.date
    up = up[(up.d >= today) & (up.d <= today + dt.timedelta(days=7))]
    by_stadium = {}
    for r in up.itertuples():
        roof = r.roof if isinstance(r.roof, str) else ""
        if roof == "dome" or r.stadium_id not in STADIUMS:
            continue
        by_stadium.setdefault(r.stadium_id, []).append(r)
    for sid, rows in by_stadium.items():
        lat, lon = STADIUMS[sid]
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
               "&hourly=temperature_2m,precipitation_probability,weather_code,wind_speed_10m,wind_gusts_10m,snowfall"
               "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch"
               "&timezone=America%%2FNew_York&forecast_days=9" % (lat, lon))
        try:
            mock = os.environ.get("WEATHER_MOCK")
            if mock:
                h = json.load(open(mock))["hourly"]
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "nfl-picks-site"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    h = json.load(resp)["hourly"]
        except Exception as e:
            print(f"  weather for {sid} failed ({e}); keeping last forecast")
            continue
        times = h.get("time", [])
        for r in rows:
            hh = int(str(r.gametime).split(":")[0]) if isinstance(r.gametime, str) else 13
            # kickoff hour plus the next 3 hours (about the length of a game)
            want = [f"{r.gameday}T{(hh + k):02d}:00" for k in range(4) if hh + k < 24]
            idx = [times.index(t) for t in want if t in times]
            if not idx:
                continue
            g = lambda k, i: (h.get(k) or [None] * len(times))[i]
            i0 = idx[0]
            temp = g("temperature_2m", i0)
            winds = [g("wind_speed_10m", i) or 0 for i in idx]
            gusts = [g("wind_gusts_10m", i) or 0 for i in idx]
            pops = [g("precipitation_probability", i) or 0 for i in idx]
            snow = sum(g("snowfall", i) or 0 for i in idx)
            codes = [g("weather_code", i) or 0 for i in idx]
            parts = [wx_word(max(codes))]
            if temp is not None:
                parts.append(f"{round(temp)}°F")
            parts.append(f"wind {round(max(winds))} mph" + (f" (gusts {round(max(gusts))})" if max(gusts) >= max(winds) + 8 else ""))
            if max(pops) >= 20:
                snowy = snow > 0 or 71 <= max(codes) <= 77 or 85 <= max(codes) <= 86
                parts.append(f"{round(max(pops))}% chance of {'snow' if snowy else 'rain'}")
            if snow >= 0.5:
                parts.append(f"~{snow:.1f} in. snow")
            cache[r.game_id] = {"text": ", ".join(p for p in parts if p), "asOf": today.isoformat(),
                                "temp": round(temp) if temp is not None else None, "wind": round(max(winds)),
                                "pop": round(max(pops)), "snow": bool(snowy) if max(pops) >= 20 else False}
    json.dump(cache, open(path, "w"), separators=(",", ":"))
    return cache


# ---------------------------------------------------------------- weather history
import re as _re

def parse_weather(text, temp=None, wind=None):
    """Return (temp, wind, precip) from a game-day weather string plus any numeric columns."""
    t = num(temp)
    w = num(wind)
    p = ""
    if isinstance(text, str):
        if t is None:
            m = _re.search(r"Temp:\s*(-?\d+)", text)
            t = float(m.group(1)) if m else None
        if w is None:
            m = _re.search(r"Wind:\s*[A-Za-z]*\s*(\d+)", text)
            w = float(m.group(1)) if m else (0.0 if _re.search(r"Wind:\s*calm", text, _re.I) else None)
        cond = _re.sub(r"(\d+\s*%\s*)?chance of [a-z ]+", "", text.split("Temp:")[0].lower())
        cond = _re.sub(r"\bno (rain|snow)\b", "", cond)
        if _re.search(r"snow|flurr|sleet|wintry", cond):
            p = "snow"
        elif _re.search(r"rain|shower|drizzle|storm|thunder", cond):
            p = "rain"
    return t, w, p


BUCKETS = [
    ("wind20", "20+ mph wind", lambda t, w, p: w is not None and w >= 20),
    ("wind15", "15–19 mph wind", lambda t, w, p: w is not None and 15 <= w < 20),
    ("freezing", "32°F or colder", lambda t, w, p: t is not None and t <= 32),
    ("cold", "33–40°F", lambda t, w, p: t is not None and 32 < t <= 40),
    ("snow", "Snow", lambda t, w, p: p == "snow"),
    ("rain", "Rain", lambda t, w, p: p == "rain"),
]
NICE = lambda t, w, p: t is not None and t > 50 and w is not None and w < 10 and not p


def wx_games_table(data, games, season):
    """All outdoor games since 2010 with parsed weather and betting results."""
    frames = []
    path = os.path.join(os.environ.get("CACHE_DIR", "cache"), "wx_games.csv")
    if os.path.exists(path):
        frames.append(pd.read_csv(path))
    pbp = data["pbp"]
    if not pbp.empty and "weather" in pbp:
        frames.append(pbp[["game_id", "weather"] + [c for c in ("temp", "wind") if c in pbp]].drop_duplicates("game_id"))
    if not frames:
        return pd.DataFrame()
    wx = pd.concat(frames, ignore_index=True).drop_duplicates("game_id", keep="last")
    g = games[games.result.notna() & (games.season >= 2010) & ~games.roof.isin(["dome", "closed"])]
    g = g.merge(wx, on="game_id", how="left", suffixes=("", "_pbp"))
    rows = []
    for r in g.itertuples(index=False):
        t, w, p = parse_weather(getattr(r, "weather", None), r.temp if num(r.temp) is not None else getattr(r, "temp_pbp", None),
                                r.wind if num(r.wind) is not None else getattr(r, "wind_pbp", None))
        sl, tl = num(r.spread_line), num(r.total_line)
        margin = r.home_score - r.away_score
        tot = r.home_score + r.away_score
        fav_ats = None
        if sl is not None and sl != 0:
            c = margin - sl if sl > 0 else -(margin - sl)  # favorite's cover margin
            fav_ats = "W" if c > 0 else "L" if c < 0 else "P"
        ou = None if tl is None else ("O" if tot > tl else "U" if tot < tl else "P")
        rows.append({"game_id": r.game_id, "season": r.season, "gameday": r.gameday, "home": r.home_team,
                     "away": r.away_team, "hs": r.home_score, "ascore": r.away_score, "sl": sl, "tl": tl,
                     "tot": tot, "vs_total": (tot - tl) if tl is not None else None, "fav_ats": fav_ats, "ou": ou,
                     "temp": t, "wind": w, "precip": p,
                     "home_qb": getattr(r, "home_qb_id", None), "away_qb": getattr(r, "away_qb_id", None)})
    t = pd.DataFrame(rows)
    for key, _, test in BUCKETS:
        t[key] = [test(a, b, c) for a, b, c in zip(t.temp, t.wind, t.precip)]
    t["nice"] = [NICE(a, b, c) for a, b, c in zip(t.temp, t.wind, t.precip)]
    return t


def qb_games_table(data):
    frames = []
    path = os.path.join(os.environ.get("CACHE_DIR", "cache"), "qb_games.csv")
    if os.path.exists(path):
        frames.append(pd.read_csv(path))
    pw = data["player_week"]
    if not pw.empty:
        q = pw[(pw["position"] == "QB") & (pw["attempts"].fillna(0) > 0)]
        frames.append(q[["player_id", "player_display_name", "game_id", "season", "completions", "attempts",
                         "passing_yards", "passing_tds", "passing_interceptions"]])
    return pd.concat(frames, ignore_index=True).drop_duplicates(["player_id", "game_id"]) if frames else pd.DataFrame()


def match_buckets(weather, final_wx):
    """Which history buckets fit this game's forecast or game-day weather."""
    if not weather or weather.get("kind") == "indoors":
        return []
    if weather["kind"] == "forecast":
        t, w = weather.get("temp"), weather.get("wind")
        pop = weather.get("pop") or 0
        p = ("snow" if weather.get("snow") else "rain") if pop >= 50 else ""
    else:
        t, w, p = final_wx
    return [k for k, _, test in BUCKETS if test(t, w, p)]


def pct(a, b):
    return f"{round(100 * a / b)}%" if b else ""


def league_line(df):
    n = len(df)
    ou = df[df.ou.notna()]
    o, u, p = (ou.ou == "O").sum(), (ou.ou == "U").sum(), (ou.ou == "P").sum()
    fa = df[df.fav_ats.notna()]
    fw, fl, fp = (fa.fav_ats == "W").sum(), (fa.fav_ats == "L").sum(), (fa.fav_ats == "P").sum()
    vt = df.vs_total.dropna()
    return {"n": int(n), "pts": f"{df.tot.mean():.1f}" if n else "",
            "vsTotal": f"{vt.mean():+.1f}" if len(vt) else "",
            "ou": rec_str(o, u, p), "underPct": pct(u, o + u),
            "favAts": rec_str(fw, fl, fp), "favPct": pct(fw, fw + fl)}


def weather_history(wxt, qbt, info, season, names):
    if wxt is None or wxt.empty:
        return None
    w = info.get("weather")
    final_wx = (None, None, "")
    if w and w.get("kind") == "actual":
        row = wxt[wxt.game_id == info["id"]]
        if len(row):
            final_wx = (num(row.temp.iloc[0]), num(row.wind.iloc[0]), row.precip.iloc[0] or "")
    keys = match_buckets(w, final_wx)
    if not keys:
        return None
    past = wxt[wxt.gameday < info["gameday"]]
    labels = dict((k, l) for k, l, _ in BUCKETS)
    out = {"since": int(past.season.min()) if len(past) else None, "baseline": league_line(past[past.nice]),
           "league": [], "teams": [], "qbs": []}
    for k in keys:
        out["league"].append({"label": labels[k], **league_line(past[past[k]])})

    recent = past[past.season >= season - 5]
    cond = recent[recent[keys].any(axis=1)]
    for team in (info["away"], info["home"]):
        tg = cond[(cond.home == team) | (cond.away == team)]
        w_ = l_ = t_ = aw = al = ap = o = u = p = 0
        rows = []
        for r in tg.itertuples(index=False):
            home = r.home == team
            pf, pa = (r.hs, r.ascore) if home else (r.ascore, r.hs)
            rows.append((home, pf, pa, r.sl, r.ou))
        for home, pf, pa, sl, ou in rows:
            w_ += pf > pa
            l_ += pf < pa
            t_ += pf == pa
            if sl is not None and not (isinstance(sl, float) and math.isnan(sl)):
                line = -sl if home else sl
                c = pf - pa + line
                aw += c > 0
                al += c < 0
                ap += c == 0
            if isinstance(ou, str):
                o += ou == "O"
                u += ou == "U"
                p += ou == "P"
        out["teams"].append({"abbr": team, "name": names.get(team, team), "n": len(rows),
                             "record": rec_str(w_, l_, t_), "ats": rec_str(aw, al, ap), "ou": rec_str(o, u, p),
                             "pf": f"{sum(x[1] for x in rows) / len(rows):.1f}" if rows else "",
                             "pa": f"{sum(x[2] for x in rows) / len(rows):.1f}" if rows else ""})

    if qbt is not None and not qbt.empty:
        bad_ids = set(cond.game_id)
        other_ids = set(recent.game_id) - bad_ids
        for side in ("away", "home"):
            qb_name = info.get(f"{side}QB") or ""
            qid = info.get(f"{side}QBId")
            if not qid:
                continue
            q = qbt[qbt.player_id == qid]
            def line(df):
                if df.empty:
                    return None
                c, a, y, td, it = (df[x].sum() for x in ("completions", "attempts", "passing_yards", "passing_tds", "passing_interceptions"))
                return {"g": int(len(df)), "rating": passer_rating(c, a, y, td, it),
                        "ypa": f"{y / a:.1f}" if a else "", "line": f"{int(td)} TD, {int(it)} INT"}
            bad = line(q[q.game_id.isin(bad_ids)])
            good = line(q[q.game_id.isin(other_ids)])
            if bad or good:
                out["qbs"].append({"name": qb_name, "team": info[side], "bad": bad, "other": good})
    out["labels"] = [labels[k] for k in keys]
    return out


# ---------------------------------------------------------------- depth charts
class DepthCharts:
    """Daily ESPN depth-chart snapshots (via nflverse), looked up as of a game day."""
    def __init__(self, df):
        self.snaps = {}
        self.days = {}
        if df is None or df.empty:
            return
        for (team, day), g in df.groupby(["team", "day"]):
            self.snaps[(team, day)] = g[g["dt"] == g["dt"].max()]
        for team, day in self.snaps:
            self.days.setdefault(team, []).append(day)
        for t in self.days:
            self.days[t].sort()

    def as_of(self, team, gameday):
        days = [d for d in self.days.get(team, []) if d <= gameday]
        return (days[-1], self.snaps[(team, days[-1])]) if days else (None, None)


def depth_block(dc, team, gameday, inj, season, week):
    day, snap = dc.as_of(team, gameday)
    if snap is None:
        return None
    status = {}
    if not inj.empty:
        i = inj[(inj["team"] == team) & (inj["season"] == season) & (inj["week"] == week)]
        for r in i.itertuples():
            if isinstance(r.report_status, str) and r.report_status:
                status[r.gsis_id] = r.report_status
                status[r.full_name] = r.report_status
    groups = []
    for name, test in (("Offense", lambda g: g != "Special Teams" and not g.endswith(" D")),
                       ("Defense", lambda g: g.endswith(" D")),
                       ("Special teams", lambda g: g == "Special Teams")):
        part = snap[snap["pos_grp"].map(test)]
        if part.empty:
            continue
        rows = []
        for slot, g in part.groupby("pos_slot"):
            g = g.sort_values("pos_rank").head(3)
            pos = g["pos_abb"].iloc[0]
            if name == "Special teams" and pos not in ("PK", "P", "KR", "PR", "LS"):
                continue
            rows.append({"pos": pos, "p": [[r.player_name, status.get(r.gsis_id) or status.get(r.player_name) or "",
                                            r.gsis_id if isinstance(r.gsis_id, str) else ""]
                                           for r in g.itertuples()]})
        if name == "Offense":
            order = {p: i for i, p in enumerate(["QB", "RB", "WR", "TE", "LT", "LG", "C", "RG", "RT"])}
            rows.sort(key=lambda r: order.get(r["pos"], 99))
        groups.append({"name": name, "formation": part["pos_grp"].iloc[0] if name != "Special teams" else "",
                       "rows": rows})
    return {"asOf": day, "groups": groups}


# ---------------------------------------------------------------- player cards
STAT_COLS = ["completions", "attempts", "passing_yards", "passing_tds", "passing_interceptions",
             "carries", "rushing_yards", "rushing_tds", "receptions", "targets", "receiving_yards", "receiving_tds",
             "def_tackles_solo", "def_tackle_assists", "def_tackles_for_loss", "def_sacks", "def_qb_hits",
             "def_interceptions", "def_pass_defended", "def_fumbles_forced", "def_tds",
             "fg_made", "fg_att", "pat_made", "pat_att"]


def _lines(r, g):
    """Readable stat lines for one player's totals (a Series) over g games."""
    v = lambda c: float(r.get(c, 0) or 0)
    out = []
    if v("attempts") >= 5:
        rate = passer_rating(v("completions"), v("attempts"), v("passing_yards"), v("passing_tds"), v("passing_interceptions"))
        out.append(f"Passing: {int(v('completions'))}/{int(v('attempts'))}, {int(v('passing_yards')):,} yds, "
                   f"{int(v('passing_tds'))} TD, {int(v('passing_interceptions'))} INT" + (f", {rate} rtg" if rate else ""))
    if v("carries") >= 3:
        out.append(f"Rushing: {int(v('carries'))} car, {int(v('rushing_yards')):,} yds "
                   f"({v('rushing_yards') / v('carries'):.1f} avg), {int(v('rushing_tds'))} TD")
    if v("targets") >= 2 or v("receptions") >= 1:
        out.append(f"Receiving: {int(v('receptions'))} rec ({int(v('targets'))} tgt), {int(v('receiving_yards')):,} yds, "
                   f"{int(v('receiving_tds'))} TD")
    tk = v("def_tackles_solo") + v("def_tackle_assists")
    if tk or v("def_sacks") or v("def_interceptions") or v("def_pass_defended"):
        parts = [f"{int(tk)} tackles ({int(v('def_tackles_solo'))} solo)"]
        for c, lab in (("def_tackles_for_loss", "TFL"), ("def_sacks", "sacks"), ("def_qb_hits", "QB hits"),
                       ("def_interceptions", "INT"), ("def_pass_defended", "PD"), ("def_fumbles_forced", "FF"),
                       ("def_tds", "TD")):
            if v(c):
                parts.append(f"{v(c):g} {lab}")
        out.append("Defense: " + ", ".join(parts))
    if v("fg_att") or v("pat_att"):
        out.append(f"Kicking: {int(v('fg_made'))}/{int(v('fg_att'))} FG ({pct(v('fg_made'), v('fg_att'))}), "
                   f"{int(v('pat_made'))}/{int(v('pat_att'))} XP")
    return out


def _game_line(r):
    v = lambda c: float(getattr(r, c, 0) or 0)
    bits = []
    if v("attempts") >= 5:
        bits.append(f"{int(v('completions'))}/{int(v('attempts'))} {int(v('passing_yards'))} yds {int(v('passing_tds'))} TD {int(v('passing_interceptions'))} INT")
    if v("carries") >= 3:
        bits.append(f"{int(v('carries'))} rush {int(v('rushing_yards'))} yds")
    if v("targets") >= 1:
        bits.append(f"{int(v('receptions'))} rec {int(v('receiving_yards'))} yds" + (f" {int(v('receiving_tds'))} TD" if v("receiving_tds") else ""))
    tk = v("def_tackles_solo") + v("def_tackle_assists")
    if tk or v("def_sacks") or v("def_interceptions"):
        d = f"{int(tk)} tkl"
        if v("def_sacks"):
            d += f" {v('def_sacks'):g} sk"
        if v("def_interceptions"):
            d += f" {int(v('def_interceptions'))} INT"
        bits.append(d)
    if v("fg_att") or v("pat_att"):
        bits.append(f"{int(v('fg_made'))}/{int(v('fg_att'))} FG")
    return ", ".join(bits)


def player_cards(data, ids_by_team, basis_season, basis_week):
    """Stats card for every depth-chart player, using games of basis_season before basis_week."""
    pw, sn = data["player_week"], data["snaps"]
    out = {}
    if pw.empty:
        return out
    p = pw[(pw["season"] == basis_season) & (pw["week"] < basis_week)]
    cols = [c for c in STAT_COLS if c in p]
    tot = p.groupby("player_id")[cols].sum()
    games = p.groupby("player_id")["week"].nunique()
    last3 = {pid: g.iloc[::-1] for pid, g in p.sort_values("week").groupby("player_id").tail(3).groupby("player_id")}
    snaps = None
    if not sn.empty:
        s = sn[(sn["season"] == basis_season) & (sn["week"] < basis_week)]
        snaps = s.groupby(["team", "player"]).agg(g=("week", "nunique"), off=("offense_pct", "mean"),
                                                   de=("defense_pct", "mean"), st=("st_pct", "mean"),
                                                   offn=("offense_snaps", "sum"), den=("defense_snaps", "sum"))
    label = (f"{basis_season} season through {week_label(basis_week - 1)}" if basis_week <= 22 else f"{basis_season} season")
    if basis_week == 19 and basis_season < data["season"]:
        label = f"{basis_season} regular season"
    for team, players in ids_by_team.items():
        for pid, name in players:
            card = {"n": name, "team": team, "basis": label}
            if pid and pid in tot.index:
                card["g"] = int(games.get(pid, 0))
                card["lines"] = _lines(tot.loc[pid], card["g"])
                last = last3.get(pid)
                card["recent"] = ([f"Wk {int(r.week)} vs {r.opponent_team}: {_game_line(r)}" for r in last.itertuples() if _game_line(r)]
                                  if last is not None else [])
            if snaps is not None and (team, name) in snaps.index:
                r = snaps.loc[(team, name)]
                parts = []
                if r.offn > 0 and round(r.off * 100) > 0:
                    parts.append(f"{round(r.off * 100)}% of offensive snaps")
                if r.den > 0 and round(r.de * 100) > 0:
                    parts.append(f"{round(r.de * 100)}% of defensive snaps")
                if r.st > 0.05:
                    parts.append(f"{round(r.st * 100)}% of special teams")
                card["snaps"] = f"Played in {int(r.g)} games · " + ", ".join(parts) if parts else f"Played in {int(r.g)} games"
            if len(card) > 3 and pid:
                out[pid] = card
    return out

# ---------------------------------------------------------------- line history
def update_lines(games, season):
    path = os.path.join(OUT, f"lines_{season}.json")
    try:
        hist = json.load(open(path))
    except Exception:
        hist = {}
    today = dt.date.today().isoformat()
    upcoming = games[(games.season == season) & games.result.isna()]
    for r in upcoming.itertuples():
        sl, tl = num(r.spread_line), num(r.total_line)
        if sl is None and tl is None:
            continue
        h = hist.setdefault(r.game_id, [])
        if not h or h[-1]["s"] != sl or h[-1]["o"] != tl:
            h.append({"d": today, "s": sl, "o": tl})
    json.dump(hist, open(path, "w"), separators=(",", ":"))
    return hist


# ---------------------------------------------------------------- main
def build_season(ctx, season, is_current):
    data, games, tg_all = ctx["data"], ctx["games"], ctx["tg_all"]
    names, colors, colors2, nicks = ctx["names"], ctx["colors"], ctx["colors2"], ctx["nicks"]
    wx_actual, wxt, qbt, pw = ctx["wx_actual"], ctx["wxt"], ctx["qbt"], ctx["pw"]
    forecasts = ctx["forecasts"] if is_current else {}
    lines = update_lines(games, season) if is_current else {}
    os.makedirs(os.path.join(OUT, str(season)), exist_ok=True)

    sg = games[games.season == season]
    weeks = sorted(int(w) for w in sg.week.unique())
    unplayed = sg[sg.result.isna()]
    current_week = int(unplayed.week.min()) if len(unplayed) else weeks[-1]
    index_weeks = []
    print(f"Building {season}: weeks {weeks[0]}–{weeks[-1]}" + (f", current week {current_week}" if is_current else ""))

    for wk in weeks:
        wg = sg[sg.week == wk].sort_values(["gameday", "gametime"])
        # Stats basis: this season before this week, or all of last season for week 1.
        cur_rows = tg_all[(tg_all.season == season) & (tg_all.week < wk)]
        basis_season, basis_week = (season, wk) if len(cur_rows) else (season - 1, 19)
        basis = (f"{season} season through {week_label(wk - 1)}" if basis_season == season
                 else f"Full {season - 1} season (no {season} games played yet)")
        lt = league_table(data, tg_all, basis_season, basis_week)
        cache = ctx.setdefault("lt_cache", {})

        def opp_rank(game_season, opp, lt=lt):
            # This season: ranks through last week. Earlier seasons: final regular-season ranks.
            t = lt if game_season == season else cache.setdefault(
                game_season, league_table(data, tg_all, game_season, 19))
            if t is None or opp not in t["t"].index:
                return "", ""
            d, o = t["r"].get("def.ppg"), t["r"].get("off.ppg")
            return (ordinal(d[opp]) if d is not None else "", ordinal(o[opp]) if o is not None else "")
        out_games = []
        for r in wg.itertuples(index=False):
            info = game_info(r, wx_actual, forecasts)
            sides = []
            for team, is_home in ((r.away_team, False), (r.home_team, True)):
                tg = tg_all[(tg_all.team == team) & (((tg_all.season == season) & (tg_all.week < wk))
                                                     | (tg_all.season < season))]
                tg_basis = tg[(tg.season == basis_season) & (tg.week < basis_week)]
                rec = records(tg_basis)
                sl = info["spreadLine"]
                fav = None if sl is None or sl == 0 else ((sl > 0) == is_home)
                sides.append({
                    "abbr": team, "name": names.get(team, team), "color": colors.get(team, "#444"),
                    "color2": colors2.get(team, "#999"), "nick": nicks.get(team, team),
                    "records": rec, "ranks": team_rankings(lt, team),
                    "players": player_block(pw, team, basis_season, basis_week, season) if not pw.empty else [],
                    "injuries": injury_block(data["inj"], team, season, wk),
                    "depth": depth_block(ctx["dc"], team, str(r.gameday), data["inj"], season, wk),
                    "recent": recent_games(tg[tg.season >= season - 1], season, opp_rank=opp_rank),
                    "all": recent_games(tg[tg.season == season], season, n=25, opp_rank=opp_rank),
                    "trends": trends(names.get(team, team).split()[-1], rec, fav, is_home, info["div"]),
                })
            info["teams"] = sides
            info["h2h"] = h2h(games, r.away_team, r.home_team, r.gameday)
            info["lines"] = lines.get(r.game_id, [])
            try:
                info["wxHistory"] = weather_history(wxt, qbt, info, season, names)
            except Exception as e:
                print(f"  weather history for {r.game_id} failed: {e}")
                info["wxHistory"] = None
            out_games.append(info)
        ids_by_team = {}
        for gi in out_games:
            for t in gi["teams"]:
                if t.get("depth"):
                    seen = ids_by_team.setdefault(t["abbr"], [])
                    for grp in t["depth"]["groups"]:
                        for row in grp["rows"]:
                            for pl in row["p"]:
                                if len(pl) > 2 and pl[2] and (pl[2], pl[0]) not in seen:
                                    seen.append((pl[2], pl[0]))
        with open(os.path.join(OUT, str(season), f"players-{wk}.json"), "w") as f:
            json.dump(player_cards(data, ids_by_team, basis_season, basis_week), f, separators=(",", ":"))
        doc = {"season": season, "week": wk, "label": week_label(wk), "basis": basis,
               "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "games": out_games}
        with open(os.path.join(OUT, str(season), f"week-{wk}.json"), "w") as f:
            json.dump(doc, f, separators=(",", ":"))
        index_weeks.append({"week": wk, "label": week_label(wk), "games": len(out_games),
                            "done": bool(wg.result.notna().all())})
    return index_weeks, current_week


def main():
    data = load()
    games, season = data["games"], data["season"]
    teams = data["teams"]
    conf = dict(zip(teams.team_abbr, teams.team_conf))
    ctx = {"data": data, "games": games,
           "names": dict(zip(teams.team_abbr, teams.team_name)),
           "colors": dict(zip(teams.team_abbr, teams.team_color)),
           "colors2": dict(zip(teams.team_abbr, teams.team_color2)),
           "nicks": dict(zip(teams.team_abbr, teams.team_nick)),
           "pw": data["player_week"], "wxt": None, "qbt": None, "dc": DepthCharts(data["depth"])}
    # Game-day weather text: cached past seasons plus the play-by-play files loaded this run.
    wx_actual = {}
    cache_wx = os.path.join(os.environ.get("CACHE_DIR", "cache"), "wx_games.csv")
    if os.path.exists(cache_wx):
        c = pd.read_csv(cache_wx)
        c = c[c["weather"].notna()]
        wx_actual.update({gid: short_weather(x) for gid, x in zip(c.game_id, c.weather)})
    pbp = data["pbp"]
    if not pbp.empty and "weather" in pbp:
        w = pbp[pbp["weather"].notna()].drop_duplicates("game_id")
        wx_actual.update({gid: short_weather(x) for gid, x in zip(w.game_id, w.weather)})
    ctx["wx_actual"] = wx_actual
    ctx["tg_all"] = team_games(games, conf, wx_actual)
    ctx["forecasts"] = fetch_forecasts(games, season)
    try:
        import weather_history as wh
        wh.ensure(season)
        ctx["wxt"] = wx_games_table(data, games, season)
        ctx["qbt"] = qb_games_table(data)
    except Exception as e:  # weather history is a bonus; never let it break the site
        print(f"  weather history skipped: {e}")

    idx_path = os.path.join(OUT, "index.json")
    try:
        idx = json.load(open(idx_path))
    except Exception:
        idx = {"seasons": {}}
    for past in data["past"]:
        idx["seasons"][str(past)], _ = build_season(ctx, past, False)
    idx["seasons"][str(season)], current_week = build_season(ctx, season, True)
    # List every season that has files, even if index.json was lost or damaged.
    for name in sorted(os.listdir(OUT)):
        if name.isdigit() and name not in idx["seasons"]:
            weeks = []
            for f in sorted(os.listdir(os.path.join(OUT, name)), key=lambda x: int(x[5:-5]) if x[5:-5].isdigit() else 0):
                if f.startswith("week-") and f.endswith(".json"):
                    d = json.load(open(os.path.join(OUT, name, f)))
                    weeks.append({"week": d["week"], "label": d["label"], "games": len(d["games"]),
                                  "done": all(g.get("final") for g in d["games"])})
            if weeks:
                idx["seasons"][name] = weeks
    idx["current"] = {"season": season, "week": current_week}
    idx["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    json.dump(idx, open(idx_path, "w"), indent=1)
    print("Done.")


if __name__ == "__main__":
    sys.exit(main())
