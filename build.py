"""Runs on every deployment: build the web app, create the tables, load the restaurants.

It is safe to run again and again: the schema says "if not exists" and the seed updates rows in place.
"""

import os
import shutil
import subprocess
from pathlib import Path

WEB = Path(__file__).parent / "web"


def build_web() -> None:
    for command in (["npm", "ci", "--no-audit", "--no-fund"], ["npm", "run", "build"]):
        subprocess.run(command, cwd=WEB, check=True)
    if os.environ.get("VERCEL"):  # the server only needs web/dist
        shutil.rmtree(WEB / "node_modules")


def prepare_database() -> None:
    from app import db
    from app.seed import seed

    seed()
    db.close_pool()


if __name__ == "__main__":
    if (WEB / "package.json").exists():
        build_web()
    if os.environ.get("DATABASE_URL"):
        prepare_database()
