import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from flask import Flask, Response, render_template

app = Flask(__name__)
DATA = Path(app.root_path) / "data"
app.config["STANDINGS_FILE"] = DATA / "standings.json"


def event_details():
    event = json.loads((DATA / "event.json").read_text(encoding="utf-8"))
    day = date.fromisoformat(event["date"])
    location = f"{event['venue']}, {event['street']}, {event['city']} {event['zip']}"
    event.update(
        day=day,
        location=location,
        map_url="https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": location}),
        calendar_title=f"J.E.T. — {event['name']} ({event['game']})",
        start=day.strftime("%Y%m%d"),
        end=(day + timedelta(days=1)).strftime("%Y%m%d"),
    )
    return event


def rank_players(players):
    """Rank by total achievement, then DX score. Exact ties share a rank."""
    rows = []
    for player in players:
        name = player["name"].strip()
        achievement = Decimal(str(player["achievement"]))
        dx_score = player["dx_score"]
        if not name or not achievement.is_finite() or achievement < 0:
            raise ValueError("Invalid player or achievement")
        if type(dx_score) is not int or dx_score < 0:
            raise ValueError("Invalid DX score")
        rows.append({"name": name, "achievement": achievement, "dx_score": dx_score})

    def score(row):
        return row["achievement"], row["dx_score"]

    rows.sort(key=score, reverse=True)
    for i, row in enumerate(rows):
        if i and score(row) == score(rows[i - 1]):
            row["rank"] = rows[i - 1]["rank"]
        else:
            row["rank"] = i + 1
    return rows


def load_standings():
    # One published snapshot for all Gunicorn workers. A future importer can
    # atomically replace this file without restarting the site.
    snapshot = json.loads(Path(app.config["STANDINGS_FILE"]).read_text(encoding="utf-8"))
    rows = rank_players(snapshot["players"])
    spots = snapshot.get("qualifying_spots")
    if spots is not None and (type(spots) is not int or spots <= 0):
        raise ValueError("Invalid qualifying spots")
    updated = snapshot.get("updated_at")
    if updated:
        updated = datetime.fromisoformat(updated)
        if updated.tzinfo is None:
            raise ValueError("Include a time zone with the update time")
        updated = updated.astimezone(ZoneInfo("America/Chicago"))
    return {
        "rows": rows,
        "preview": snapshot.get("preview") is not False,
        "updated": updated,
        "cutoff": sum(row["rank"] <= spots for row in rows) if spots else None,
    }


@app.get("/")
def home():
    return render_template("home.html", event=event_details())


@app.get("/leaderboard/", strict_slashes=False)
def leaderboard():
    try:
        board = load_standings()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        app.logger.exception("Could not load qualifier standings")
        board = {"unavailable": True}
    return render_template("leaderboard.html", event=event_details(), board=board), (
        503 if board.get("unavailable") else 200
    )


@app.get("/jet.ics")
def calendar_file():
    event = event_details()

    def escape(text):
        return (text.replace("\\", "\\\\").replace(",", "\\,")
                .replace(";", "\\;").replace("\n", "\\n"))

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JET//Tournament//EN",
        "BEGIN:VEVENT", f"UID:jet-{event['start']}@enterrium-tournament",
        f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTSTART;VALUE=DATE:{event['start']}", f"DTEND;VALUE=DATE:{event['end']}",
        f"SUMMARY:{escape(event['calendar_title'])}",
        f"LOCATION:{escape(event['location'])}",
        "END:VEVENT", "END:VCALENDAR", "",
    ]
    return Response("\r\n".join(lines), mimetype="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="jet.ics"'})
