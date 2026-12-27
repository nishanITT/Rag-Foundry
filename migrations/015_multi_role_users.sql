ALTER TABLE local_users
    ADD COLUMN IF NOT EXISTS roles JSONB;

UPDATE local_users
SET roles = jsonb_build_array(role)
WHERE roles IS NULL;

ALTER TABLE local_users
    ALTER COLUMN roles SET NOT NULL;

ALTER TABLE local_users
    ALTER COLUMN roles SET DEFAULT '["End User"]'::jsonb;
