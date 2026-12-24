"""Render the Flask routes as a GitHub Pages project site."""

from pathlib import Path
from shutil import copytree, rmtree

from app import app

PROJECT = "jet-website"
BASE_URL = f"https://illini-rhythm-syndicate.github.io/{PROJECT}/"


def build_pages(root: Path) -> None:
    # Flask uses the path in base_url as SCRIPT_NAME for links and social previews.
    client = app.test_client()
    pages = {}
    for route in ("/", "/leaderboard/", "/jet.ics"):
        response = client.get(route, base_url=BASE_URL)
        if response.status_code != 200:
            raise RuntimeError(f"Failed to render {route}: {response.status}")
        filename = route.lstrip("/") + ("index.html" if route.endswith("/") else "")
        pages[filename] = response.data

    output = root / PROJECT
    if output.exists():
        rmtree(output)
    copytree(app.static_folder, output / "static")
    for filename, data in pages.items():
        path = output / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


if __name__ == "__main__":
    build_pages(Path(app.root_path) / "_site")
