"""Dependency-free structural checks for the registry ORM declarations."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_SOURCE = ROOT / 'app' / 'models.py'


def class_source(class_name):
    tree = ast.parse(MODEL_SOURCE.read_text())
    node = next(
        item for item in tree.body
        if isinstance(item, ast.ClassDef) and item.name == class_name
    )
    return ast.unparse(node)


def test_registry_model_declares_durable_utc_lifecycle_fields():
    source = class_source('StagingEmailTestRun')
    assert "__tablename__ = 'staging_email_test_runs'" in source
    assert 'run_id = db.Column(db.String(32), primary_key=True)' in source
    assert 'db.DateTime(timezone=True)' in source
    assert 'started_at' in source and 'expires_at' in source and 'revoked_at' in source
    assert 'server_default=db.func.clock_timestamp()' not in source
    assert 'db.DateTime(timezone=True)' in source
    assert "INTERVAL '1 hour'" in source
    assert "^[0-9a-f]{32}$" in source
    assert "passive_deletes='all'" in source
    assert 'approved_recipients' in source


def test_outbox_model_declares_nullable_restrictive_run_association():
    source = class_source('EmailOutbox')
    assert 'staging_test_run_id' in source
    assert "db.ForeignKey('staging_email_test_runs.run_id', ondelete='RESTRICT')" in source
    assert 'nullable=True' in source
    assert "ix_email_outbox_staging_test_run" in source
    assert 'staging_test_run_associated_at' in source
