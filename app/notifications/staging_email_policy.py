"""Fail-closed Staging email authorization backed by durable test-run records."""
from dataclasses import dataclass
import os
import re
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import false, func, select, exists

from app import db
from app.config_safety import PRODUCTION_PROJECT_ID
from app.models import EmailOutbox, StagingEmailTestRun

PROJECT = 'prj_yeCWXPd44jShVUGHAgJu9khMjOMv'
ORIGIN = 'https://stock-bridge-staging.vercel.app'
APPROVED_BRANCHES = frozenset(('release/staging-phase6', 'fix/staging-inventory-email-safety'))
METADATA = {
    'VERCEL_PROJECT_ID': PROJECT,
    'VERCEL_ENV': 'preview',
    'VERCEL_TARGET_ENV': 'preview',
    'VERCEL_GIT_REPO_OWNER': 'samuella-code',
    'VERCEL_GIT_REPO_SLUG': 'stock-bridge',
}
RUN_ID_PATTERN = re.compile(r'^[0-9a-f]{32}$')


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def _database_datetime(value):
    """SQLite test databases discard tzinfo; interpret their DB values as UTC."""
    if isinstance(value, datetime) and value.tzinfo is None:
        try:
            if db.session.get_bind().dialect.name == 'sqlite':
                return value.replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return _aware(value)


@dataclass(frozen=True)
class Policy:
    mode: str
    run_id: str = ''
    recipients: frozenset = frozenset()
    started_at: datetime | None = None
    expires_at: datetime | None = None

    def allows(self, recipient):
        return (
            isinstance(recipient, str)
            and recipient.strip().lower() in self.recipients
        )

    def conditions(self):
        if self.mode == 'blocked':
            return (false(),)
        if self.mode == 'production':
            return ()
        database_clock = (
            func.clock_timestamp()
            if db.session.get_bind().dialect.name == 'postgresql'
            else func.current_timestamp()
        )
        active_registry = exists(select(1).where(
            StagingEmailTestRun.run_id == self.run_id,
            StagingEmailTestRun.revoked_at.is_(None),
            StagingEmailTestRun.started_at <= database_clock,
            StagingEmailTestRun.expires_at > database_clock,
        ))
        return (
            EmailOutbox.staging_test_run_id == self.run_id,
            EmailOutbox.staging_test_run_associated_at.isnot(None),
            EmailOutbox.staging_test_run_associated_at >= self.started_at,
            EmailOutbox.staging_test_run_associated_at < self.expires_at,
            func.lower(EmailOutbox.recipient_email).in_(sorted(self.recipients)),
            active_registry,
        )

    def permits_job(self, recipient, row=None):
        if self.mode == 'production':
            return True
        if self.mode != 'staging' or row is None or not self.allows(recipient):
            return False
        associated_at = _database_datetime(row.staging_test_run_associated_at)
        started_at = _database_datetime(self.started_at)
        expires_at = _database_datetime(self.expires_at)
        return bool(
            row.staging_test_run_id == self.run_id
            and associated_at and started_at and expires_at
            and started_at <= associated_at < expires_at
            and recipient == row.recipient_email
        )


def _database_now():
    """Read the database clock; Python/caller timestamps never authorize a run."""
    bind = db.session.get_bind()
    if bind.dialect.name == 'postgresql':
        value = db.session.execute(select(func.clock_timestamp())).scalar_one()
        return _aware(value)
    # SQLite is used only by isolated tests; production Staging is PostgreSQL.
    value = db.session.execute(select(func.current_timestamp())).scalar_one()
    return _database_datetime(value)


def policy(now=None):
    """Resolve the configured run ID against its durable registry row.

    ``now`` is intentionally ignored: only the database clock determines whether
    a registered run is currently active.
    """
    config = current_app.config
    opted_in = config.get('STAGING_INVENTORY_EMAIL_TEST_ENABLED', False)
    project = os.getenv('VERCEL_PROJECT_ID')
    raw_origin = config.get('INVENTORY_EMAIL_BASE_URL', '')
    origin = raw_origin.rstrip('/') if isinstance(raw_origin, str) else ''

    production = (
        project == PRODUCTION_PROJECT_ID
        and os.getenv('VERCEL_ENV') == 'production'
        and os.getenv('VERCEL_TARGET_ENV') == 'production'
        and not opted_in
        # Legacy continuous-mode flag remains a Production fail-closed guard only;
        # it never grants Staging authorization.
        and not config.get('STAGING_INVENTORY_EMAIL_CONTINUOUS_ENABLED', False)
        and origin != ORIGIN
        and all(os.getenv(key) in (None, expected) for key, expected in (
            ('VERCEL_GIT_REPO_OWNER', 'samuella-code'),
            ('VERCEL_GIT_REPO_SLUG', 'stock-bridge'),
            ('VERCEL_GIT_PROVIDER', 'github'),
            ('VERCEL', '1'),
        ))
    )
    if production:
        return Policy('production')

    branch = os.getenv('VERCEL_GIT_COMMIT_REF')
    if (any(os.getenv(key) != value for key, value in METADATA.items())
            or branch not in APPROVED_BRANCHES or origin != ORIGIN):
        return Policy('blocked')
    if opted_in is not True:
        return Policy('blocked')

    run_id = config.get('STAGING_INVENTORY_EMAIL_TEST_RUN_ID', '')
    if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
        return Policy('blocked')

    try:
        # Isolate lookup failures so they cannot roll back the caller's
        # unrelated work in the surrounding session transaction.
        with db.session.begin_nested():
            run = db.session.execute(
                select(StagingEmailTestRun).where(
                    StagingEmailTestRun.run_id == run_id
                ).execution_options(populate_existing=True)
            ).scalar_one_or_none()
            database_now = _database_now()
    except Exception:
        return Policy('blocked')
    if run is None or database_now is None or run.revoked_at is not None:
        return Policy('blocked')

    started_at = _database_datetime(run.started_at)
    expires_at = _database_datetime(run.expires_at)
    if (started_at is None or expires_at is None or not started_at < expires_at
            or expires_at - started_at != timedelta(hours=1)
            or not started_at <= database_now < expires_at):
        return Policy('blocked')

    raw_recipients = run.approved_recipients
    if not isinstance(raw_recipients, list) or not 1 <= len(raw_recipients) <= 20:
        return Policy('blocked')
    recipients = []
    for entry in raw_recipients:
        if (not isinstance(entry, str) or entry != entry.strip().lower()
                or len(entry) > 180
                or not re.fullmatch(r"[a-z0-9][a-z0-9.!#$%&'*+/=?^_`{|}~-]*@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}", entry)):
            return Policy('blocked')
        recipients.append(entry)
    if len(set(recipients)) != len(recipients):
        return Policy('blocked')
    return Policy('staging', run_id, frozenset(recipients), started_at, expires_at)


def stamp_test_job(row):
    """Associate only newly queued, allowlisted jobs with the selected durable run."""
    selected = policy()
    if selected.mode == 'staging' and selected.allows(row.recipient_email):
        if db.session.get_bind().dialect.name == 'sqlite':
            try:
                with db.session.begin_nested():
                    associated_at = _database_now()
            except Exception:
                return row
            if associated_at is None:
                return row
            row.staging_test_run_associated_at = associated_at
        row.staging_test_run_id = selected.run_id
    return row
