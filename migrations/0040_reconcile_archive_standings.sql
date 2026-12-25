-- The archive was loaded after 0038. Keep the original fixture-linked rows
-- and point the manifest's original source keys at them for repeat imports.
CREATE TEMP TABLE archive_standing_pairs AS
SELECT imported.id AS duplicate_id, original.id AS retained_id, records.source_key
FROM individual_standings imported
JOIN seasons s ON s.id = imported.season_id
JOIN legacy_import_records records
  ON records.record_id = imported.id
 AND records.source_key = json_array(s.name, 'individual', imported.category,
                                     imported.athlete_name, imported.club)::VARCHAR
JOIN individual_standings original
  ON original.season_id = imported.season_id
 AND original.category = imported.category
 AND original.club = imported.club
 AND original.position = imported.position
 AND original.total_score = imported.total_score
 AND original.rounds_competed = imported.rounds_competed
WHERE s.is_archived AND imported.is_imported AND original.is_imported
  AND imported.athlete_name = 'Victoria Bödeker'
  AND original.athlete_name = 'Victoria Bodeker'
  AND imported.club = 'Hook Norton Harriers'
  AND (s.name, imported.category) IN (
      ('2024-2025', 'SW'), ('2024-2025', 'Womens Overall'),
      ('2025-2026', 'SW'), ('2025-2026', 'Women''s Overall')
  )
  -- The PDF uses r1, r2, ... while the earlier standings use fixture IDs.
  AND imported.rounds_competed > 0
  AND len(json_keys(imported.fixture_scores)) = imported.rounds_competed
  AND len(json_keys(original.fixture_scores)) = imported.rounds_competed
  AND imported.rounds_competed = (
      SELECT count(DISTINCT f.round_number) FROM json_each(original.fixture_scores) score
      JOIN fixtures f ON f.id::VARCHAR = score.key
      WHERE f.season_id = original.season_id
        AND json_extract(imported.fixture_scores, 'r' || f.round_number) = score.value
  )
QUALIFY count(*) OVER (PARTITION BY imported.id) = 1;

UPDATE legacy_import_records SET record_id = pairs.retained_id
FROM archive_standing_pairs pairs WHERE legacy_import_records.source_key = pairs.source_key;
DELETE FROM individual_standings WHERE id IN (SELECT duplicate_id FROM archive_standing_pairs);
DROP TABLE archive_standing_pairs;
