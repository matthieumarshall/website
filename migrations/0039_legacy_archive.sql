-- Keep the unique season key stable. DuckDB cannot update a referenced row
-- when the updated column participates in an index.
ALTER TABLE seasons ADD COLUMN IF NOT EXISTS display_name VARCHAR;

-- The round slot retains database-enforced uniqueness while fixtures with
-- dependent races can be edited. All fixture writes maintain it transactionally.
DROP INDEX IF EXISTS fixtures_season_round_number;
CREATE TABLE IF NOT EXISTS fixture_round_slots (
    season_id INTEGER NOT NULL,
    round_number INTEGER NOT NULL,
    fixture_id INTEGER NOT NULL UNIQUE,
    PRIMARY KEY (season_id, round_number)
);
INSERT INTO fixture_round_slots
SELECT season_id, round_number, id FROM fixtures WHERE round_number IS NOT NULL
ON CONFLICT DO NOTHING;

ALTER TABLE seasons ADD COLUMN IF NOT EXISTS is_archived BOOLEAN DEFAULT false;
ALTER TABLE team_round_results ADD COLUMN IF NOT EXISTS is_imported BOOLEAN DEFAULT false;

CREATE SEQUENCE IF NOT EXISTS legacy_document_id_seq START 1;
CREATE TABLE IF NOT EXISTS legacy_archive_documents (
    id INTEGER DEFAULT nextval('legacy_document_id_seq') PRIMARY KEY,
    season_id INTEGER NOT NULL REFERENCES seasons(id),
    fixture_id INTEGER REFERENCES fixtures(id),
    title VARCHAR NOT NULL,
    filename VARCHAR NOT NULL,
    staff_only BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS legacy_import_records (
    source_key VARCHAR PRIMARY KEY,
    record_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS legacy_archive_budget (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    database_bytes BIGINT NOT NULL
);
