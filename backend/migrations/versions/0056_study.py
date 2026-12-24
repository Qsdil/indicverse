"""Add the runs of the book study loop, and the results that a person examines.

The proposals are draft nodes and draft links. The study tables keep only where they come from.

Revision ID: 0056
Revises: 0055
"""

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE study_runs (
            id uuid PRIMARY KEY,
            edition_id uuid NOT NULL REFERENCES editions(id),
            chapter integer,
            status varchar(20) NOT NULL CHECK (status IN ('running', 'paused', 'done')),
            model text NOT NULL,
            prompt_version text NOT NULL,
            started_by uuid NOT NULL REFERENCES users(id),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX study_runs_active_idx ON study_runs (edition_id)
            WHERE status IN ('running', 'paused');

        CREATE TABLE study_sections (
            id uuid PRIMARY KEY,
            run_id uuid NOT NULL REFERENCES study_runs(id) ON DELETE CASCADE,
            position integer NOT NULL,
            pass_number integer NOT NULL,
            passage_item_ids uuid[] NOT NULL CHECK (cardinality(passage_item_ids) BETWEEN 1 AND 5),
            status varchar(20) NOT NULL CHECK (status IN ('queued', 'waiting', 'done', 'failed')),
            understanding jsonb NOT NULL,
            comment text,
            error varchar(50),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, position, pass_number)
        );
        CREATE INDEX study_sections_passages_idx ON study_sections USING gin (passage_item_ids);

        CREATE TABLE study_questions (
            id uuid PRIMARY KEY,
            section_id uuid NOT NULL REFERENCES study_sections(id) ON DELETE CASCADE,
            position integer NOT NULL,
            kind varchar(20) NOT NULL,
            question text NOT NULL,
            answer text NOT NULL,
            label varchar(20) NOT NULL
                CHECK (label IN ('PAGE', 'APPROVED', 'RECALLED', 'UNKNOWN')),
            source_item_ids uuid[] NOT NULL,
            status varchar(20) NOT NULL
                CHECK (status IN ('open', 'approved', 'corrected', 'rejected')),
            correction text,
            decided_by uuid REFERENCES users(id),
            CHECK (label NOT IN ('PAGE', 'APPROVED') OR cardinality(source_item_ids) > 0),
            CHECK ((status = 'corrected') = (correction IS NOT NULL))
        );
        CREATE INDEX study_questions_section_idx ON study_questions (section_id);

        CREATE TABLE study_proposals (
            id uuid PRIMARY KEY,
            section_id uuid NOT NULL REFERENCES study_sections(id) ON DELETE CASCADE,
            kind varchar(20) NOT NULL CHECK (kind IN ('claim', 'rule', 'procedure')),
            node_item_id uuid NOT NULL,
            node_version integer NOT NULL,
            evidence_hash varchar(64) NOT NULL,
            doubts jsonb NOT NULL
        );
        CREATE INDEX study_proposals_section_idx ON study_proposals (section_id);
        CREATE INDEX study_proposals_node_idx ON study_proposals (node_item_id);
        CREATE INDEX study_proposals_hash_idx ON study_proposals (evidence_hash);

        CREATE TABLE study_links (
            id uuid PRIMARY KEY,
            section_id uuid NOT NULL REFERENCES study_sections(id) ON DELETE CASCADE,
            kind varchar(20) NOT NULL CHECK (kind IN ('link', 'same_item')),
            from_item_id uuid,
            from_passage_id uuid NOT NULL,
            to_item_id uuid NOT NULL,
            to_passage_id uuid,
            type varchar(20) CHECK (type IN (
                'supports', 'contradicts', 'exception_to', 'comments_on', 'variant_of',
                'bridges_to'
            )),
            reason text NOT NULL,
            words_from text NOT NULL,
            words_to text NOT NULL,
            school_from text NOT NULL,
            school_to text NOT NULL,
            model text NOT NULL,
            models_agree integer NOT NULL,
            evidence_hash varchar(64) NOT NULL,
            status varchar(20) NOT NULL
                CHECK (status IN ('open', 'proposed', 'accepted', 'rejected', 'replaced')),
            link_item_id uuid,
            decided_by uuid REFERENCES users(id),
            CHECK (link_item_id IS NULL OR type IS NOT NULL),
            CHECK (kind = 'same_item' OR (from_item_id IS NOT NULL AND to_passage_id IS NOT NULL))
        );
        CREATE INDEX study_links_section_idx ON study_links (section_id);
        CREATE INDEX study_links_hash_idx ON study_links (evidence_hash)
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TABLE study_links, study_proposals, study_questions, study_sections, study_runs"
    )
