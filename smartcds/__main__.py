"""Command line: ``smartcds [serve|migrate|new-key|report]``.

Created On 6 November 2026
"""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from prometheus_client import start_http_server

from . import feedback
from .app import create_app
from .config import Settings
from .observability import configure_logging


def main(argv: list[str] | None = None) -> None:
    load_dotenv(".env")
    parser = argparse.ArgumentParser(prog="smartcds", description="SMART on FHIR + CDS Hooks server")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "migrate", "new-key", "report"],
                        help="serve (default); migrate: create or update the tables; new-key: print a session "
                             "key; report: how often each service was overridden")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = parser.parse_args(argv)
    if args.command == "new-key":
        print(Fernet.generate_key().decode())
        return

    configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
    if args.command in ("migrate", "report"):
        url = os.environ.get("DATABASE_URL")
        if not url:
            sys.exit("DATABASE_URL is not set")
        engine = feedback.make_engine(url)
        if args.command == "migrate":
            feedback.migrate(engine)
        else:
            for row in feedback.report(engine):
                print(f"{row['service']}: {row['total']} answer(s), {row['overridden'] / row['total']:.0%} overridden")
        return

    try:
        app = create_app(Settings.from_env())
    except ValueError as exc:
        sys.exit(f"Configuration error: {exc}")
    if port := int(os.environ.get("METRICS_PORT", "0")):
        start_http_server(port)  # its own port, so that metrics are never public by accident
    # no access log: it would write the authorization code from the callback address. see requestmiddleware.
    uvicorn.run(app, host=args.host, port=args.port, access_log=False, log_config=None, server_header=False)


if __name__ == "__main__":
    main()
