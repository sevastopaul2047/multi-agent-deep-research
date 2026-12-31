"""Single-process launcher. --demo deliberately ignores live credentials."""

import argparse
import os
from tempfile import TemporaryDirectory

import uvicorn
from dotenv import load_dotenv

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description="Run the research web workspace.")
    parser.add_argument("--demo", action="store_true", help="Loopback-only simulated research")
    args = parser.parse_args()
    if not args.demo:
        load_dotenv(".env")
    port = int(os.getenv("PORT", "8000"))
    options = dict(port=port, access_log=False, proxy_headers=False, workers=1)
    if args.demo:
        with TemporaryDirectory() as directory:
            app = create_app(local_demo=True, env={"WEB_ARCHIVE_DIR": directory})
            uvicorn.run(app, host="127.0.0.1", **options)
    else:
        uvicorn.run(create_app(), host=os.getenv("HOST", "127.0.0.1"), **options)


if __name__ == "__main__":
    main()
