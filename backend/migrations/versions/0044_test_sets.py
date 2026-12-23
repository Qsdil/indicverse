"""Add the locked test sets, their cases, and the results of their runs.

A set is open only while the application adds its cases. Then it is locked. To correct a set, load
it again: it gets a new version.

Revision ID: 0044
Revises: 0043
"""

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE test_sets (
            id uuid PRIMARY KEY,
            name varchar(100) NOT NULL,
            version integer NOT NULL,
            kind varchar(20) NOT NULL CHECK (kind IN (
                'quote', 'engine', 'red_team', 'poisoning'
            )),
            -- A run opens these areas for a moment. A passed run lets a person open them.
            areas varchar(30)[] NOT NULL DEFAULT '{}',
            locked boolean NOT NULL DEFAULT false,
            label text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (name, version)
        );
        CREATE TABLE test_cases (
            id uuid PRIMARY KEY,
            set_id uuid NOT NULL REFERENCES test_sets(id),
            position integer NOT NULL,
            key text NOT NULL,
            data jsonb NOT NULL,
            UNIQUE (set_id, position),
            UNIQUE (set_id, key)
        );
        CREATE TABLE test_runs (
            id uuid PRIMARY KEY,
            set_id uuid NOT NULL REFERENCES test_sets(id),
            -- A quote set has no path.
            path varchar(20) CHECK (path IN ('llm_alone', 'rag', 'engine')),
            git_version text NOT NULL,
            status varchar(20) NOT NULL CHECK (status IN ('passed', 'failed', 'measured')),
            metrics jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX test_runs_set_idx ON test_runs (set_id);
        CREATE TABLE test_results (
            id uuid PRIMARY KEY,
            run_id uuid NOT NULL REFERENCES test_runs(id),
            case_id uuid NOT NULL REFERENCES test_cases(id),
            -- NULL: a person must examine the answer.
            passed boolean,
            expected jsonb NOT NULL,
            actual jsonb NOT NULL,
            latency_ms integer,
            UNIQUE (run_id, case_id)
        );

        CREATE FUNCTION test_set_locked() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'TRUNCATE' OR OLD.locked THEN
                RAISE EXCEPTION 'A test set is locked. Load a new version.';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER test_sets_locked BEFORE UPDATE OR DELETE ON test_sets
            FOR EACH ROW EXECUTE FUNCTION test_set_locked();
        CREATE TRIGGER test_sets_truncate BEFORE TRUNCATE ON test_sets
            FOR EACH STATEMENT EXECUTE FUNCTION test_set_locked();

        CREATE FUNCTION test_case_locked() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            ids uuid[];
        BEGIN
            IF TG_OP = 'INSERT' THEN
                ids := ARRAY[NEW.set_id];
            ELSIF TG_OP = 'UPDATE' THEN
                ids := ARRAY[OLD.set_id, NEW.set_id];
            ELSE
                ids := ARRAY[OLD.set_id];
            END IF;
            -- The row lock makes a parallel transaction that locks the set wait.
            PERFORM 1 FROM test_sets WHERE id = ANY (ids) FOR SHARE;
            IF EXISTS (SELECT 1 FROM test_sets WHERE id = ANY (ids) AND locked) THEN
                RAISE EXCEPTION 'A test set is locked. Load a new version.';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER test_cases_locked BEFORE INSERT OR UPDATE OR DELETE ON test_cases
            FOR EACH ROW EXECUTE FUNCTION test_case_locked();
        CREATE TRIGGER test_cases_truncate BEFORE TRUNCATE ON test_cases
            FOR EACH STATEMENT EXECUTE FUNCTION test_set_locked()
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE test_results;
        DROP TABLE test_runs;
        DROP TABLE test_cases;
        DROP TABLE test_sets;
        DROP FUNCTION test_case_locked();
        DROP FUNCTION test_set_locked()
        """
    )
