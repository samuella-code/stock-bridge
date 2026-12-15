"""Durable registry authorization and outbox dispatch regression tests."""
from datetime import timedelta
from unittest.mock import Mock

import pytest

from app import db
from app.models import EmailOutbox
from app.models import NotificationPreference
from app.notifications.email_outbox import dispatch_one, claim
from app.notifications.staging_email_policy import policy, METADATA, ORIGIN, APPROVED_BRANCHES
from app.notifications.staging_email_runs import register_test_run, revoke_test_run
from sqlalchemy import select, update
from sqlalchemy.dialects import postgresql
from tests.test_multi_business import app
from tests.test_notifications_business_profile import setup, product, sale


@pytest.fixture

def staging(app, monkeypatch):
    for key, value in METADATA.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv('VERCEL_GIT_COMMIT_REF', 'release/staging-phase6')
    app.config.update(
        INVENTORY_EMAILS_ENABLED=True, INVENTORY_EMAIL_BASE_URL=ORIGIN,
        INVENTORY_EMAIL_TRIGGER_URL='', STAGING_INVENTORY_EMAIL_TEST_ENABLED=True,
        STAGING_INVENTORY_EMAIL_TEST_RUN_ID='',
        STAGING_INVENTORY_EMAIL_CONTINUOUS_ENABLED=False,
    )
    monkeypatch.setattr('app.notifications.email_outbox.requests.post',
                        Mock(side_effect=AssertionError('External HTTP forbidden')))
    sent = []
    monkeypatch.setattr('app.email_service._send_email', lambda *a, **k: sent.append(a) or True)
    return sent


def activate(app, recipients=('multi@example.invalid',)):
    run = register_test_run(list(recipients))
    app.config['STAGING_INVENTORY_EMAIL_TEST_RUN_ID'] = run.run_id
    return run


@pytest.mark.parametrize('branch', sorted(APPROVED_BRANCHES))
def test_registered_allowlisted_outbox_association_dispatches_once(app, staging, monkeypatch, branch):
    monkeypatch.setenv('VERCEL_GIT_COMMIT_REF', branch)
    run = activate(app)
    client, _, _ = setup(app)
    item = product(client)
    sale(client, item, 3)
    row = EmailOutbox.query.one()
    assert row.staging_test_run_id == run.run_id
    assert row.staging_test_run_associated_at is not None
    assert dispatch_one() == 'sent'
    assert dispatch_one() == 'idle'
    assert len(staging) == 1
    db.session.refresh(row)
    assert row.status == 'sent' and row.attempt_count == 1


def test_jobs_without_registered_run_are_never_associated_or_claimed(app, staging):
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    row = EmailOutbox.query.one()
    assert row.staging_test_run_id is None
    assert row.staging_test_run_associated_at is None
    assert dispatch_one() == 'disabled'
    assert claim() is None
    assert row.status == 'pending' and row.attempt_count == 0
    assert not staging


def test_allowlist_is_durable_and_case_normalized(app, staging):
    activate(app, ('  MULTI@EXAMPLE.INVALID ',))
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    assert dispatch_one() == 'sent'
    assert staging


def test_unapproved_recipient_is_not_associated(app, staging):
    activate(app, ('approved@example.invalid',))
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    row = EmailOutbox.query.one()
    assert row.staging_test_run_id is None
    assert dispatch_one() == 'idle'
    assert not staging and row.attempt_count == 0


def test_revocation_blocks_claim_and_dispatch(app, staging):
    run = activate(app)
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    assert revoke_test_run(run.run_id)
    assert policy().mode == 'blocked'
    assert dispatch_one() == 'disabled'
    assert EmailOutbox.query.one().attempt_count == 0
    assert not staging


def test_revocation_releases_transaction_on_missing_or_already_revoked_run(app, staging):
    assert revoke_test_run('0' * 32) is False
    assert not db.session().in_transaction()

    run = activate(app)
    assert revoke_test_run(run.run_id) is True
    assert not db.session().in_transaction()
    assert revoke_test_run(run.run_id) is True
    assert not db.session().in_transaction()


def test_allowlist_rechecked_after_render(app, staging, monkeypatch):
    activate(app)
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    from app.notifications import email_outbox
    original = email_outbox.render_template
    def revoke_during_render(*args, **kwargs):
        html = original(*args, **kwargs)
        revoke_test_run(app.config['STAGING_INVENTORY_EMAIL_TEST_RUN_ID'])
        return html
    monkeypatch.setattr(email_outbox, 'render_template', revoke_during_render)
    assert dispatch_one() == 'suppressed'
    assert not staging


@pytest.mark.parametrize('key,value', [
    *((key, 'wrong') for key in METADATA),
    ('VERCEL_GIT_COMMIT_REF', None),
    ('VERCEL_GIT_COMMIT_REF', ''),
    ('VERCEL_GIT_COMMIT_REF', 'main'),
    ('VERCEL_GIT_COMMIT_REF', 'release/staging-phase6/'),
    ('VERCEL_ENV', 'production'),
    ('VERCEL_TARGET_ENV', 'production'),
])
def test_identity_mismatch_fails_closed(app, staging, monkeypatch, key, value):
    activate(app)
    if value is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, value)
    assert policy().mode == 'blocked'
    assert dispatch_one() == 'disabled'
    assert not staging


