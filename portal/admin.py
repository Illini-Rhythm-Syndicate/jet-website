"""Private staff review tools, authorized by Discord user ID."""
import re
import time
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, redirect, render_template, request, session, url_for

from . import storage
from .charts import CHARTS

admin = Blueprint("admin", __name__, url_prefix="/staff-review")
ALLOWLIST = Path("/home/lutet/.config/opencode/services/jet-admin-ids")


def allowed_ids():
    configured = current_app.config.get("ADMIN_IDS")
    if configured is not None:
        return set(configured)
    try:
        return set(ALLOWLIST.read_text(encoding="utf-8").split())
    except OSError:
        return set()


@admin.before_request
def require_staff():
    if session.get("discord_id") not in allowed_ids():
        abort(403)


@admin.get("/")
def index():
    from app import event_details
    conn = storage.db()
    players = conn.execute(
        """SELECT p.name, p.discord_id, r.slot, r.photo_id, r.achievement, r.dx_score
           FROM players p JOIN results r USING(discord_id)
           WHERE r.draft=0 ORDER BY p.name COLLATE NOCASE, r.slot"""
    ).fetchall()
    bans = conn.execute("SELECT discord_id FROM bans ORDER BY created DESC").fetchall()
    return render_template("admin.html", players=players, bans=bans, charts=CHARTS, event=event_details())


@admin.get("/photo/<photo_id>")
def photo(photo_id):
    row = storage.db().execute(
        "SELECT photo FROM results WHERE photo_id=? AND draft=0", (photo_id,)
    ).fetchone()
    if row is None:
        abort(404)
    return Response(row["photo"], mimetype="image/jpeg")


@admin.route("/remove/<photo_id>", methods=["GET", "POST"])
def remove(photo_id):
    from app import event_details
    conn = storage.db()
    if request.method == "POST":
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT discord_id, slot FROM results WHERE photo_id=? AND draft=0", (photo_id,)
            ).fetchone()
            if row is None:
                abort(404)
            conn.execute("DELETE FROM results WHERE photo_id=? AND draft=0", (photo_id,))
            conn.execute("INSERT INTO admin_audit(actor, action, subject, detail, created) VALUES(?,?,?,?,?)",
                         (session["discord_id"], "remove_result", row["discord_id"], row["slot"], int(time.time())))
        return redirect(url_for("admin.index"), code=303)
    row = conn.execute(
        """SELECT p.name, r.slot FROM results r JOIN players p USING(discord_id)
           WHERE r.photo_id=? AND r.draft=0""", (photo_id,)
    ).fetchone()
    if row is None:
        abort(404)
    return render_template("admin_remove.html", result=row, photo_id=photo_id, charts=CHARTS, event=event_details())


@admin.post("/ban")
def ban():
    user = request.form.get("discord_id", "").strip()
    action = request.form.get("action")
    if not re.fullmatch(r"[0-9]{1,20}", user) or action not in ("ban", "unban"):
        abort(400)
    conn = storage.db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if action == "ban":
            changed = conn.execute("INSERT OR IGNORE INTO bans VALUES (?,?)", (user, int(time.time()))).rowcount
        else:
            changed = conn.execute("DELETE FROM bans WHERE discord_id=?", (user,)).rowcount
        if changed:
            conn.execute("INSERT INTO admin_audit(actor, action, subject, detail, created) VALUES(?,?,?,?,?)",
                         (session["discord_id"], action, user, "", int(time.time())))
    return redirect(url_for("admin.index"), code=303)
