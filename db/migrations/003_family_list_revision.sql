ALTER TABLE points
    ADD COLUMN family_list_revision uuid NOT NULL DEFAULT gen_random_uuid();
