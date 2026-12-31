"""Live PostgreSQL tests for migrations 0024/0025 in a disposable schema.

This suite is deliberately separate from the broader existing-service harness.
It accepts only the exact local database and role provisioned for this review,
checks server/role/database identity before any DDL, and creates/drops only a
uniquely named schema. It never drops or recreates a database.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_DATABASE = "stockbridge_test_phase6_step2"
EXPECTED_ROLE = "stockbridge_test_runner"
EXPECTED_HOST = "127.0.0.1"
EXPECTED_PORT = 5432
REQUIRED_ACK = "phase6-step2-local-schema-only"
RUN_ID = re.compile(r"^[0-9a-f]{32}$")


def _migration(filename: str, module_name: str):
    path = ROOT / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load migration {filename}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assert_safe_target(connection, raw_url: str) -> None:
    url = make_url(raw_url)
    if (
        url.drivername != "postgresql+psycopg"
        or url.host != EXPECTED_HOST
        or url.port != EXPECTED_PORT
        or url.database != EXPECTED_DATABASE
        or url.username != EXPECTED_ROLE
        or not url.password
        or url.query
    ):
        pytest.fail("Refusing PostgreSQL tests: connection URL is not the exact approved local target.")

    forbidden_env = {
        "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGSERVICE", "PGSERVICEFILE",
        "PGOPTIONS", "PGSSLMODE", "PGTARGETSESSIONATTRS", "PGCHANNELBINDING",
    }
    if any(os.environ.get(key) for key in forbidden_env):
        pytest.fail("Refusing PostgreSQL tests: libpq environment overrides are present.")
    if any(os.environ.get(key) for key in ("VERCEL", "VERCEL_ENV", "VERCEL_PROJECT_ID")):
        pytest.fail("Refusing PostgreSQL tests in a Vercel environment.")

    row = connection.execute(text("""
        SELECT current_database(), current_user, host(inet_server_addr())::text,
               inet_server_port(), r.rolsuper, r.rolcreatedb, r.rolcreaterole,
               r.rolreplication, r.rolbypassrls, pg_get_userbyid(d.datdba),
               (SELECT array_agg(n.nspname ORDER BY n.nspname)
                  FROM pg_namespace n
                 WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'),
               (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f'))
          FROM pg_roles r
          JOIN pg_database d ON d.datname=current_database()
         WHERE r.rolname=current_user
    """)).one()
    expected = (EXPECTED_DATABASE, EXPECTED_ROLE, EXPECTED_HOST, EXPECTED_PORT)
    if tuple(row[:4]) != expected:
        pytest.fail("Refusing PostgreSQL tests: connected server/database identity does not match.")
    if any(row[index] for index in range(4, 9)):
        pytest.fail("Refusing PostgreSQL tests: test role has elevated privileges.")
    if row[9] != EXPECTED_ROLE:
        pytest.fail("Refusing PostgreSQL tests: dedicated role does not own the test database.")
    if row[10] != ["public"] or row[11] != 0:
        pytest.fail("Refusing PostgreSQL tests: test database is not empty apart from its public schema.")


@pytest.fixture
def pg_schema():
    raw_url = os.environ.get("STOCKBRIDGE_TEST_POSTGRES_URL", "")
    if not raw_url:
        pytest.skip("Set STOCKBRIDGE_TEST_POSTGRES_URL to the dedicated local test database.")
    if os.environ.get("STOCKBRIDGE_TEST_POSTGRES_ACK") != REQUIRED_ACK:
        pytest.fail("Refusing PostgreSQL tests: explicit local-schema-only acknowledgement is required.")
    run_token = os.environ.get("STOCKBRIDGE_TEST_POSTGRES_RUN_ID", "")
    if not re.fullmatch(r"[a-f0-9]{16}", run_token):
        pytest.fail("Refusing PostgreSQL tests: a 16-character lowercase hexadecimal run ID is required.")
    try:
        url = make_url(raw_url)
    except Exception:
        pytest.fail("Refusing PostgreSQL tests: invalid test connection URL.")
    engine = create_engine(url, pool_pre_ping=True)
    connection = engine.connect()
    schema = "step2_test_" + run_token + "_" + uuid.uuid4().hex[:8]
    quoted_schema = '"' + schema + '"'
    created = False
    try:
        _assert_safe_target(connection, raw_url)
        connection.execute(text(f"CREATE SCHEMA {quoted_schema}"))
        connection.commit()
        created = True
        connection.exec_driver_sql(f"SET search_path TO {quoted_schema}, public")
        connection.execute(text("""
            CREATE TABLE email_outbox (
                id integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                recipient_email varchar(320) NOT NULL
            )
        """))
        # Simulate an existing historical row before either migration runs.
        connection.execute(text("INSERT INTO email_outbox (recipient_email) VALUES ('legacy@example.com')"))
        connection.commit()

        context = MigrationContext.configure(connection=connection)
        migration_0024 = _migration("0024_staging_email_test_runs.py", "step2_migration_0024")
        migration_0025 = _migration("0025_staging_email_run_allowlists.py", "step2_migration_0025")
        migration_0026 = _migration("0026_staging_email_allowlist_jsonb_compare.py", "step2_migration_0026")
        with Operations.context(context):
            migration_0024.upgrade()
            migration_0025.upgrade()
            migration_0026.upgrade()
        connection.commit()
        yield connection
    finally:
        try:
            connection.rollback()
            if created:
                connection.exec_driver_sql("SET search_path TO public")
                connection.execute(text(f"DROP SCHEMA IF EXISTS {quoted_schema} CASCADE"))
                connection.commit()
        finally:
            connection.close()
            engine.dispose()


def _run(connection, run_id: str, recipients) -> None:
    connection.execute(text("""
        INSERT INTO staging_email_test_runs
            (run_id, started_at, expires_at, created_at, approved_recipients)
        VALUES (:run_id, clock_timestamp(), clock_timestamp() + interval '1 hour',
                clock_timestamp(), CAST(:recipients AS json))
    """), {"run_id": run_id, "recipients": json.dumps(recipients)})


def _expect_rejected(connection, statement: str, parameters: dict, expected_sqlstate: str | None = None) -> None:
    with pytest.raises(DBAPIError) as error:
        with connection.begin_nested():
            connection.execute(text(statement), parameters)
    sqlstate = getattr(error.value.orig, "sqlstate", None) or getattr(error.value.orig, "pgcode", None)
    assert sqlstate in {"P0001", "23502", "23503", "23505", "23514"}
    if expected_sqlstate is not None:
        assert sqlstate == expected_sqlstate


def _insert_outbox(connection, recipient: str, run_id: str | None):
    return connection.execute(text("""
        INSERT INTO email_outbox (recipient_email, staging_test_run_id)
        VALUES (:recipient, :run_id)
        RETURNING id, staging_test_run_associated_at
    """), {"recipient": recipient, "run_id": run_id}).one()


def test_historical_rows_remain_unassociated_and_timestamp_null(pg_schema):
    row = pg_schema.execute(text("""
        SELECT staging_test_run_id, staging_test_run_associated_at
          FROM email_outbox WHERE recipient_email='legacy@example.com'
    """)).one()
    assert row == (None, None)


def test_one_and_twenty_normalized_recipients_are_accepted(pg_schema):
    _run(pg_schema, uuid.uuid4().hex, ["one@example.com"])
    _run(pg_schema, uuid.uuid4().hex, [f"person{i}@example.com" for i in range(20)])


@pytest.mark.parametrize("recipients", [
    [],
    [f"person{i}@example.com" for i in range(21)],
    [None],
    ["one@example.com", None],
    [True],
    [7],
    [{}],
    [["nested@example.com"]],
    ["not-an-email"],
    ["UPPER@example.com"],
    [" one@example.com"],
    ["one@example.com", "one@example.com"],
])
def test_invalid_allowlists_are_rejected(pg_schema, recipients):
    _expect_rejected(pg_schema, """
        INSERT INTO staging_email_test_runs
            (run_id, started_at, expires_at, created_at, approved_recipients)
        VALUES (:run_id, clock_timestamp(), clock_timestamp() + interval '1 hour',
                clock_timestamp(), CAST(:recipients AS json))
    """, {"run_id": uuid.uuid4().hex, "recipients": json.dumps(recipients)})


@pytest.mark.parametrize("json_value", ["null", "{}", '"one@example.com"', "true", "7"])
def test_non_array_json_roots_are_rejected(pg_schema, json_value):
    _expect_rejected(pg_schema, """
        INSERT INTO staging_email_test_runs
            (run_id, started_at, expires_at, created_at, approved_recipients)
        VALUES (:run_id, clock_timestamp(), clock_timestamp() + interval '1 hour',
                clock_timestamp(), CAST(:recipients AS json))
    """, {"run_id": uuid.uuid4().hex, "recipients": json_value})


def test_allowlist_is_immutable(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    _expect_rejected(pg_schema, """
        UPDATE staging_email_test_runs
           SET approved_recipients=CAST(:recipients AS json)
         WHERE run_id=:run_id
    """, {"run_id": run_id, "recipients": '["two@example.com"]'}, expected_sqlstate="P0001")


def test_staging_run_cannot_be_deleted(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    _expect_rejected(pg_schema, "DELETE FROM staging_email_test_runs WHERE run_id=:run_id",
                     {"run_id": run_id})


@pytest.mark.parametrize("field", ["run_id", "started_at", "expires_at", "created_at"])
def test_staging_run_lifecycle_fields_are_immutable(pg_schema, field):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    values = {
        "run_id": ":replacement_run_id",
        "started_at": "clock_timestamp() + interval '1 second'",
        "expires_at": "clock_timestamp() + interval '2 hours'",
        "created_at": "clock_timestamp() + interval '1 second'",
    }
    parameters = {"run_id": run_id}
    if field == "run_id":
        parameters["replacement_run_id"] = uuid.uuid4().hex
    _expect_rejected(
        pg_schema,
        f"UPDATE staging_email_test_runs SET {field}={values[field]} WHERE run_id=:run_id",
        parameters,
    )


def test_revocation_cannot_be_changed_after_revoking(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    pg_schema.execute(text(
        "UPDATE staging_email_test_runs SET revoked_at=clock_timestamp() WHERE run_id=:run_id"
    ), {"run_id": run_id})
    _expect_rejected(pg_schema, """
        UPDATE staging_email_test_runs SET revoked_at=NULL WHERE run_id=:run_id
    """, {"run_id": run_id})


def test_expired_run_cannot_be_associated_with_outbox(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    # The insert trigger supplies fresh lifecycle timestamps and lifecycle
    # fields are otherwise immutable. Age only this disposable fixture row;
    # keep the actual 0025 outbox association trigger enabled for the assertion.
    trigger_change = pg_schema.begin_nested()
    try:
        pg_schema.execute(text(
            "ALTER TABLE staging_email_test_runs DISABLE TRIGGER trg_staging_email_test_runs_immutable"
        ))
        pg_schema.execute(text("""
            UPDATE staging_email_test_runs
               SET started_at=statement_timestamp() - interval '2 hours',
                   expires_at=statement_timestamp() - interval '1 hour'
             WHERE run_id=:run_id
        """), {"run_id": run_id})
        pg_schema.execute(text(
            "ALTER TABLE staging_email_test_runs ENABLE TRIGGER trg_staging_email_test_runs_immutable"
        ))
        trigger_change.commit()
    except Exception:
        if trigger_change.is_active:
            trigger_change.rollback()
        raise
    _expect_rejected(pg_schema, """
        INSERT INTO email_outbox (recipient_email, staging_test_run_id)
        VALUES ('one@example.com', :run_id)
    """, {"run_id": run_id})


def test_valid_association_gets_database_timestamp_and_is_immutable(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    row = _insert_outbox(pg_schema, "one@example.com", run_id)
    assert row.staging_test_run_associated_at is not None
    _expect_rejected(pg_schema, """
        UPDATE email_outbox SET staging_test_run_id=NULL WHERE id=:id
    """, {"id": row.id})


def test_unapproved_unknown_and_revoked_run_associations_are_rejected(pg_schema):
    run_id = uuid.uuid4().hex
    _run(pg_schema, run_id, ["one@example.com"])
    _expect_rejected(pg_schema, """
        INSERT INTO email_outbox (recipient_email, staging_test_run_id)
        VALUES ('other@example.com', :run_id)
    """, {"run_id": run_id})
    _expect_rejected(pg_schema, """
        INSERT INTO email_outbox (recipient_email, staging_test_run_id)
        VALUES ('one@example.com', :run_id)
    """, {"run_id": uuid.uuid4().hex})
    pg_schema.execute(text("UPDATE staging_email_test_runs SET revoked_at=clock_timestamp() WHERE run_id=:id"), {"id": run_id})
    _expect_rejected(pg_schema, """
        INSERT INTO email_outbox (recipient_email, staging_test_run_id)
        VALUES ('one@example.com', :run_id)
    """, {"run_id": run_id})


def test_unassociated_outbox_insert_keeps_association_timestamp_null(pg_schema):
    row = _insert_outbox(pg_schema, "ordinary@example.com", None)
    assert row.staging_test_run_associated_at is None


def test_timestamp_cannot_be_supplied_without_run_association(pg_schema):
    _expect_rejected(pg_schema, """
        INSERT INTO email_outbox (recipient_email, staging_test_run_associated_at)
        VALUES ('ordinary@example.com', clock_timestamp())
    """, {})
