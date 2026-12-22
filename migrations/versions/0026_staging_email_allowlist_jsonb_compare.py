"""Fix JSON allowlist comparison in the immutable Staging run trigger."""
from alembic import op

revision = '0026_staging_email_allowlist_jsonb_compare'
down_revision = '0025_staging_email_run_allowlist'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute("""
        CREATE OR REPLACE FUNCTION validate_staging_email_run_allowlist()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE item jsonb; raw_item text; normalized text; seen text[] := ARRAY[]::text[];
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.approved_recipients::jsonb IS DISTINCT FROM OLD.approved_recipients::jsonb THEN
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


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        raise RuntimeError(
            '0026 is intentionally irreversible on PostgreSQL: restoring the prior '
            'function would reintroduce a broken allowlist immutability check. '
            'The authorization-history protections must remain enabled.'
        )
