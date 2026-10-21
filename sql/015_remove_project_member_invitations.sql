-- Removes the unused project email invitation data model.
BEGIN;

DROP TABLE IF EXISTS project_member_invitations;

COMMIT;