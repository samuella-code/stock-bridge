"""Dependency-free guards against reintroducing configuration/payload authorization."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY = (ROOT / 'app/notifications/staging_email_policy.py').read_text()
RUNS = (ROOT / 'app/notifications/staging_email_runs.py').read_text()
OUTBOX = (ROOT / 'app/notifications/email_outbox.py').read_text()
MIGRATION = (ROOT / 'migrations/versions/0025_staging_email_run_allowlists.py').read_text()


def test_policy_uses_durable_registry_and_association_not_payload_markers():
    assert 'StagingEmailTestRun' in POLICY
    assert 'staging_test_run_id' in POLICY
    assert 'staging_test_run_associated_at' in POLICY
    assert 'approved_recipients' in POLICY
    assert 'populate_existing=True' in POLICY
    assert "payload.get('_staging_test_run')" not in POLICY
    assert 'COHORT_KEY' not in POLICY
    assert 'STAGING_INVENTORY_EMAIL_TEST_RECIPIENTS' not in POLICY
    assert 'STAGING_INVENTORY_EMAIL_TEST_STARTED_AT' not in POLICY


def test_registration_generates_random_id_and_validates_explicit_recipient_input():
    assert 'secrets.token_hex(16)' in RUNS
    assert 'normalize_recipients(recipients)' in RUNS
    assert 'STAGING_INVENTORY_EMAIL_TEST_ENABLED' in RUNS
    assert 'STAGING_INVENTORY_EMAIL_TEST_RECIPIENTS' not in RUNS


def test_dispatch_rechecks_policy_against_the_outbox_record():
    assert 'current_policy.permits_job(recipient, row)' in OUTBOX
    assert 'created_at = row.created_at' not in OUTBOX


def test_migration_enforces_immutable_allowlist_and_db_generated_association_time():
    assert 'trg_staging_email_run_allowlist_immutable' in MIGRATION
    assert 'trg_email_outbox_staging_run_association' in MIGRATION
    assert 'NEW.staging_test_run_associated_at := checked_at' in MIGRATION
    assert 'clock_timestamp()' in MIGRATION
    assert 'jsonb_array_elements_text' in MIGRATION
    assert 'UPDATE email_outbox' not in MIGRATION
