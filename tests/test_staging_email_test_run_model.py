"""Metadata-only tests for the durable Staging email test-run registry."""
import pytest

pytest.importorskip('flask')
pytest.importorskip('flask_sqlalchemy')

from app.models import EmailOutbox, StagingEmailTestRun


def test_registry_has_immutable_lifecycle_fields_and_utc_timestamp_types():
    table = StagingEmailTestRun.__table__

    assert set(table.columns.keys()) == {
        'run_id', 'started_at', 'expires_at', 'revoked_at', 'created_at', 'approved_recipients',
    }
    assert table.c.run_id.primary_key
    assert table.c.run_id.type.length == 32
    assert table.c.started_at.nullable is False
    assert table.c.expires_at.nullable is False
    assert table.c.revoked_at.nullable is True
    assert table.c.created_at.nullable is False
    assert table.c.approved_recipients.nullable is False
    for name in ('started_at', 'expires_at', 'revoked_at', 'created_at'):
        assert table.c[name].type.timezone is True


def test_registry_constraints_cover_run_format_and_exact_one_hour_window():
    constraints = {constraint.name: str(getattr(constraint, 'sqltext', ''))
                   for constraint in StagingEmailTestRun.__table__.constraints}

    assert 'ck_staging_email_test_run_id_format' in constraints
    assert "^[0-9a-f]{32}$" in constraints['ck_staging_email_test_run_id_format']
    assert 'ck_staging_email_test_run_one_hour_window' in constraints
    assert "INTERVAL '1 hour'" in constraints['ck_staging_email_test_run_one_hour_window']


def test_outbox_run_association_is_nullable_and_restricts_registry_deletion():
    column = EmailOutbox.__table__.c.staging_test_run_id
    foreign_key = next(iter(column.foreign_keys))

    assert column.nullable is True
    assert EmailOutbox.__table__.c.staging_test_run_associated_at.nullable is True
    assert EmailOutbox.__table__.c.staging_test_run_associated_at.type.timezone is True
    assert foreign_key.target_fullname == 'staging_email_test_runs.run_id'
    assert foreign_key.ondelete == 'RESTRICT'
    assert any(index.name == 'ix_email_outbox_staging_test_run'
               for index in EmailOutbox.__table__.indexes)


def test_registry_and_outbox_relationships_are_linked_without_delete_cascade():
    registry_relationship = StagingEmailTestRun.outbox_records.property
    outbox_relationship = EmailOutbox.staging_test_run.property

    assert registry_relationship.back_populates == 'staging_test_run'
    assert registry_relationship.passive_deletes == 'all'
    assert outbox_relationship.back_populates == 'outbox_records'