def test_production_identity_does_not_enable_staging_run(app, staging, monkeypatch):
    activate(app)
    from app.config_safety import PRODUCTION_PROJECT_ID
    monkeypatch.setenv('VERCEL_PROJECT_ID', PRODUCTION_PROJECT_ID)
    monkeypatch.setenv('VERCEL_ENV', 'production')
    monkeypatch.setenv('VERCEL_TARGET_ENV', 'production')
    assert policy().mode == 'blocked'
    assert dispatch_one() == 'disabled'
    assert not staging


def test_continuous_staging_mode_cannot_dispatch(app, staging):
    activate(app)
    app.config['STAGING_INVENTORY_EMAIL_TEST_ENABLED'] = False
    app.config['STAGING_INVENTORY_EMAIL_CONTINUOUS_ENABLED'] = True
    assert policy().mode == 'blocked'
    assert dispatch_one() == 'disabled'
    assert not staging


def test_expired_run_cannot_claim(app, staging):
    run = activate(app)
    run.expires_at = run.started_at - timedelta(seconds=1)
    # SQLite test model has no PG lifecycle trigger; make policy reject its invalid window.
    db.session.commit()
    assert policy().mode == 'blocked'
    assert dispatch_one() == 'disabled'


def test_retry_and_historical_unassociated_job_are_preserved(app, staging, monkeypatch):
    run = activate(app)
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    row = EmailOutbox.query.one()
    monkeypatch.setattr('app.email_service._send_email', Mock(side_effect=ConnectionError()))
    assert dispatch_one() == 'retry'
    db.session.refresh(row)
    assert row.status == 'retry' and row.attempt_count == 1
    # Retry is eligible only when due; after it succeeds, duplicate dispatch is idle.
    monkeypatch.setattr('app.email_service._send_email', lambda *a, **k: staging.append(a) or True)
    assert dispatch_one(now=row.next_attempt_at) == 'sent'
    assert dispatch_one() == 'idle'
    old = EmailOutbox(business_id=row.business_id, recipient_user_id=row.recipient_user_id,
        recipient_email=row.recipient_email, event_type='low_stock', event_key='historical-unassociated',
        subject='historical', payload=dict(row.payload), staging_test_run_id=None)
    db.session.add(old); db.session.commit()
    assert dispatch_one() == 'idle'
    assert old.status == 'pending' and old.attempt_count == 0


def test_preference_rechecked_before_dispatch(app, staging):
    activate(app)
    client, _, shops = setup(app)
    sale(client, product(client), 3)
    db.session.add(NotificationPreference(business_id=shops[0].id, low_stock_email=False)); db.session.commit()
    assert dispatch_one() == 'suppressed' and not staging


def test_browser_and_worker_share_blocked_policy(app, staging):
    activate(app)
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    app.config['STAGING_INVENTORY_EMAIL_TEST_ENABLED'] = False
    app.config['INVENTORY_EMAIL_DISPATCH_SECRET'] = 'test-only-' + 'x' * 40
    assert client.post('/notifications/email-dispatch').json == {'result': 'disabled'}
    response = client.post('/internal/inventory-emails/dispatch', headers={
        'Authorization': 'Bearer ' + app.config['INVENTORY_EMAIL_DISPATCH_SECRET']})
    assert response.status_code == 200 and response.json == {'result': 'disabled'}
    assert EmailOutbox.query.one().attempt_count == 0 and not staging


def test_staging_smtp_runs_with_authorization_transaction(app, staging, monkeypatch):
    activate(app)
    client, _, _ = setup(app)
    sale(client, product(client), 3)
    def transport(*args, **kwargs):
        assert db.session().in_transaction()
        staging.append(args)
        return True
    monkeypatch.setattr('app.email_service._send_email', transport)
    assert dispatch_one() == 'sent'


def test_production_smtp_runs_without_open_database_transaction(app, staging, monkeypatch):
    from app.config_safety import PRODUCTION_PROJECT_ID
    monkeypatch.setenv('VERCEL_PROJECT_ID', PRODUCTION_PROJECT_ID)
    monkeypatch.setenv('VERCEL_ENV', 'production')
    monkeypatch.setenv('VERCEL_TARGET_ENV', 'production')
    app.config.update(
        INVENTORY_EMAIL_BASE_URL='https://stockbridge.example',
        STAGING_INVENTORY_EMAIL_TEST_ENABLED=False,
        STAGING_INVENTORY_EMAIL_CONTINUOUS_ENABLED=False,
    )
    assert policy().mode == 'production'
    client, _, _ = setup(app)
    sale(client, product(client), 3)

    def transport(*args, **kwargs):
        assert not db.session().in_transaction()
        staging.append(args)
        return True

    monkeypatch.setattr('app.email_service._send_email', transport)
    assert dispatch_one() == 'sent'


def test_postgres_claim_and_guarded_update_compile(app, staging):
    activate(app)
    conditions = policy().conditions()
    for statement in (select(EmailOutbox).where(*conditions).with_for_update(skip_locked=True),
                      update(EmailOutbox).where(*conditions).values(status='failed')):
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert 'staging_test_run_associated_at' in sql
        assert 'lower(email_outbox.recipient_email)' in sql
        assert 'staging_email_test_runs' in sql
