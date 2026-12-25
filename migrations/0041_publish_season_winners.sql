-- League leaders are provisional until staff publish the final results.
-- Legacy seasons already use verified final tables and prize lists.
ALTER TABLE seasons ADD COLUMN IF NOT EXISTS winners_published BOOLEAN DEFAULT false;
