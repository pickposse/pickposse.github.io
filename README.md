# NFL picks preview

Weekly NFL matchup previews for making picks against the spread.

- **Site:** served by GitHub Pages from the `docs/` folder.
- **Data:** [nflverse](https://github.com/nflverse) (scores, closing lines, team and player stats, injuries, play-by-play).
- **Updates:** `.github/workflows/update.yml` runs `build.py` twice a day and commits fresh files to `docs/data/`. Run it any time from the **Actions** tab → **Update NFL data** → **Run workflow**.

Each week's preview only uses games played before that week, so past weeks show what you would have seen going in. Week 1 uses the full previous regular season. `docs/data/lines_<season>.json` keeps a history of line changes for upcoming games from the day the site started.
