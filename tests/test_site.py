import json
import tempfile
import unittest
from html import escape
from pathlib import Path
from unittest.mock import patch

from app import app, event_details, load_standings, rank_players
from build_pages import build_pages


def player(name, achievement, dx_score):
    return {"name": name, "achievement": achievement, "dx_score": dx_score}


class SiteTests(unittest.TestCase):
    def test_footer_privacy_notice(self):
        page = app.test_client().get("/").text
        self.assertIn("Privacy notice", page)
        self.assertIn("UIUC Lumen", page)
        self.assertIn("Discord user ID", page)
        self.assertEqual(page.count('name="footer-info"'), 2)
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.snapshot = Path(temp.name) / "scores.json"
        config = patch.dict(app.config, TESTING=True, STANDINGS_FILE=self.snapshot)
        config.start()
        self.addCleanup(config.stop)
        self.client = app.test_client()

    def test_event_page(self):
        page = self.client.get("/").get_data(as_text=True)
        for value in ("maimai DX", "January 30, 2027", "Enterrium", "Woodfield Mall",
                      "Schaumburg, IL", "Staff", 'href="/leaderboard/"', "JET-411892",
                      "images/derakkuma.svg", "images/jet.ico", "<dt>Event fee</dt>",
                      "<dt>Player cap</dt><dd>16</dd>", "<dt>Spectators</dt><dd>Free</dd>"):
            self.assertIn(value, page)
        self.assertNotIn('href="None"', page)
        self.assertNotIn("Venue fee", page)
        self.assertNotIn("soon", page.lower())
        self.assertNotIn("Add to Calendar", page)
        for key in ("rules", "qualifiers", "discord"):
            link = event_details()["links"][key]
            self.assertIn(f'href="{escape(link)}"', page)

    def test_staff_profiles(self):
        staff = event_details()["staff"]
        originals = Path(app.root_path, "staff").glob("*.png")
        self.assertCountEqual([member["name"] for member in staff], [f.stem for f in originals])
        page = self.client.get("/").get_data(as_text=True)
        self.assertEqual(page.count("Tournament Director"), 1)
        self.assertEqual(page.count("Organizing Staff"), 1)
        self.assertLess(page.index("Tournament Director"), page.index("SheffyMX"))
        self.assertLess(page.index("SheffyMX"), page.index("Organizing Staff"))
        self.assertLess(page.index("Organizing Staff"), page.index("Volunteers"))
        self.assertLess(page.index("Volunteers"), page.index("Volunteer application"))
        for member in staff:
            name = member["name"]
            label = f"<strong>{escape(name)}</strong>"
            self.assertLess(page.index(member["role"]), page.index(label))
            self.assertLess(page.index(label), page.index("Volunteers"))
            self.assertTrue(Path(app.static_folder, "images/staff", member["avatar"]).is_file())

    def test_hosts_follow_volunteers_on_homepage(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertLess(page.index("Volunteers"), page.index("Hosted By"))
        hosts = page.split("Hosted By", 1)[1]
        for host in event_details()["hosts"]:
            self.assertIn(host["name"], hosts)
            self.assertIn(f'href="{host["url"]}"', hosts)
            path = f'images/affiliates/{host["logo"]}'
            self.assertIn(f'src="/static/{path}"', hosts)
            self.assertTrue(Path(app.static_folder, path).is_file())
        self.snapshot.write_text('{"players": []}')
        self.assertNotIn(b"Hosted By", self.client.get("/leaderboard").data)

    def test_published_event_links_and_staff(self):
        event = event_details()
        event["links"]["registration"] = "https://example.org/register"
        event["staff"] = [{"role": "Organizer", "name": "A & B"}]
        event["event_fee"] = "$5"
        with patch("app.event_details", return_value=event):
            page = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="https://example.org/register"', page)
        self.assertIn("A &amp; B", page)
        self.assertIn("$5", page)
        self.assertNotIn("Coming soon", page)

    def test_all_day_calendar(self):
        response = self.client.get("/jet.ics")
        self.assertEqual(response.mimetype, "text/calendar")
        self.assertIn(b"DTSTART;VALUE=DATE:20270130\r\nDTEND;VALUE=DATE:20270131", response.data)
        self.assertIn(b"LOCATION:Enterrium\\, 2 Woodfield Mall", response.data)

    def test_sitemap_and_canonical_urls(self):
        import xml.etree.ElementTree as ET
        self.snapshot.write_text('{"players": []}')
        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.mimetype, "application/xml")
        root = ET.fromstring(response.data)
        urls = [element.text for element in root.findall("{*}url/{*}loc")]
        self.assertEqual(urls, ["https://jet.uiucirs.com/", "https://jet.uiucirs.com/leaderboard/",
                                "https://jet.uiucirs.com/submit/"])
        for route in ("/", "/leaderboard/"):
            page = self.client.get(route).get_data(as_text=True)
            self.assertIn(f'<link rel="canonical" href="https://jet.uiucirs.com{route}">', page)

    def test_pages_export(self):
        self.snapshot.write_text(json.dumps({"players": [player("Milk", "302", 9100)]}))
        root = self.snapshot.parent / "export"
        build_pages(root)
        site = root / "jet-website"
        home = (site / "index.html").read_text(encoding="utf-8")
        board = (site / "leaderboard/index.html").read_text(encoding="utf-8")
        self.assertIn('href="/jet-website/leaderboard/"', home)
        self.assertIn('href="/jet-website/"', board)
        self.assertIn("Milk", board)
        for page in (home, board):
            self.assertIn('href="/jet-website/static/site.css?v=heading-spacing-1"', page)
            self.assertIn("https://illini-rhythm-syndicate.github.io/jet-website/static/images/share.jpg", page)
        self.assertTrue((site / "static/site.css").is_file())
        self.assertTrue((site / "jet.ics").is_file())
        self.assertFalse((site / "data").exists())

    def test_pages_rejects_broken_scores(self):
        self.snapshot.write_text("{")
        with self.assertLogs(app.logger, level="ERROR"), self.assertRaisesRegex(RuntimeError, "503"):
            build_pages(self.snapshot.parent / "export")

    def test_ranking_order_and_ties(self):
        rows = rank_players([
            player("A", "302.0899", 9500),
            player("B", "302.0900", 9200),
            player("C", "302.0900", 9300),
            player("D", "302.09", 9300),
        ])
        self.assertEqual([(row["name"], row["rank"]) for row in rows],
                         [("C", 1), ("D", 1), ("B", 3), ("A", 4)])

    def test_leaderboard_preview(self):
        self.snapshot.write_text(json.dumps({
            "preview": True,
            "qualifying_spots": 16,
            "players": [player(f"Player {i}", "302", 9500 - i) for i in range(1, 21)]
        }))
        page = self.client.get("/leaderboard").get_data(as_text=True)
        self.assertNotIn('type="search"', page)
        self.assertIn("Sample scores only", page)
        above, below = page.split("Qualifying line")
        self.assertEqual(above.count('<tr class="player">'), 16)
        self.assertEqual(below.count('<tr class="player">'), 4)

    def test_cutoff_keeps_tied_players_together(self):
        self.snapshot.write_text(json.dumps({
            "qualifying_spots": 1,
            "players": [player("A", "302", 9200), player("B", "302", 9200), player("C", "301", 9400)]
        }))
        self.assertEqual(load_standings()["cutoff"], 2)
        page = self.client.get("/leaderboard").get_data(as_text=True)
        self.assertLess(page.index("<bdi>B</bdi>"), page.index("Qualifying line"))
        self.assertLess(page.index("Qualifying line"), page.index("<bdi>C</bdi>"))

    def test_new_snapshot_on_next_request(self):
        self.snapshot.write_text('{"players": []}')
        self.assertIn(b"once scores are posted", self.client.get("/leaderboard").data)
        self.snapshot.write_text(json.dumps({
            "preview": False, "updated_at": "2027-01-30T19:15:00+00:00",
            "players": [player("<Jet>", "302.6", 9110)],
        }))
        page = self.client.get("/leaderboard").get_data(as_text=True)
        for value in ("&lt;Jet&gt;", "302.6000%", "9,110", "1:15 PM CST"):
            self.assertIn(value, page)
        self.assertNotIn("Sample scores", page)
        self.assertNotIn("Qualifying line", page)

    def test_missing_or_invalid_scores(self):
        for data in (None, "{", '{"players": [{"name":"x","achievement":"NaN","dx_score":15}]}'):
            if data:
                self.snapshot.write_text(data)
            with self.assertLogs(app.logger, level="ERROR"):
                response = self.client.get("/leaderboard")
            self.assertIn(b"temporarily unavailable", response.data)
