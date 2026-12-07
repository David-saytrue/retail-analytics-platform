"""Read the retail ETL run log and data freshness as JSON."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
import logging

from retail import psql


STATUS_SQL = """
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT json_build_object(
    'checked_at', statement_timestamp(),
    'latest_attempt', (
        SELECT row_to_json(attempt)
        FROM (
            SELECT run_id, source_file, status, started_at, finished_at, new_versions, error
            FROM ops.runs
            ORDER BY started_at DESC, run_id DESC
            LIMIT 1
        ) AS attempt
    ),
    'last_successful_run', (
        SELECT row_to_json(successful_run)
        FROM (
            SELECT run_id, source_file, status, started_at, finished_at, new_versions, error
            FROM ops.runs
            WHERE status = 'success'
            ORDER BY finished_at DESC NULLS LAST, run_id DESC
            LIMIT 1
        ) AS successful_run
    ),
    'latest_source_update', (SELECT max(updated_at) FROM raw.events)
);
COMMIT;
"""


@dataclass(frozen=True)
class Run:
    run_id: str
    source_file: str
    status: str
    started_at: str
    finished_at: str | None
    new_versions: int | None
    error: str | None


@dataclass(frozen=True)
class MonitorReport:
    checked_at: str
    latest_attempt: Run | None
    last_successful_run: Run | None
    latest_source_update: str | None
    sources: dict[str, str] = field(default_factory=lambda: {
        'latest_attempt': 'ops.runs',
        'last_successful_run': 'ops.runs',
        'latest_source_update': 'raw.events.updated_at',
    })


def read_status() -> MonitorReport:
    """Return run history and source freshness from the same database snapshot."""
    payload = json.loads(psql(STATUS_SQL))
    attempt = payload['latest_attempt']
    success = payload['last_successful_run']
    return MonitorReport(
        checked_at=payload['checked_at'],
        latest_attempt=Run(**attempt) if attempt is not None else None,
        last_successful_run=Run(**success) if success is not None else None,
        latest_source_update=payload['latest_source_update'],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    logging.basicConfig(level=logging.ERROR, format='%(levelname)s: %(message)s')
    try:
        report = read_status()
    except (OSError, RuntimeError, ValueError) as exc:
        logging.error('Could not read ETL status: %s', exc)
        return 1
    print(json.dumps(asdict(report), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
