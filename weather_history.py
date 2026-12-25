#!/usr/bin/env python3
"""
Builds the weather-history cache used by build.py:

  cache/wx_games.csv  one row per game since 2010: game-day weather text, temp, wind
  cache/qb_games.csv  one row per QB per game for recent seasons: passing line

Only past seasons (through two seasons ago) go in the cache; build.py adds last
season and this season itself from the files it already downloads. build.py runs
this automatically when the cache is missing or a new season needs adding, so it
normally runs about once a year.
"""
import os
import sys

import pandas as pd

import build

FIRST_SEASON = 2010
QB_SEASONS = 6
CACHE = os.environ.get("CACHE_DIR", "cache")


def make(current_season):
    os.makedirs(CACHE, exist_ok=True)
    last = current_season - 2
    wx_rows = []
    for s in range(FIRST_SEASON, last + 1):
        p = build.fetch("pbp", f"play_by_play_{s}.csv.gz", required=False)
        if not p:
            continue
        d = pd.read_csv(p, usecols=lambda c: c in ("game_id", "weather", "temp", "wind"), low_memory=False)
        d = d.drop_duplicates("game_id")
        wx_rows.append(d)
        print(f"  weather {s}: {len(d)} games")
        os.remove(p)  # keep the runner's disk small
    wx = pd.concat(wx_rows, ignore_index=True)
    wx.to_csv(os.path.join(CACHE, "wx_games.csv"), index=False)

    qb_rows = []
    for s in range(current_season - QB_SEASONS, last + 1):
        p = build.fetch("stats_player", f"stats_player_week_{s}.csv", required=False)
        if not p:
            continue
        q = pd.read_csv(p, low_memory=False)
        q = q[(q["position"] == "QB") & (q["attempts"].fillna(0) > 0)]
        qb_rows.append(q[["player_id", "player_display_name", "game_id", "season", "completions", "attempts",
                          "passing_yards", "passing_tds", "passing_interceptions"]])
        print(f"  QB games {s}: {len(q)}")
    pd.concat(qb_rows, ignore_index=True).to_csv(os.path.join(CACHE, "qb_games.csv"), index=False)
    with open(os.path.join(CACHE, "through_season.txt"), "w") as f:
        f.write(str(last))


def ensure(current_season):
    """Build the cache if it's missing or doesn't reach two seasons ago."""
    try:
        have = int(open(os.path.join(CACHE, "through_season.txt")).read().strip())
    except Exception:
        have = 0
    if have < current_season - 2:
        print("Building weather-history cache…")
        make(current_season)


if __name__ == "__main__":
    games = pd.read_csv(build.fetch("schedules", "games.csv"), low_memory=False)
    make(int(games["season"].max()))
    sys.exit(0)
