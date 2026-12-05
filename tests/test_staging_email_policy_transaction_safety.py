import pytest
from sqlalchemy.orm import Session

pytest.importorskip('flask')
pytest.importorskip('flask_sqlalchemy')

from app import db
from app.models import User
from app.notifications.staging_email_policy import METADATA, ORIGIN, policy
from app.notifications.staging_email_runs import register_test_run
from tests.test_multi_business import app


@pytest.fixture
def active_run(app, monkeypatch):
    for key, value in METADATA.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv('VERCEL_GIT_COMMIT_REF', 'release/staging-phase6')

    app.config.update(
        STAGING_INVENTORY_EMAIL_TEST_ENABLED=True,
        INVENTORY_EMAIL_BASE_URL=ORIGIN,
    )
    run = register_test_run(['multi@example.invalid'])
    app.config['STAGING_INVENTORY_EMAIL_TEST_RUN_ID'] = run.run_id
    return run


def test_policy_lookup_failure_preserves_unrelated_pending_change(
    app, active_run, monkeypatch
):
    user = User(
        full_name='Before',
        email='transaction-safety@example.invalid',
        password_hash='test-only-hash',
    )
    db.session.add(user)
    db.session.commit()

    user.full_name = 'Pending change'

    original_execute = Session.execute

    def fail_registry_lookup(self, statement, *args, **kwargs):
        if 'staging_email_test_runs' in str(statement):
            raise RuntimeError('synthetic registry lookup failure')
        return original_execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, 'execute', fail_registry_lookup)

    selected = policy()

    assert selected.mode == 'blocked'
    assert db.session.is_active

    db.session.expire(user, ['full_name'])
    assert user.full_name == 'Pending change'