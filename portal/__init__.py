"""Opt-in local submission portal. The static Pages exporter never initializes it."""

import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Blueprint, Response, abort, current_app, flash, jsonify, render_template,
    request, session, url_for,
)

from . import storage
from .charts import CHARTS
from .discord import auth
from .vision import normalize_photo, read_score

portal = Blueprint("portal", __name__, url_prefix="/submit", static_folder="static")
PHOTO_LIMIT = 12 * 1024 * 1024
SUBMISSION_DEADLINE = datetime(2027, 1, 17, 8, 0, tzinfo=timezone.utc)


def submissions_closed():
    return datetime.now(timezone.utc) >= SUBMISSION_DEADLINE


def settings(root):
    def text(filename):
        path = root / filename
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""

    discord = text("discord_oauth.txt")

    def field(label):
        match = re.search(rf"(?im)^{label}\s*[:=]\s*(\S+)", discord)
        return match[1] if match else ""

    return {
        "DISCORD_CLIENT_ID": os.getenv("DISCORD_CLIENT_ID") or field("client id"),
        "DISCORD_CLIENT_SECRET": os.getenv("DISCORD_CLIENT_SECRET") or field("client secret"),
        "DISCORD_REDIRECT_URI": os.getenv("DISCORD_REDIRECT_URI") or field("existing redirect"),
        "LUMEN_API_KEY": os.getenv("LUMEN_API_KEY") or text("lumen.key"),
        "SECRET_KEY": os.getenv("JET_SECRET_KEY"),
    }


def init_portal(site, config):
    site.config.update(
        DATABASE=Path(site.instance_path) / "qualifiers.sqlite3",
        TEMPLATES_AUTO_RELOAD=True,
        MAX_CONTENT_LENGTH=PHOTO_LIMIT + 65536,
        MAX_FORM_PARTS=20, MAX_FORM_MEMORY_SIZE=128 * 1024,
        SESSION_COOKIE_NAME="jet_portal", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        SESSION_REFRESH_EACH_REQUEST=False,
    )
    if not config.get("TESTING"):
        site.config.update(settings(Path(site.root_path)))
    site.config.update(config)
    if not all(site.config.get(key) for key in
               ("DISCORD_CLIENT_ID", "DISCORD_CLIENT_SECRET", "DISCORD_REDIRECT_URI")):
        raise RuntimeError("Configure Discord in discord_oauth.txt or the environment.")
    callback = urlsplit(site.config["DISCORD_REDIRECT_URI"])
    local = (callback.hostname in ("localhost", "127.0.0.1")
             and callback.scheme in ("http", "https"))
    production = (callback.netloc == "jet.uiucirs.com" and callback.scheme == "https")
    if (callback.path != "/auth/discord/callback" or callback.query or callback.fragment
            or not (local or production) or callback.username or callback.password):
        raise RuntimeError("Use a local callback or the HTTPS jet.uiucirs.com callback.")
    site.config.update(TRUSTED_HOSTS=["jet.uiucirs.com"] if production else ["localhost", "127.0.0.1"],
                       SESSION_COOKIE_SECURE=callback.scheme == "https")
    database = Path(site.config["DATABASE"])
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not database.exists():
        database.touch(mode=0o600, exist_ok=True)
    storage.init_db(site)
    site.register_blueprint(auth)
    site.register_blueprint(portal)
    from .admin import admin
    site.register_blueprint(admin)

    @site.before_request
    def protect_writes():
        if request.method == "POST":
            if not session.get("discord_id"):
                return jsonify(error="Your session expired. Sign in again to continue."), 401
            token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
            if not token or not token.isascii() or not secrets.compare_digest(token, session.get("csrf", "")):
                return jsonify(error="Reload the page and try again."), 403
            if request.endpoint in ("portal.upload", "portal.confirm") and submissions_closed():
                return jsonify(error="Qualifier submissions closed on January 17 at 2:00 a.m. CST."), 403
            if request.endpoint in ("portal.upload", "portal.confirm") and storage.is_banned(session["discord_id"]):
                return jsonify(error="This account cannot submit qualifier results."), 403

    @site.after_request
    def protect_responses(response):
        if request.endpoint not in ("static", "portal.static"):
            response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
            "form-action 'self'; img-src 'self' blob:"
        )
        return response

    @site.errorhandler(413)
    def too_large(error):
        return jsonify(error="Choose a photo smaller than 12 MB."), 413


def standings():
    return storage.standings(session.get("discord_id"))


def card(slot, records):
    best = records.get((slot, 0))
    current = records.get((slot, 1)) or best
    if not current:
        return {}
    units = current["achievement"]
    return {
        "photo": current["photo_id"], "draft": bool(current["draft"]),
        "url": url_for("portal.photo", photo_id=current["photo_id"]),
        "achievement": f"{Decimal(units) / 10000:.4f}" if units is not None else "",
        "dx": current["dx_score"] if current["dx_score"] is not None else "",
        "warning": current["warning"],
        "best": best["achievement"] if best else None, "best_dx": best["dx_score"] if best else None,
    }


@portal.get("/", strict_slashes=False)
def submit():
    from app import event_details

    user = session.get("discord_id")
    name, cards = None, {}
    if user:
        storage.expire_drafts()
        records = storage.entries(user)
        cards = {slot: card(slot, records) for slot in CHARTS}
        name = storage.player_name(user)
    return render_template("submit.html", event=event_details(), charts=CHARTS.values(),
                           name=name, cards=cards, closed=submissions_closed())


@portal.post("/<slot>/photo")
def upload(slot):
    if slot not in CHARTS:
        abort(404)
    user = session["discord_id"]
    file = request.files.get("image")
    if not file:
        return jsonify(error="Choose a result photo."), 400
    if file.stream.seek(0, 2) > PHOTO_LIMIT:
        abort(413)
    file.stream.seek(0)
    if not storage.reserve_upload(user):
        return jsonify(error="Upload limit reached. Try again in 10 minutes."), 429
    try:
        photo = normalize_photo(file.stream)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    reading = read_score(photo, CHARTS[slot], current_app.config.get("LUMEN_API_KEY"))
    if submissions_closed():
        return jsonify(error="Qualifier submissions closed on January 17 at 2:00 a.m. CST."), 403
    try:
        storage.save_draft(user, slot, photo, reading)
    except PermissionError as exc:
        return jsonify(error=str(exc)), 403
    return jsonify(card(slot, storage.entries(user)))


@portal.get("/photo/<photo_id>")
def photo(photo_id):
    result = storage.get_photo(session.get("discord_id"), photo_id)
    if result is None:
        abort(404)
    return Response(result["photo"], mimetype="image/jpeg")


@portal.post("/<slot>/discard")
def discard(slot):
    if slot not in CHARTS:
        abort(404)
    user = session["discord_id"]
    storage.discard_draft(user, slot, request.form.get("photo"))
    return jsonify(card(slot, storage.entries(user)))


@portal.post("/confirm")
def confirm():
    storage.expire_drafts()
    try:
        changed = storage.confirm(session["discord_id"], request.form)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if changed:
        flash("Scores confirmed. Your best results are on the leaderboard.", "success")
    else:
        flash("Submission confirmed. Your previous best scores were kept.", "success")
    return jsonify(url=url_for("leaderboard"))
