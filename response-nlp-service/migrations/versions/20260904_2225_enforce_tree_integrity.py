"""enforce tree integrity

Revision ID: ad583c38b435
Revises: 3bbd6f9fdcd8
Create Date: 2026-09-04 22:25:26.574907
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'ad583c38b435'
down_revision: Union[str, None] = '3bbd6f9fdcd8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # TREE INTEGRITY: a generation belongs to its parent's session.
    # ------------------------------------------------------------------
    # Two invariants the column CHECKs cannot express, because both depend on
    # another row:
    #
    #   1. session_id must match the parent's. Without this a child can claim a
    #      different session than its parent, silently splitting one
    #      exploration tree across two sessions — the recursive CTEs that walk
    #      the tree by session_id then return a partial tree, with no error
    #      anywhere.
    #
    #   2. depth must be parent.depth + 1. A client-supplied depth is a
    #      denormalised copy of a fact the tree already knows, and any value it
    #      sends can disagree with reality.
    #
    # depth is DERIVED for children rather than validated, because it is not
    # client data — it is a property of the tree. Roots are left alone so the
    # existing ck_generations_root_iff_depth_zero CHECK still rejects a root
    # claiming a non-zero depth.
    #
    # FOR KEY SHARE on the parent: without it a concurrent DELETE of the parent
    # between this read and the insert would leave a child pointing at a row
    # that no longer exists.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION generations_enforce_tree()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            parent_session_id uuid;
            parent_depth      integer;
        BEGIN
            IF NEW.parent_generation_id IS NULL THEN
                RETURN NEW;
            END IF;

            SELECT g.session_id, g.depth
              INTO parent_session_id, parent_depth
              FROM generations g
             WHERE g.generation_id = NEW.parent_generation_id
               FOR KEY SHARE;

            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'parent generation % does not exist', NEW.parent_generation_id
                    USING ERRCODE = 'foreign_key_violation';
            END IF;

            IF parent_session_id <> NEW.session_id THEN
                RAISE EXCEPTION
                    'generation % claims session % but its parent belongs to session %',
                    NEW.generation_id, NEW.session_id, parent_session_id
                    USING ERRCODE = 'integrity_constraint_violation',
                          HINT = 'A generation must belong to the same session as its parent.';
            END IF;

            NEW.depth := parent_depth + 1;
            RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE TRIGGER generations_enforce_tree
            BEFORE INSERT ON generations
            FOR EACH ROW
            EXECUTE FUNCTION generations_enforce_tree();
        """
    )



def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS generations_enforce_tree ON generations;")
    op.execute("DROP FUNCTION IF EXISTS generations_enforce_tree();")

