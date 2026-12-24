import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from PIL import Image

from app import app, create_app, event_details
from build_pages import build_pages
from portal import storage
from portal.charts import CHARTS, achievement_units, dx_points
from portal.vision import normalize_photo, read_score


def screenshot(fmt="PNG"):
    image = Image.new("RGB", (120, 80), "white")
    exif = image.getexif()
    exif[270] = "Private camera metadata"
    exif[274] = 6  # Portrait photo
    buf = BytesIO()
    image.save(buf, fmt, exif=exif)
    buf.seek(0)
    return buf


class PortalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = dict(
            TESTING=True,
            DATABASE=self.root / "instance" / "scores.sqlite3",
            DISCORD_CLIENT_ID="1234",
            DISCORD_CLIENT_SECRET="test-secret",
            DISCORD_REDIRECT_URI="http://localhost/auth/discord/callback",
            LUMEN_API_KEY=None,
        )
        self.site = create_app(portal=True, config=self.config)
        self.client = self.site.test_client()
        self.visitor = self.site.test_client()

    def sign_in(self, user="9876543211234567"):
        with self.client.session_transaction() as session:
            session.update(discord_id=user, username="private_account", csrf="test-csrf")

    def post(self, url, **data):
        return self.client.post(url, data=data, headers={"X-CSRF-Token": "test-csrf"})

    def upload(self, slot):
        response = self.post(f"/submit/{slot}/photo", image=(screenshot(), "result.png"))
        self.assertEqual(response.status_code, 200)
        return response.json

    def submission(self, name="Test pilot", scores=("100.1111", "100.2222", "100.3333"), dx=2000):
        data = {"name": name}
        for slot, score in zip(CHARTS, scores, strict=True):
            data[f"{slot}_photo"] = self.upload(slot)["photo"]
            data[f"{slot}_achievement"] = score
            data[f"{slot}_dx"] = str(dx)
        return data

    def login_state(self):
        response = self.client.get("/auth/discord")
        redirect = urlsplit(response.location)
        self.assertEqual((redirect.scheme, redirect.netloc), ("https", "discord.com"))
        params = parse_qs(redirect.query)
        self.assertEqual(params["scope"], ["identify"])
        self.assertEqual(params["redirect_uri"], [self.config["DISCORD_REDIRECT_URI"]])
        self.assertNotIn("test-secret", response.location)
        return params["state"][0]

    def test_oauth_state_provider_and_logout(self):
        redirect = self.client.get("/auth/discord", base_url="http://127.0.0.1")
        self.assertEqual(redirect.location, "http://localhost/auth/discord")
        state = self.login_state()
        with patch("portal.discord.requests.post") as token, patch("portal.discord.requests.get") as profile:
            token.return_value.json.return_value = {"access_token": "short-lived-token"}
            profile.return_value.json.return_value = {"id": "98765", "username": "pilot"}
            result = self.client.get("/auth/discord/callback", query_string={"code": "one", "state": state})
            self.assertEqual(result.location, "/submit/")
            self.assertEqual(token.call_args.kwargs["data"]["code"], "one")
            self.assertEqual(token.call_args.kwargs["auth"], ("1234", "test-secret"))
            self.assertEqual(profile.call_args.kwargs["headers"]["Authorization"], "Bearer short-lived-token")
        with self.client.session_transaction() as session:
            self.assertEqual(session["discord_id"], "98765")
            self.assertNotIn("short-lived-token", str(session))
            self.assertNotIn("oauth_state", session)
            csrf = session["csrf"]
        self.assertIn("@pilot", self.client.get("/submit/").text)
        self.assertEqual(self.client.post("/auth/logout").status_code, 403)
        self.assertEqual(self.client.post("/auth/logout", data={"csrf": csrf}).status_code, 303)
        self.assertIn("Sign in with Discord", self.client.get("/submit/").text)

    def test_oauth_rejects_wrong_expired_or_reused_state_and_handles_provider_errors(self):
        def callback(state, **params):
            return self.client.get("/auth/discord/callback", query_string={"state": state, **params},
                                   follow_redirects=True).text

        with patch("portal.discord.identity", side_effect=requests.Timeout) as exchange:
            state = self.login_state()
            self.assertIn("expired", callback("different", code="bad"))
            self.assertIn("expired", callback(state, code="reused"))
            state = self.login_state()
            with self.client.session_transaction() as session:
                session["oauth_started"] -= 601
            self.assertIn("expired", callback(state, code="too-late"))
            self.assertIn("canceled", callback(self.login_state(), error="access_denied"))
            exchange.assert_not_called()
            self.assertIn("sign-in failed", callback(self.login_state(), code="unavailable"))
            exchange.assert_called_once_with("unavailable")
        self.assertEqual(self.post("/submit/confirm").status_code, 401)

    def test_writes_require_sign_in_and_csrf(self):
        for route in ("/submit/q1/photo", "/submit/q1/discard", "/submit/confirm", "/auth/logout"):
            self.assertEqual(self.post(route).status_code, 401)
        self.sign_in()
        for route in ("/submit/q1/photo", "/submit/q1/discard", "/submit/confirm", "/auth/logout"):
            self.assertEqual(self.client.post(route, data={"csrf": "wrong"}).status_code, 403)
        self.assertEqual(self.post("/submit/q4/photo").status_code, 404)
        self.assertEqual(self.client.get("/", base_url="http://untrusted.example").status_code, 400)

    def test_production_callback_and_host(self):
        config = dict(self.config, DISCORD_REDIRECT_URI="https://jet.uiucirs.com/auth/discord/callback")
        site = create_app(portal=True, config=config)
        client = site.test_client()
        self.assertTrue(site.config["SESSION_COOKIE_SECURE"])
        self.assertEqual(client.get("/", base_url="https://jet.uiucirs.com").status_code, 200)
        self.assertEqual(client.get("/", base_url="https://evil.example").status_code, 400)
        self.assertEqual(client.get("/auth/discord", base_url="https://jet.uiucirs.com").status_code, 302)
        self.assertIn('<link rel="canonical" href="https://jet.uiucirs.com/submit/">',
                      client.get("/submit/", base_url="https://jet.uiucirs.com").text)
        for uri in ("http://jet.uiucirs.com/auth/discord/callback",
                    "https://jet.uiucirs.com.evil.example/auth/discord/callback",
                    "https://jet.uiucirs.com/auth/discord/callback?x=1"):
            with self.subTest(uri=uri), self.assertRaises(RuntimeError):
                create_app(portal=True, config=dict(config, DISCORD_REDIRECT_URI=uri))

    def test_deadline_closes_upload_and_confirm_but_allows_sign_out(self):
        self.sign_in()
        with patch("portal.submissions_closed", return_value=True):
            page = self.client.get("/submit/").text
            self.assertIn("Submissions are closed", page)
            self.assertNotIn('id="scores"', page)
            self.assertEqual(self.post("/submit/q1/photo").status_code, 403)
            self.assertEqual(self.post("/submit/confirm").status_code, 403)
            self.assertEqual(self.post("/auth/logout").status_code, 303)

    def test_deadline_boundary(self):
        from datetime import datetime, timezone
        from portal import submissions_closed
        with patch("portal.datetime") as clock:
            clock.now.return_value = datetime(2027, 1, 17, 7, 59, 59, tzinfo=timezone.utc)
            self.assertFalse(submissions_closed())
            clock.now.return_value = datetime(2027, 1, 17, 8, 0, tzinfo=timezone.utc)
            self.assertTrue(submissions_closed())

    def test_staff_review_permissions_bans_and_removal(self):
        self.site.config["ADMIN_IDS"] = {"111"}
        self.sign_in()
        data = self.submission()
        self.assertEqual(self.post("/submit/confirm", **data).status_code, 200)
        player = "9876543211234567"
        photo = data["q1_photo"]
        for url in ("/staff-review/", f"/staff-review/photo/{photo}", f"/staff-review/remove/{photo}"):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.post("/staff-review/ban", discord_id=player, action="ban").status_code, 403)
        self.sign_in("111")
        self.assertEqual(self.client.get("/staff-review/").status_code, 200)
        self.assertEqual(self.client.get(f"/staff-review/photo/{photo}").status_code, 200)
        self.assertEqual(self.client.post("/staff-review/ban", data={"discord_id": player, "action": "ban"}).status_code, 403)
        self.assertEqual(self.post("/staff-review/ban", discord_id=player, action="ban").status_code, 303)
        self.sign_in(player)
        self.assertEqual(self.post("/submit/q1/photo").status_code, 403)
        self.assertEqual(self.post("/submit/confirm").status_code, 403)
        self.assertIn("Test pilot", self.client.get("/leaderboard/").text)
        self.sign_in("111")
        self.assertEqual(self.client.get(f"/staff-review/remove/{photo}").status_code, 200)
        self.assertEqual(self.post(f"/staff-review/remove/{photo}").status_code, 303)
        self.assertEqual(self.client.get(f"/staff-review/photo/{photo}").status_code, 404)
        self.assertNotIn("Test pilot", self.client.get("/leaderboard/").text)
        self.assertEqual(self.post("/staff-review/ban", discord_id=player, action="unban").status_code, 303)
        with self.site.app_context():
            self.assertFalse(storage.is_banned(player))
            actions = [row[0] for row in storage.db().execute("SELECT action FROM admin_audit ORDER BY id")]
            self.assertEqual(actions, ["ban", "remove_result", "unban"])

    def test_chart_covers_on_overview_and_submission_form(self):
        self.sign_in()
        for client in (self.visitor, self.client):
            page = client.get("/submit/").text
            self.assertEqual(page.count('class="chart-cover"'), len(CHARTS))
            for chart in CHARTS.values():
                url = f"/submit/static/charts/{chart.cover}"
                self.assertIn(f'src="{url}"', page)
                with client.get(url) as image:
                    self.assertEqual(image.status_code, 200)
                    self.assertEqual(image.mimetype, "image/webp")

    def test_invalid_uploads_and_rate_limit(self):
        self.sign_in()
        with patch("portal.read_score") as inference:
            self.assertEqual(self.post("/submit/q1/photo", image=(BytesIO(b"garbage"), "fake.jpg")).status_code, 400)
            with patch("portal.PHOTO_LIMIT", 1024):
                large = (BytesIO(b"x" * 1025), "huge.png")
                self.assertEqual(self.post("/submit/q1/photo", image=large).status_code, 413)
            inference.assert_not_called()
        with self.site.app_context():
            self.assertTrue(all(storage.reserve_upload("123") for _ in range(15)))
            self.assertFalse(storage.reserve_upload("123"))
            self.assertTrue(storage.reserve_upload("another"))

    def test_draft_extraction_is_private_and_discardable(self):
        self.sign_in()
        with patch("portal.read_score", return_value=(1001234, 2111, "")) as inference:
            card = self.upload("q1")
            self.assertEqual(inference.call_args.args[1], CHARTS["q1"])
        self.assertEqual((card["achievement"], card["dx"]), ("100.1234", 2111))
        self.assertIn(card["photo"], self.client.get("/submit/").text)
        proof = self.client.get(card["url"])
        self.assertEqual(proof.mimetype, "image/jpeg")
        self.assertIn("no-store", proof.headers["Cache-Control"])
        self.assertNotIn(b"Private camera metadata", proof.data)
        self.assertEqual(self.visitor.get(card["url"]).status_code, 404)
        self.sign_in("2")
        self.assertEqual(self.client.get(card["url"]).status_code, 404)
        self.assertNotIn(card["photo"], self.client.get("/submit/").text)
        self.post("/submit/q1/discard", photo=card["photo"])
        self.sign_in()
        self.assertEqual(self.client.get(card["url"]).status_code, 200)
        self.assertEqual(self.post("/submit/q1/discard", photo=card["photo"]).json, {})
        self.assertEqual(self.client.get(card["url"]).status_code, 404)

    def test_complete_scores_publish_without_a_checkbox(self):
        self.sign_in()
        self.assertNotIn('type="checkbox"', self.client.get("/submit/").text)
        with patch("portal.read_score", return_value=(999999, 2123, "")):
            data = self.submission(name="<Pilot>")
        data.update(q1_achievement="100.1234%", q1_dx="2,134")
        for invalid in ({"name": " "}, {"name": "A" * 33}, {"q2_dx": ""}, {"q1_achievement": ""},
                        {"q3_achievement": "101.0001"}, {"q3_dx": "2341"}):
            self.assertEqual(self.post("/submit/confirm", **(data | invalid)).status_code, 400)
        self.assertIn("once scores are posted", self.visitor.get("/leaderboard/").text)
        response = self.post("/submit/confirm", **data)
        self.assertEqual(response.json, {"url": "/leaderboard/"})
        board = self.visitor.get(response.json["url"]).text
        for value in ("&lt;Pilot&gt;", "300.6789%", "6,134"):
            self.assertIn(value, board)
        for value in ("private_account", "9876543211234567", data["q1_photo"], "Sample scores", "<small>You"):
            self.assertNotIn(value, board)
        self.assertIn("<small>You", self.client.get("/leaderboard/").text)
        self.assertEqual(self.post("/submit/confirm", **data).status_code, 400)
        other_worker = create_app(portal=True, config=self.config)
        self.assertEqual(other_worker.secret_key, self.site.secret_key)
        self.assertIn("300.6789%", other_worker.test_client().get("/leaderboard/").text)

    def test_confirming_unchanged_results_preserves_update_time(self):
        self.sign_in()
        data = self.submission()
        self.assertEqual(self.post("/submit/confirm", **data).status_code, 200)
        with self.site.app_context(), storage.db() as db:
            db.execute("UPDATE players SET updated=123456")
        photos = {key: value for key, value in data.items() if key.endswith("_photo")}
        self.assertEqual(self.post("/submit/confirm", name=data["name"], **photos).status_code, 200)
        with self.site.app_context():
            self.assertEqual(storage.standings(None)["updated"].timestamp(), 123456)

    def test_missing_replaced_and_expired_photos_block_confirmation(self):
        self.sign_in()
        data = self.submission()
        self.post("/submit/q3/discard", photo=data["q3_photo"])
        self.assertIn("Upload", self.post("/submit/confirm", **data).json["error"])
        current = self.upload("q3")
        self.assertIn("changed", self.post("/submit/confirm", **data).json["error"])
        data["q3_photo"] = current["photo"]
        with self.site.app_context(), storage.db() as db:
            db.execute("UPDATE results SET created=0 WHERE slot='q3'")
        self.assertEqual(self.client.get(current["url"]).status_code, 404)
        self.assertEqual(self.post("/submit/confirm", **data).status_code, 400)
        self.assertIn("once scores are posted", self.visitor.get("/leaderboard/").text)

    def test_resubmission_keeps_best_each_chart_with_its_own_photo_and_dx(self):
        self.sign_in()
        data = self.submission()
        self.assertEqual(self.post("/submit/confirm", **data).status_code, 200)
        worse = self.upload("q1")
        better = self.upload("q2")
        self.assertEqual(worse["best"], 1001111)
        self.assertIn("300.6666%", self.visitor.get("/leaderboard/").text)
        self.assertEqual(self.post(
            "/submit/confirm", name="Pilot",
            q1_photo=worse["photo"], q1_achievement="99.1", q1_dx="2200",
            q2_photo=better["photo"], q2_achievement="100.3333", q2_dx="1999",
            q3_photo=data["q3_photo"],
        ).status_code, 200)
        self.assertEqual(self.client.get(worse["url"]).status_code, 404)
        self.assertEqual(self.client.get(better["url"]).status_code, 200)
        board = self.visitor.get("/leaderboard/").text
        self.assertIn("300.7777%", board)
        self.assertIn("5,999", board)
        self.assertEqual(board.count('<tr class="player">'), 1)

    def test_portal_ranking_uses_q2_then_q1_and_keeps_exact_ties_together(self):
        for name, scores, dx in (
            ("Alpha", ("100", "99", "101"), 2200),
            ("Bravo", ("99", "100", "101"), 2100),
            ("Charlie", ("100", "100", "100"), 2000),
            ("Delta", ("100", "100", "100"), 1900),
        ):
            self.sign_in(name)
            self.assertEqual(self.post("/submit/confirm", **self.submission(name, scores, dx)).status_code, 200)
        with patch("app.event_details", return_value=event_details() | {"player_cap": 1}):
            page = self.visitor.get("/leaderboard/").text
        above, below = page.split("Qualifying line")
        self.assertEqual(above.count("place-1"), 2)
        self.assertIn("Charlie", above)
        self.assertIn("Delta", above)
        self.assertLess(below.index("Bravo"), below.index("Alpha"))

    def test_static_export_excludes_private_data_and_portal_routes(self):
        self.sign_in()
        self.assertIn('href="/submit/"', self.client.get("/").text)
        self.assertEqual(self.post("/submit/confirm", **self.submission(name="Private Pilot")).status_code, 200)
        self.assertEqual(app.test_client().get("/submit/").status_code, 404)
        build_pages(self.root / "export")
        site = self.root / "export/jet-website"
        self.assertFalse((site / "submit").exists())
        self.assertFalse((site / "instance").exists())
        self.assertIn(event_details()["links"]["qualifiers"], (site / "index.html").read_text())
        for path in site.rglob("*.html"):
            self.assertNotIn("/submit/", path.read_text())
            self.assertNotIn("Private Pilot", path.read_text())


