# J.E.T. 2027

Flask site for the January Enterrium Tournament at Enterrium on January 30, 2027.

[Event information](https://illini-rhythm-syndicate.github.io/jet-website/) · [Qualifier leaderboard](https://illini-rhythm-syndicate.github.io/jet-website/leaderboard/)

## Publish on GitHub Pages

1. In [Settings → Pages](https://github.com/Illini-Rhythm-Syndicate/jet-website/settings/pages), set **Build and deployment → Source** to **GitHub Actions**. The workflow is already included.
2. Open [Actions → Deploy J.E.T. to GitHub Pages](https://github.com/Illini-Rhythm-Syndicate/jet-website/actions/workflows/pages.yml), select **Run workflow**, choose `main`, and click **Run workflow**.
3. Once the `deploy` job succeeds, open the event link above. Future pushes to `main` test, build, and publish automatically.

The [workflow](.github/workflows/pages.yml) uses the repository's built-in token. It builds the site and skips deployment while Pages is disabled. [The exporter](build_pages.py) renders both pages and `jet.ics` with the `/jet-website/` URL prefix, then copies the runtime assets from `static/`. A failed test or a broken standings file stops the update.

## Run locally with Gunicorn

From this directory on Linux or macOS, with Python 3.11+:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Run the offline tests with `.venv/bin/python -m unittest discover -s tests -v`. They use temporary databases and simulated service responses.

### Discord qualifier portal (local prototype)

Register `http://localhost:8000/auth/discord/callback` in the Discord application's OAuth2 settings. In the project root, put the Lumen API key alone in `lumen.key` and create `discord_oauth.txt` with these lines:

```text
client id: YOUR_CLIENT_ID
client secret: YOUR_CLIENT_SECRET
existing redirect: http://localhost:8000/auth/discord/callback
```

```sh
chmod 600 discord_oauth.txt lumen.key
.venv/bin/gunicorn --bind 127.0.0.1:8000 --threads 4 --timeout 90 --umask 0077 'app:create_app(portal=True)'
```

Open <http://localhost:8000/submit/>. Sign in with Discord, choose a public name, and add a result photo for each [qualifier chart](portal/charts.py). The portal sends a resized JPEG with camera metadata removed to [UIUC Lumen](https://lumen.computes.illinois.edu/help/api) using `qwen4-35b-a3b`. Anything visible in the photo goes to Lumen. If the key is missing or a reading fails, enter the numbers manually. Review each value and confirm to publish. Only the public name, rank and totals appear on the [local leaderboard](http://localhost:8000/leaderboard/); open tabs refresh every 30 seconds.

- The portal accepts JPEG, PNG, WebP and HEIC images up to 12 MiB and 50 megapixels, with 15 upload attempts per Discord account per 10 minutes. Photos are visible through the portal only to the account that uploaded them.
- The local SQLite file `instance/qualifiers.sqlite3` holds the session signing key, Discord IDs, player names, scores and normalized photos. Drafts expire after 24 hours and are cleared on the next signed-in visit to the form or confirmation. Corrections are saved on confirmation. Each chart keeps the highest confirmed achievement and its photo, using higher DX to choose between equal achievements.
- Standings use the sum of the three achievements, then Q2 achievement, then Q1, following the draft rulebook. Exact ties share a rank. The cutoff uses `player_cap`. Dates are still provisional, so the prototype accepts submissions at any time.
- The server requests Discord's `identify` scope and discards the OAuth token after fetching the profile. `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI` and `LUMEN_API_KEY` override local files. Set `JET_SECRET_KEY` to supply a shared session key explicitly.

Keep the credential files and `instance/` private. These paths are ignored by Git and excluded from the Pages build. This prototype trusts player corrections and has no staff review queue. Public launch requires a backend with HTTPS, a production callback, new credentials, and a decision on score verification and photo retention.

### Public snapshot

Use `.venv/bin/gunicorn app:app` to serve the event site with the external qualifier form and JSON standings at <http://localhost:8000>. `gunicorn.conf.py` reads `PORT` (default `8000`) and `WEB_CONCURRENCY` (default `2`). This mode and the Pages exporter run without credentials or a database.

To preview the static site exactly as it will be served, run:

```sh
.venv/bin/python build_pages.py
.venv/bin/python -m http.server 8080 --bind 127.0.0.1 --directory _site
```

Open <http://127.0.0.1:8080/jet-website/>. Rebuild after editing the source files. `_site/jet-website/` is replaced on each build.

## Update event information

Edit [`data/event.json`](data/event.json). Gunicorn reads both data files on each request. GitHub Pages serves a static copy, so commit changes to `main` to publish them.

- Set the event fee and spectator entry as display text, for example `"$10"` or `"Free"`. The player cap can be an integer. Use `null` for unannounced details.
- Use full `https://` URLs for registration, rules, submissions, the schedule, Discord, and applications. `contact` also accepts `mailto:`. Pending links stay inactive.
- Add staff as `{"name": "Player name", "role": "Organizing Staff", "avatar": "Player name.webp"}`. Roles and members appear in their listed order. List the `"Tournament Director"` first. The optional `avatar` field refers to a square image in `static/images/staff/`.
- List hosts in display order under `hosts`, with a `name`, `url`, and `logo` filename from `static/images/affiliates/`. Set `"wordmark": true` for a wide logo on a navy background.
- Write deadlines as display text including the time zone. The calendar and map use the date and address from the event file.

## Publish qualifier results on the static site

[`data/standings.json`](data/standings.json) contains **fictional preview scores** with the qualifying line set at 16. To start with an empty board, replace it with:

```json
{
  "preview": false,
  "updated_at": null,
  "qualifying_spots": 16,
  "players": []
}
```

Add one entry per player, for example:

```json
{"name": "Example", "achievement": "302.1234", "dx_score": 9100}
```

`achievement` is the total percentage across the qualifier songs, without `%`. `dx_score` is the total DX score as an integer. The current ranking rule is highest achievement first, then highest DX score. Exact ties share a rank and stay together at the qualifying line. Confirm the tiebreak before publishing official results.

Set `qualifying_spots` to an integer to draw a line below the last qualifying rank. Use a timestamp with an offset for `updated_at`, such as `2027-01-15T18:00:00-06:00`. The page displays Central time.

Google Drive sync is a future step. For Gunicorn, an importer can write the complete JSON to a temporary file in `data/`, then use `os.replace` to publish it as `standings.json`. For GitHub Pages, each update needs a new build. Keep credentials and raw submissions out of this public repository.

## Artwork

The logo and wordmark in `static/images/` are from [`JET/Transparent/`](JET/Transparent/). The event heading uses the original lettering from the [vector banner](JET/Vector/JET-banner-vector.svg), split into `title-event.svg` and `title-tournament.svg` so it can wrap on phones. The link preview uses a crop of the same banner. The aircraft is based on [ANA 777-300 (JA757A)](https://commons.wikimedia.org/wiki/File:ANA_777-300_(JA757A).jpg) by [muroi8210](https://www.flickr.com/photos/143081994@N02/32988061200/), redrawn with J.E.T. lettering, [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/). See [the logo notes](JET/README.md) for licensing.

The favicon adapts the complete J.E.T. logo for small screens. The game icon is redrawn from `derakkuma.webp`, and staff portraits are 192px WebP copies of the supplied PNGs in `staff/`.

[`JET-oldassets/`](JET-oldassets/) contains the original aircraft photograph and early design references. The HVD Comic Serif Pro license prohibits redistributing the font, so the font archive stays local.

The sky combines [Pixabay on Pexels](https://www.pexels.com/photo/white-clouds-531767/) and [Unsplash](https://images.unsplash.com/photo-1517758478390-c89333af4642). Figtree uses the SIL Open Font License, included in `static/fonts/figtree.txt`.
