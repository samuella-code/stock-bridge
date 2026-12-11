"""Bind immutable recipient allowlists and DB-timestamped outbox associations to runs."""
from alembic import op
import sqlalchemy as sa

revision = '0025_staging_email_run_allowlists'
down_revision = '0024_staging_email_test_runs'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    is_postgresql = bind.dialect.name == 'postgresql'
    op.add_column(
        'staging_email_test_runs',
        sa.Column('approved_recipients', sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        'email_outbox',
        sa.Column('staging_test_run_associated_at', sa.DateTime(timezone=True), nullable=True),
    )
    if not is_postgresql:
        return

    op.execute("""
        CREATE FUNCTION validate_staging_email_run_allowlist()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE item jsonb; raw_item text; normalized text; seen text[] := ARRAY[]::text[];
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.approved_recipients IS DISTINCT FROM OLD.approved_recipients THEN
                    RAISE EXCEPTION 'Staging email test-run recipient allowlist is immutable';
                END IF;
                RETURN NEW;
            END IF;
            IF jsonb_typeof(NEW.approved_recipients::jsonb) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Approved recipients must be a JSON array';
            END IF;
            IF jsonb_array_length(NEW.approved_recipients::jsonb) < 1
               OR jsonb_array_length(NEW.approved_recipients::jsonb) > 20 THEN
                RAISE EXCEPTION 'A Staging email test run requires between 1 and 20 approved recipients';
            END IF;
            FOR item IN SELECT value FROM jsonb_array_elements(NEW.approved_recipients::jsonb) AS elements(value) LOOP
                IF jsonb_typeof(item) IS DISTINCT FROM 'string' THEN
                    RAISE EXCEPTION 'Approved Staging email recipients must be JSON strings';
                END IF;
                raw_item := item #>> '{}';
                normalized := lower(btrim(raw_item));
                IF length(normalized) > 180 OR normalized !~ '^[a-z0-9][a-z0-9.!#$%&''*+/=?^_`{|}~-]*@([a-z0-9]([a-z0-9-]*[a-z0-9])?[.])+[a-z]{2,63}$' THEN
                    RAISE EXCEPTION 'Invalid approved Staging email recipient';
                END IF;
                IF normalized <> raw_item OR normalized = ANY(seen) THEN
                    RAISE EXCEPTION 'Approved recipients must be normalized and unique';
                END IF;
                seen := array_append(seen, normalized);
            END LOOP;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER trg_staging_email_run_allowlist_immutable
        BEFORE INSERT OR UPDATE OF approved_recipients ON staging_email_test_runs
        FOR EACH ROW EXECUTE FUNCTION validate_staging_email_run_allowlist();
    """)
    op.execute("""
        CREATE FUNCTION guard_email_outbox_staging_run_association()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE run_started timestamptz; run_expires timestamptz;
                run_revoked timestamptz; run_recipients jsonb; checked_at timestamptz;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.staging_test_run_id IS DISTINCT FROM OLD.staging_test_run_id
                   OR NEW.staging_test_run_associated_at IS DISTINCT FROM OLD.staging_test_run_associated_at THEN
                    RAISE EXCEPTION 'Email outbox Staging run association is immutable';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.staging_test_run_id IS NULL THEN
                IF NEW.staging_test_run_associated_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Association timestamp requires a Staging test-run ID';
                END IF;
                RETURN NEW;
            END IF;
            SELECT started_at, expires_at, revoked_at, approved_recipients::jsonb
              INTO run_started, run_expires, run_revoked, run_recipients
              FROM staging_email_test_runs
             WHERE run_id = NEW.staging_test_run_id
             FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Unknown Staging email test run';
            END IF;
            checked_at := clock_timestamp();
            IF run_revoked IS NOT NULL OR checked_at < run_started OR checked_at >= run_expires THEN
                RAISE EXCEPTION 'Staging email test run is not active';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM jsonb_array_elements_text(run_recipients) AS recipient(value)
                 WHERE lower(recipient.value) = lower(NEW.recipient_email)
            ) THEN
                RAISE EXCEPTION 'Recipient is not approved for this Staging email test run';
            END IF;
            NEW.staging_test_run_associated_at := checked_at;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER trg_email_outbox_staging_run_association
        BEFORE INSERT OR UPDATE ON email_outbox
        FOR EACH ROW EXECUTE FUNCTION guard_email_outbox_staging_run_association();
    """)


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        raise RuntimeError(
            '0025 is intentionally irreversible on PostgreSQL because removing '
            'run allowlists and association timestamps would weaken durable authorization history.'
        )
    op.drop_column('email_outbox', 'staging_test_run_associated_at')
    op.drop_column('staging_email_test_runs', 'approved_recipients')
