"""Offline PostgreSQL-dialect tests; no database connection is opened."""
import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_mock_engine

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = ROOT / 'migrations' / 'versions' / '0024_staging_email_test_runs.py'
MIGRATION_0025_PATH = ROOT / 'migrations' / 'versions' / '0025_staging_email_run_allowlists.py'


def load_migration():
    spec = importlib.util.spec_from_file_location('migration_0024', MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_is_the_single_head_and_follows_snapshot_head():
    config = Config(str(ROOT / 'migrations' / 'alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'migrations'))
    migration = load_migration()
    assert migration.revision == '0024_staging_email_test_runs'
    assert migration.down_revision == '0023_customer_email_summaries'

    # The review package intentionally contains only the five changed files.
    # Verify the complete chain when the original predecessor is present.
    predecessor = ROOT / 'migrations' / 'versions' / '0023_customer_email_summaries.py'
    if not predecessor.exists():
        pytest.skip('Full migration-chain verification requires the original repository')
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == ['0026_staging_email_allowlist_jsonb_compare']


def test_upgrade_emits_registry_fk_and_immutability_triggers_without_connecting():
    statements = []
    engine = create_mock_engine(
        'postgresql://',
        lambda sql, *a, **kw: statements.append(str(sql.compile(dialect=engine.dialect))
                                                   if hasattr(sql, 'compile') else str(sql)),
    )
    connection = engine.connect()
    context = MigrationContext.configure(connection=connection)
    migration = load_migration()

    with Operations.context(context):
        migration.upgrade()

    sql = '\n'.join(statements)
    assert 'CREATE TABLE staging_email_test_runs' in sql
    assert 'TIMESTAMP WITH TIME ZONE' in sql
    assert 'ck_staging_email_test_run_id_format' in sql
    assert "INTERVAL '1 hour'" in sql
    assert 'staging_test_run_id' in sql
    assert 'ADD COLUMN staging_test_run_id VARCHAR(32)' in sql
    assert 'UPDATE email_outbox' not in sql
    assert 'ON DELETE RESTRICT' in sql
    assert 'trg_staging_email_test_runs_immutable' in sql
    assert 'trg_email_outbox_staging_test_run_immutable' in sql
    assert 'prevent_staging_email_test_run_mutation' in sql
    assert 'prevent_email_outbox_run_association_change' in sql
    assert 'BEFORE INSERT OR UPDATE OR DELETE ON staging_email_test_runs' in sql
    # INSERT must overwrite every caller-provided lifecycle timestamp.
    assert 'NEW.started_at := clock_timestamp()' in sql
    assert "NEW.expires_at := NEW.started_at + INTERVAL '1 hour'" in sql
    assert 'NEW.created_at := clock_timestamp()' in sql
    insert_branch = sql.split("IF TG_OP = 'INSERT' THEN", 1)[1].split("IF TG_OP = 'DELETE' THEN", 1)[0]
    assert insert_branch.index('NEW.started_at := clock_timestamp()') < insert_branch.index(
        "NEW.expires_at := NEW.started_at + INTERVAL '1 hour'"
    )
    assert 'NEW.revoked_at := clock_timestamp()' in sql
    assert 'clock_timestamp()' in sql
    assert 'CURRENT_TIMESTAMP' not in sql
    # The INSERT trigger unconditionally replaces caller-supplied start,
    # expiry and creation values; expiry is anchored to the generated start.
    assert insert_branch.count('NEW.started_at := clock_timestamp()') == 1
    assert insert_branch.count('NEW.created_at := clock_timestamp()') == 1
    assert insert_branch.count("NEW.expires_at := NEW.started_at + INTERVAL '1 hour'") == 1
    assert 'NEW.started_at IS DISTINCT FROM' not in insert_branch
    assert 'NEW.expires_at IS DISTINCT FROM' not in insert_branch
    assert 'NEW.created_at IS DISTINCT FROM' not in insert_branch
    # Revocation is a request, not a caller-selected timestamp.
    revocation_branch = sql.split(
        'IF OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL THEN', 1
    )[1].split('ELSIF OLD.revoked_at IS NOT NULL', 1)[0]
    assert 'NEW.revoked_at := clock_timestamp();' in revocation_branch
    assert 'NEW.revoked_at :=' not in revocation_branch.replace(
        'NEW.revoked_at := clock_timestamp();', ''
    )
    assert 'NEW.revoked_at IS DISTINCT FROM' not in revocation_branch
    assert 'OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL' in sql
    assert 'OLD.revoked_at IS NOT NULL' in sql
    assert 'NEW.staging_test_run_id IS DISTINCT FROM OLD.staging_test_run_id' in sql


def test_downgrade_refuses_to_destroy_durable_run_history():
    statements = []
    engine = create_mock_engine(
        'postgresql://',
        lambda sql, *a, **kw: statements.append(str(sql)),
    )
    connection = engine.connect()
    context = MigrationContext.configure(connection=connection)
    migration = load_migration()

    # Supply an offline PostgreSQL Alembic context. The migration must raise
    # before issuing any destructive SQL; no database connection is opened.
    with Operations.context(context):
        with pytest.raises(
            RuntimeError,
            match='durable Staging email test-run authorization history',
        ):
            migration.downgrade()

    assert statements == []


def test_0025_is_single_head_and_follows_0024():
    config = Config(str(ROOT / 'migrations' / 'alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'migrations'))
    spec = importlib.util.spec_from_file_location('migration_0025', MIGRATION_0025_PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == '0025_staging_email_run_allowlist'
    assert migration.down_revision == '0024_staging_email_test_runs'
    if (ROOT / 'migrations' / 'versions' / '0023_customer_email_summaries.py').exists():
        scripts = ScriptDirectory.from_config(config)
        follow_up = scripts.get_revision('0026_staging_email_allowlist_jsonb_compare')
        assert follow_up.down_revision == migration.revision
        assert scripts.get_heads() == ['0026_staging_email_allowlist_jsonb_compare']


def test_0025_adds_immutable_allowlist_and_database_association_timestamp():
    spec = importlib.util.spec_from_file_location('migration_0025_ddl', MIGRATION_0025_PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    statements = []
    engine = create_mock_engine('postgresql://', lambda sql, *a, **kw: statements.append(
        str(sql.compile(dialect=engine.dialect)) if hasattr(sql, 'compile') else str(sql)))
    connection = engine.connect()
    context = MigrationContext.configure(connection=connection)
    with Operations.context(context):
        migration.upgrade()
    sql = '\n'.join(statements)
    assert 'ADD COLUMN approved_recipients JSON' in sql
    assert 'ADD COLUMN staging_test_run_associated_at TIMESTAMP WITH TIME ZONE' in sql
    assert 'trg_staging_email_run_allowlist_immutable' in sql
    assert 'trg_email_outbox_staging_run_association' in sql
    assert 'clock_timestamp()' in sql
    assert 'jsonb_array_elements(' in sql
    assert "jsonb_typeof(item) IS DISTINCT FROM 'string'" in sql
    assert 'Approved Staging email recipients must be JSON strings' in sql
    allowlist_function = sql.split('CREATE FUNCTION guard_email_outbox_staging_run_association()', 1)[0]
    assert 'jsonb_array_elements_text' not in allowlist_function
    assert 'between 1 and 20' in sql.lower()
    assert 'immutable' in sql.lower()
    assert 'NEW.approved_recipients IS DISTINCT FROM OLD.approved_recipients' in sql
    assert 'FOR SHARE' in sql
    assert 'run_revoked IS NOT NULL' in sql
    assert 'checked_at < run_started' in sql and 'checked_at >= run_expires' in sql
    assert 'lower(recipient.value) = lower(NEW.recipient_email)' in sql
    assert 'NEW.staging_test_run_associated_at := checked_at' in sql
    assert 'UPDATE email_outbox' not in sql


def test_0025_postgres_downgrade_refuses_to_remove_authorization_history():
    spec = importlib.util.spec_from_file_location('migration_0025_down', MIGRATION_0025_PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    statements = []
    engine = create_mock_engine('postgresql://', lambda sql, *a, **kw: statements.append(str(sql)))
    connection = engine.connect()
    context = MigrationContext.configure(connection=connection)
    with Operations.context(context):
        with pytest.raises(RuntimeError, match='durable authorization history'):
            migration.downgrade()
    assert statements == []
