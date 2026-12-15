"""Explicit registration and revocation operations for Staging email test runs."""
import re
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app

from app import db
from app.models import StagingEmailTestRun
from app.notifications.staging_email_policy import METADATA, ORIGIN, APPROVED_BRANCHES

_EMAIL = re.compile(r"^[a-z0-9][a-z0-9.!#$%&'*+/=?^_`{|}~-]*@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}$")


def normalize_recipients(recipients):
    if isinstance(recipients, str) or not isinstance(recipients, (list, tuple, set, frozenset)):
        raise ValueError('Recipients must be supplied as a list of email addresses')
    normalized = []
    for value in recipients:
        if not isinstance(value, str):
            raise ValueError('Every approved recipient must be an email address')
        address = value.strip().lower()
        if len(address) > 180 or not _EMAIL.fullmatch(address):
            raise ValueError('An approved recipient address is invalid')
        normalized.append(address)
    if not 1 <= len(normalized) <= 20:
        raise ValueError('A test run requires between 1 and 20 approved recipients')
    if len(normalized) != len(set(normalized)):
        raise ValueError('Approved recipients must be unique')
    return sorted(normalized)


def register_test_run(recipients):
    """Register one one-hour run; PostgreSQL triggers own lifecycle timestamps."""
    raw_origin = current_app.config.get('INVENTORY_EMAIL_BASE_URL', '')
    origin = raw_origin.rstrip('/') if isinstance(raw_origin, str) else ''
    import os
    if (current_app.config.get('STAGING_INVENTORY_EMAIL_TEST_ENABLED') is not True
            or origin != ORIGIN
            or any(os.getenv(key) != value for key, value in METADATA.items())
            or os.getenv('VERCEL_GIT_COMMIT_REF') not in APPROVED_BRANCHES):
        raise RuntimeError('Staging email test-run registration is not authorized in this deployment')
    approved = normalize_recipients(recipients)
    run_id = secrets.token_hex(16)
    # BEFORE INSERT triggers replace these placeholders with clock_timestamp().
    placeholder = datetime(2000, 1, 1, tzinfo=timezone.utc)
    if db.session.get_bind().dialect.name == 'sqlite':
        # SQLite is a test-only portability path; it has no timezone-aware clock trigger.
        placeholder = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)
    run = StagingEmailTestRun(
        run_id=run_id,
        started_at=placeholder,
        expires_at=(placeholder + timedelta(hours=1)
                    if db.session.get_bind().dialect.name == 'sqlite' else placeholder),
        created_at=placeholder,
        revoked_at=None,
        approved_recipients=approved,
    )
    db.session.add(run)
    db.session.commit()
    db.session.refresh(run)
    return run


def revoke_test_run(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise ValueError('Invalid Staging email test-run ID')
    run = (StagingEmailTestRun.query.filter_by(run_id=run_id)
           .populate_existing().with_for_update().one_or_none())
    if run is None:
        db.session.rollback()
        return False
    if run.revoked_at is None:
        run.revoked_at = datetime.now(timezone.utc)  # PostgreSQL trigger replaces this value.
        db.session.commit()
    else:
        db.session.rollback()
    return True