class ScoreReadingTests(unittest.TestCase):
    def test_allowed_formats_and_orientation(self):
        for fmt in ("PNG", "JPEG", "WEBP", "HEIF"):
            with self.subTest(fmt=fmt):
                with Image.open(BytesIO(normalize_photo(screenshot(fmt)))) as img:
                    self.assertEqual(img.format, "JPEG")
                    self.assertFalse(img.getexif())
                    if fmt == "JPEG":
                        self.assertEqual(img.size, (80, 120))

    def test_limits_and_precision(self):
        self.assertEqual(achievement_units("101.0000%"), 1010000)
        self.assertEqual(achievement_units("0.0001"), 1)
        for value in ("-1", "100.12345", "NaN", "1e2", "101.1", None):
            with self.assertRaises(ValueError):
                achievement_units(value)
        for chart, maximum in zip(CHARTS.values(), (2238, 2568, 2340), strict=True):
            self.assertEqual(dx_points(f"{maximum:,}", chart), maximum)
            for value in (maximum + 1, "-1", "1.2", True, "2,00"):
                with self.assertRaises(ValueError):
                    dx_points(value, chart)

    @patch("portal.vision.requests.post")
    def test_lumen_request_and_partial_or_malformed_readings(self, post):
        def read(content):
            post.return_value.json.return_value = {"choices": [{"message": {"content": content}}]}
            return read_score(b"jpeg", CHARTS["q1"], "stub-key")

        result = read('```json\n{"achievement":"100.0234","dx_score":2123}\n```')
        self.assertEqual(result, (1000234, 2123, ""))
        request = post.call_args.kwargs
        self.assertEqual(request["json"]["model"], "qwen4-35b-a3b")
        self.assertIn("data:image/jpeg;base64,", json.dumps(request["json"]))
        self.assertNotIn("stub-key", json.dumps(request["json"]))
        self.assertFalse(request["allow_redirects"])
        self.assertEqual(read('{"achievement":99.9,"dx_score":9999}')[:2], (999000, None))
        self.assertIn("mismatch", read('{"wrong_chart":true}')[2])
        self.assertIn("mismatch", read('{"dx_max":2568}')[2])
        self.assertEqual(read("unable to read")[:2], (None, None))
        post.side_effect = requests.Timeout
        self.assertIn("Enter both", read_score(b"", CHARTS["q1"], "stub-key")[2])
