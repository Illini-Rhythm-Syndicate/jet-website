"""Discord authorization-code flow. Retain the user's identity, never the token."""

import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import requests
from flask import Blueprint, current_app, flash, redirect, request, session, url_for

auth = Blueprint("auth", __name__)
DISCORD_API = "https://discord.com/api/v10"


@auth.get("/auth/discord")
def login():
    config = current_app.config
    callback = urlsplit(config["DISCORD_REDIRECT_URI"])
    # Keep the state cookie on the registered host even if opened via 127.0.0.1.
    if request.host != callback.netloc:
        return redirect(f"{callback.scheme}://{callback.netloc}{url_for('auth.login')}")
    session["oauth_state"] = secrets.token_urlsafe(32)
    session["oauth_started"] = int(time.time())
    params = urlencode({
        "client_id": config["DISCORD_CLIENT_ID"], "redirect_uri": callback.geturl(),
        "scope": "identify", "response_type": "code", "state": session["oauth_state"],
    })
    return redirect("https://discord.com/oauth2/authorize?" + params)


def identity(code):
    config = current_app.config
    token = requests.post(
        f"{DISCORD_API}/oauth2/token",
        auth=(config["DISCORD_CLIENT_ID"], config["DISCORD_CLIENT_SECRET"]),
        data={"grant_type": "authorization_code", "code": code,
              "redirect_uri": config["DISCORD_REDIRECT_URI"]},
        timeout=(5, 10), allow_redirects=False,
    )
    token.raise_for_status()
    access_token = token.json()["access_token"]
    profile = requests.get(
        f"{DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {access_token}"},
        timeout=(5, 10), allow_redirects=False,
    )
    profile.raise_for_status()
    user = profile.json()
    if not re.fullmatch(r"[0-9]{1,20}", user["id"]) or not isinstance(user["username"], str):
        raise ValueError("Invalid Discord identity")
    return user["id"], user["username"]


@auth.get("/auth/discord/callback")
def callback():
    expected = session.pop("oauth_state", None)
    started = session.pop("oauth_started", 0)
    state = request.args.get("state", "")
    if (not expected or not state.isascii() or not secrets.compare_digest(expected, state)
            or time.time() - started > 600):
        flash("This sign-in link expired or was already used. Please sign in again.", "error")
    elif not request.args.get("code") or "error" in request.args:
        flash("Discord sign-in was canceled.", "error")
    else:
        try:
            user_id, username = identity(request.args["code"])
        except (requests.RequestException, ValueError, TypeError, KeyError):
            flash("Discord sign-in failed. Please try again.", "error")
        else:
            session.clear()
            session.permanent = True
            session.update(discord_id=user_id, username=username, csrf=secrets.token_urlsafe(32))
    return redirect(url_for("portal.submit"), code=303)


@auth.post("/auth/logout")
def logout():
    session.clear()
    return redirect(url_for("portal.submit"), code=303)
