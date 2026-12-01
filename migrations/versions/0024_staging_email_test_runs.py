"""Add durable, immutable Staging email test-run authorization records.

PostgreSQL enforces the registry invariants with constraints and triggers.
SQLite migration support is retained for the repository's schema-regression
tests; it does not emulate PostgreSQL trigger enforcement.
"""
from alembic import op
import sqlalchemy as sa

revision = '0024_staging_email_test_runs'
down_revision = '0023_customer_email_summaries'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    is_postgresql = bind.dialect.name == 'postgresql'
    is_sqlite = bind.dialect.name == 'sqlite'

    registry_constraints = [
        sa.PrimaryKeyConstraint('run_id', name='pk_staging_email_test_runs'),
    ]
    if is_postgresql:
        registry_constraints.extend([
            sa.CheckConstraint(
                "run_id ~ '^[0-9a-f]{32}$'",
                name='ck_staging_email_test_run_id_format',
            ),
            sa.CheckConstraint(
                "expires_at = started_at + INTERVAL '1 hour'",
                name='ck_staging_email_test_run_one_hour_window',
            ),
        ])

    op.create_table(
        'staging_email_test_runs',
        sa.Column('run_id', sa.String(length=32), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        # PostgreSQL's INSERT trigger supplies this value from clock_timestamp().
        # No server default is declared so SQLite schema tests remain portable.
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        *registry_constraints,
    )
    op.create_index(
        'ix_staging_email_test_runs_expiry',
        'staging_email_test_runs', ['expires_at'],
    )

    # Existing outbox rows remain NULL; no backfill or default is introduced.
    outbox_column = sa.Column(
        'staging_test_run_id', sa.String(length=32), nullable=True,
    )
    if is_sqlite:
        # SQLite cannot ALTER TABLE to add a standalone FK constraint.
        with op.batch_alter_table('email_outbox', recreate='always') as batch:
            batch.add_column(outbox_column)
            batch.create_foreign_key(
                'fk_email_outbox_staging_test_run',
                'staging_email_test_runs',
                ['staging_test_run_id'], ['run_id'], ondelete='RESTRICT',
            )
    else:
        op.add_column('email_outbox', outbox_column)
        op.create_foreign_key(
            'fk_email_outbox_staging_test_run',
            'email_outbox', 'staging_email_test_runs',
            ['staging_test_run_id'], ['run_id'], ondelete='RESTRICT',
        )
    op.create_index(
        'ix_email_outbox_staging_test_run',
        'email_outbox', ['staging_test_run_id'],
    )

    if not is_postgresql:
        return

    # The database triggers below are PostgreSQL-specific and are deliberately
    # not emulated by SQLite migration-only tests.
    op.execute("""
        CREATE FUNCTION prevent_staging_email_test_run_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.revoked_at IS NOT NULL THEN
                    RAISE EXCEPTION 'A Staging email test run cannot be registered already revoked';
                END IF;
                NEW.started_at := clock_timestamp();
                NEW.expires_at := NEW.started_at + INTERVAL '1 hour';
                NEW.created_at := clock_timestamp();
                IF NEW.run_id !~ '^[0-9a-f]{32}$' THEN
                    RAISE EXCEPTION 'Staging email test-run ID must be 32 lowercase hexadecimal characters';
                END IF;
                RETURN NEW;
            END IF;

            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Staging email test-run history cannot be deleted';
            END IF;

            IF NEW.run_id IS DISTINCT FROM OLD.run_id
               OR NEW.started_at IS DISTINCT FROM OLD.started_at
               OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Staging email test-run identity and timestamps are immutable';
            END IF;

            IF OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL THEN
                NEW.revoked_at := clock_timestamp();
            ELSIF OLD.revoked_at IS NOT NULL
                  AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
                RAISE EXCEPTION 'Staging email test-run revocation is permanent';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER trg_staging_email_test_runs_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON staging_email_test_runs
        FOR EACH ROW EXECUTE FUNCTION prevent_staging_email_test_run_mutation();
    """)
    op.execute("""
        CREATE FUNCTION prevent_email_outbox_run_association_change()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.staging_test_run_id IS DISTINCT FROM OLD.staging_test_run_id THEN
                RAISE EXCEPTION 'Email outbox Staging test-run association is immutable';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER trg_email_outbox_staging_test_run_immutable
        BEFORE UPDATE OF staging_test_run_id ON email_outbox
        FOR EACH ROW EXECUTE FUNCTION prevent_email_outbox_run_association_change();
    """)


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        raise RuntimeError(
            '0024 is intentionally irreversible on PostgreSQL: dropping it '
            'would destroy durable Staging email test-run authorization history. '
            'Use an explicit, separately reviewed archival procedure if removal is required.'
        )

    # SQLite is used only for disposable migration regression databases.
    op.drop_index('ix_email_outbox_staging_test_run', table_name='email_outbox')
    with op.batch_alter_table('email_outbox', recreate='always') as batch:
        batch.drop_constraint(
            'fk_email_outbox_staging_test_run', type_='foreignkey',
        )
        batch.drop_column('staging_test_run_id')
    op.drop_index(
        'ix_staging_email_test_runs_expiry',
        table_name='staging_email_test_runs',
    )
    op.drop_table('staging_email_test_runs')
