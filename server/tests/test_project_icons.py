import base64
import os
import sqlite3

from hypergravity_server.db import Database
from hypergravity_server.project_icons import Icon, discover, picture


BLUE = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPgUMoGAADLAJbUldPAAAAAAElFTkSuQmCC")
ORANGE = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4n8YAAAPNAWbDbP9aAAAAAElFTkSuQmCC")


def test_primary_art_and_latest_copy(tmp_path):
    (tmp_path / "favicon.png").write_bytes(BLUE)
    (tmp_path / "AppIcon.png").write_bytes(BLUE)
    art = tmp_path / "mac/App/IconPictures"
    art.mkdir(parents=True)
    (art / "AppIcon-Default.png").write_bytes(ORANGE)
    os.utime(tmp_path / "AppIcon.png", (1, 1))
    assert discover(str(tmp_path)) == picture(ORANGE)
    (art / "AppIcon-Dark.png").write_bytes(BLUE)
    assert discover(str(tmp_path)) == picture(ORANGE)
    (tmp_path / "AppIcon.png").write_bytes(BLUE)
    os.utime(art / "AppIcon-Default.png", (1, 1))
    assert discover(str(tmp_path)) == picture(BLUE)


def test_catalog_ignores_unreferenced_art_and_appearance_variants(tmp_path):
    art = tmp_path / "App/Assets.xcassets/AppIcon.appiconset"
    art.mkdir(parents=True)
    (art / "Current.png").write_bytes(ORANGE)
    (art / "Abandoned.png").write_bytes(BLUE)
    (art / "Night.png").write_bytes(BLUE)
    (art / "Contents.json").write_text(
        '{"images":[{"filename":"Night.png","appearances":[{"value":"dark"}]},{"filename":"Current.png"}]}'
    )
    assert discover(str(tmp_path)) == picture(ORANGE)


def test_art_stays_in_project(tmp_path):
    art = tmp_path / "art"
    art.mkdir()
    (tmp_path / "AppIcon.png").write_bytes(ORANGE)
    os.link(tmp_path / "AppIcon.png", art / "icon.png")
    (art / "AppIcon.png").symlink_to(tmp_path / "AppIcon.png")
    (art / "public").symlink_to(tmp_path, target_is_directory=True)
    (art / "vendor").mkdir()
    (art / "vendor/logo.png").write_bytes(BLUE)
    assert not discover(str(art))


async def test_old_database_and_late_scan(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE project_icons (path TEXT PRIMARY KEY, picture TEXT NOT NULL)")
        conn.execute("INSERT INTO project_icons VALUES ('a', ?), ('b', '')", (picture(BLUE),))
    db = Database(path)
    await db.init()
    await db.init()
    await db.remember_icon("a", picture(ORANGE))
    assert await db.project_icon("a") == Icon(picture(ORANGE), "automatic", picture(BLUE))
    await db.remember_icon("b", picture(ORANGE))
    assert await db.project_icon("b") == Icon("", "hidden")
    for choice in [Icon(picture(BLUE), "custom"), Icon("", "hidden")]:
        await db.save_icon("a", choice)
        await db.remember_icon("a", picture(ORANGE))
        assert await db.project_icon("a") == choice
