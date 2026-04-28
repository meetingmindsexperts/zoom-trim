"""Local CLI."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date

from app.db.session import session_scope
from app.logging_config import configure_logging, get_logger
from app.models.job import Job
from app.services.fetch_batch import fetch_and_enqueue

log = get_logger("cli")


def _parse_date(s: str) -> date:
    return date.fromisoformat(s)


def cmd_fetch(args: argparse.Namespace) -> int:
    result = fetch_and_enqueue(
        from_date=_parse_date(args.from_date),
        to_date=_parse_date(args.to_date),
        user_id=args.user,
    )
    print(
        json.dumps(
            {
                "batch_id": result.batch_id,
                "enqueued": result.enqueued,
                "skipped_duplicate": result.skipped_duplicate,
                "skipped_no_video": result.skipped_no_video,
            },
            indent=2,
        )
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    with session_scope() as s:
        job = s.get(Job, uuid.UUID(args.job_id))
        if job is None:
            print("not_found", file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "id": str(job.id),
                    "status": job.status,
                    "error_code": job.error_code,
                    "output_path": job.output_path,
                    "trim_ratio": job.trim_ratio,
                },
                indent=2,
            )
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="zoom-trim")
    sub = parser.add_subparsers(dest="cmd", required=True)

    fetch = sub.add_parser("fetch", help="Pull recordings for a date range and enqueue jobs")
    fetch.add_argument("--from", dest="from_date", required=True, help="YYYY-MM-DD")
    fetch.add_argument("--to", dest="to_date", required=True, help="YYYY-MM-DD")
    fetch.add_argument("--user", default="me", help="Zoom user id (default: 'me')")
    fetch.set_defaults(fn=cmd_fetch)

    st = sub.add_parser("status", help="Print a job's current status")
    st.add_argument("--job-id", required=True)
    st.set_defaults(fn=cmd_status)

    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
