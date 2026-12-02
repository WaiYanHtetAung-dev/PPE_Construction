"""Report aggregate incident outbox health without publishing or modifying events."""

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import aware
from app.db.models import IncidentOutbox, utcnow
from app.db.session import SessionLocal


@dataclass(frozen=True)
class OutboxStatus:
    pending: int
    due: int
    retrying: int
    oldest_pending_seconds: int | None


def inspect_pending(db: Session, observed_at: datetime) -> OutboxStatus:
    pending, due, retrying, oldest = db.execute(
        select(
            func.count(),
            func.count().filter(or_(IncidentOutbox.retry_at.is_(None), IncidentOutbox.retry_at <= observed_at)),
            func.count().filter(IncidentOutbox.attempts > 0),
            func.min(IncidentOutbox.created_at),
        ).where(IncidentOutbox.published_at.is_(None))
    ).one()
    age = max(0, int((observed_at - aware(oldest)).total_seconds())) if oldest is not None else None
    return OutboxStatus(pending, due, retrying, age)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fail-at-age-seconds', type=int, help='Operator-selected backlog age threshold')
    args = parser.parse_args(argv)
    if args.fail_at_age_seconds is not None and args.fail_at_age_seconds < 1:
        parser.error('--fail-at-age-seconds must be positive')
    try:
        with SessionLocal() as db:
            if db.get_bind().dialect.name == 'postgresql':
                db.execute(text("SET LOCAL statement_timeout = '2s'"))
            status = inspect_pending(db, utcnow())
    except SQLAlchemyError:
        print(json.dumps({'status': 'outbox_unavailable'}))
        return 2

    print(json.dumps(asdict(status)))
    age = status.oldest_pending_seconds
    return int(args.fail_at_age_seconds is not None and age is not None and age >= args.fail_at_age_seconds)


if __name__ == '__main__':
    raise SystemExit(main())
