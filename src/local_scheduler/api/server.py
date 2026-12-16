from __future__ import annotations

import argparse

import uvicorn

from local_scheduler.api import create_app


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Local Scheduler desktop API sidecar.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--db", default=None)
    parser.add_argument("--token", default=None)
    args = parser.parse_args()
    app = create_app(db_path=args.db, token=args.token)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
