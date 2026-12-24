"""Private qualifier records shared by all local Gunicorn workers."""

import secrets
import sqlite3
import time
import unicodedata
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from flask import current_app, g

from .charts import CHARTS, achievement_units, dx_points

DRAFT_LIFETIME = 24 * 60 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS players (
    discord_id TEXT PRIMARY KEY, name TEXT NOT NULL, updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    discord_id TEXT NOT NULL, slot TEXT NOT NULL, draft INTEGER NOT NULL,
    photo_id TEXT NOT NULL UNIQUE, photo BLOB NOT NULL, created INTEGER NOT NULL,
    achievement INTEGER, dx_score INTEGER, warning TEXT NOT NULL,
    PRIMARY KEY (discord_id, slot, draft),
    CHECK (draft = 1 OR (achievement IS NOT NULL AND dx_score IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS uploads (discord_id TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bans (discord_id TEXT PRIMARY KEY, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS admin_audit (
    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    subject TEXT NOT NULL, detail TEXT NOT NULL, created INTEGER NOT NULL
);
"""


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db(site):
    site.teardown_appcontext(close_db)
    with site.app_context(), db() as conn:
        conn.executescript(SCHEMA)
        if not site.secret_key:
            conn.execute("INSERT OR IGNORE INTO settings VALUES ('session_key', ?)",
                         (secrets.token_hex(32),))
            site.secret_key = conn.execute(
                "SELECT value FROM settings WHERE name='session_key'"
            ).fetchone()[0]


def reserve_upload(user):
    """Limit access to the shared Lumen allowance, including across workers."""
    now = int(time.time())
    with db() as conn:
        conn.execute("DELETE FROM uploads WHERE created <= ?", (now - 600,))
        count = conn.execute("SELECT count(*) FROM uploads WHERE discord_id=?", (user,)).fetchone()[0]
        if count >= 15:
            return False
        conn.execute("INSERT INTO uploads VALUES (?, ?)", (user, now))
    return True


def expire_drafts():
    with db() as conn:
        conn.execute("DELETE FROM results WHERE draft=1 AND created <= ?",
                     (int(time.time()) - DRAFT_LIFETIME,))


def save_draft(user, slot, photo, reading):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if is_banned(user):
            raise PermissionError("This account cannot submit qualifier results.")
        conn.execute(
            """INSERT OR REPLACE INTO results
               (discord_id, slot, draft, photo_id, photo, created, achievement, dx_score, warning)
               VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)""",
            (user, slot, secrets.token_urlsafe(20), photo, int(time.time()), *reading),
        )


def discard_draft(user, slot, photo_id):
    with db() as conn:
        conn.execute("DELETE FROM results WHERE discord_id=? AND slot=? AND draft=1 AND photo_id=?",
                     (user, slot, photo_id))


def get_photo(user, photo_id):
    return db().execute(
        """SELECT photo FROM results WHERE discord_id=? AND photo_id=?
           AND (draft=0 OR created > ?)""",
        (user, photo_id, int(time.time()) - DRAFT_LIFETIME),
    ).fetchone()


def player_name(user):
    row = db().execute("SELECT name FROM players WHERE discord_id=?", (user,)).fetchone()
    return row["name"] if row else None


def entries(user):
    """Read just the metadata, not the multi-megabyte photo blobs."""
    rows = db().execute(
        """SELECT slot, draft, photo_id, achievement, dx_score, warning
           FROM results WHERE discord_id=?""", (user,)
    )
    return {(row["slot"], row["draft"]): row for row in rows}


def confirm(user, form):
    name = form.get("name", "").strip()
    if not 1 <= len(name) <= 32 or any(unicodedata.category(c) in ("Cc", "Cf") for c in name):
        raise ValueError("Enter a player name between 1 and 32 characters.")

    # Match each displayed photo under the same write lock as the score changes.
    # A stale tab must never publish numbers against a newly uploaded screenshot.
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        from . import submissions_closed
        if submissions_closed():
            raise ValueError("Qualifier submissions closed on January 17 at 2:00 a.m. CST.")
        if is_banned(user):
            raise ValueError("This account cannot submit qualifier results.")
        records = entries(user)
        changed = 0
        for slot, chart in CHARTS.items():
            best = records.get((slot, 0))
            draft = records.get((slot, 1))
            current = draft or best
            if not current:
                raise ValueError(f"Upload a result for {chart.title}.")
            if form.get(f"{slot}_photo") != current["photo_id"]:
                raise ValueError("Your photos changed. Reload this page and review the latest results.")
            if not draft:
                if f"{slot}_achievement" in form or f"{slot}_dx" in form:
                    raise ValueError("These results were already confirmed. Reload to see your scores.")
                continue
            try:
                value = achievement_units(form.get(f"{slot}_achievement"))
                dx = dx_points(form.get(f"{slot}_dx"), chart)
            except ValueError as exc:
                raise ValueError(f"{chart.title}: {exc}") from exc

            if best and (value, dx) <= (best["achievement"], best["dx_score"]):
                conn.execute("DELETE FROM results WHERE photo_id=?", (draft["photo_id"],))
                continue
            conn.execute("DELETE FROM results WHERE discord_id=? AND slot=? AND draft=0", (user, slot))
            conn.execute(
                """UPDATE results SET draft=0, achievement=?, dx_score=?, warning=''
                   WHERE photo_id=?""", (value, dx, draft["photo_id"])
            )
            changed += 1
        if changed or name != player_name(user):
            conn.execute(
                """INSERT INTO players VALUES (?, ?, ?) ON CONFLICT(discord_id) DO UPDATE
                   SET name=excluded.name, updated=excluded.updated""", (user, name, int(time.time()))
            )
    return changed


def is_banned(user):
    return db().execute("SELECT 1 FROM bans WHERE discord_id=?", (user,)).fetchone() is not None


def standings(viewer):
    rows = []
    updated = None
    for row in db().execute("""
        SELECT p.name, p.discord_id, p.updated, SUM(r.achievement) AS total,
               SUM(r.dx_score) AS dx_score,
               MAX(CASE WHEN r.slot='q1' THEN r.achievement END) AS q1,
               MAX(CASE WHEN r.slot='q2' THEN r.achievement END) AS q2
        FROM players p JOIN results r USING(discord_id)
        WHERE r.draft=0 GROUP BY p.discord_id HAVING COUNT(*)=?
        ORDER BY p.name COLLATE NOCASE
    """, (len(CHARTS),)):
        rows.append({
            "name": row["name"], "mine": row["discord_id"] == viewer,
            "achievement": Decimal(row["total"]) / 10000, "dx_score": row["dx_score"],
            "q2": row["q2"], "q1": row["q1"],
        })
        updated = max(updated or 0, row["updated"])
    if updated:
        updated = datetime.fromtimestamp(updated, ZoneInfo("America/Chicago"))
    return {"rows": rows, "updated": updated, "preview": False}
