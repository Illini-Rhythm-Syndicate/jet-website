"""Publish only redirects from the old GitHub Pages URLs to the tournament site."""

from pathlib import Path
from shutil import rmtree

PROJECT = "jet-website"
ORIGIN = "https://jet.uiucirs.com"
REDIRECTS = {
    "index.html": "/",
    "leaderboard/index.html": "/leaderboard/",
    "submit/index.html": "/submit/",
    # Serve the browser redirect as HTML, even for the old calendar download.
    "jet.ics/index.html": "/jet.ics",
    "404.html": "/",
}


def redirect_page(target: str) -> str:
    # The destination is fixed. JS keeps query strings and section links, while
    # the zero-second refresh also works for crawlers and browsers without JS.
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>J.E.T. — January Enterrium Tournament</title>
  <link rel="canonical" href="{target}">
  <script>location.replace("{target}" + location.search + location.hash);</script>
  <meta http-equiv="refresh" content="0; url={target}">
</head>
<body>
  <p>J.E.T. has moved to <a href="{target}">{target}</a>.</p>
</body>
</html>
"""


def build_pages(root: Path) -> None:
    output = root / PROJECT
    if output.exists():
        rmtree(output)
    for filename, route in REDIRECTS.items():
        path = output / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(redirect_page(ORIGIN + route), encoding="utf-8")


if __name__ == "__main__":
    build_pages(Path(__file__).resolve().parent / "_site")
