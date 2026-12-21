-- Standardise known spellings in results and historical standings.
UPDATE results SET athlete_name = 'Victoria Bodeker'
WHERE lower(athlete_name) IN ('victoria b�deker', 'victoria b÷deker', 'victoria bödeker', 'victoria bodeker');

UPDATE individual_standings SET athlete_name = 'Victoria Bodeker'
WHERE lower(athlete_name) IN ('victoria b�deker', 'victoria b÷deker', 'victoria bödeker', 'victoria bodeker');

-- Scoring members can contain literal or JSON-escaped Unicode.
UPDATE team_round_results
SET scoring_members = replace(replace(replace(replace(replace(replace(
    scoring_members,
    'Victoria B�deker (', 'Victoria Bodeker ('),
    'Victoria B÷deker (', 'Victoria Bodeker ('),
    'Victoria Bödeker (', 'Victoria Bodeker ('),
    'Victoria B' || chr(92) || 'ufffddeker (', 'Victoria Bodeker ('),
    'Victoria B' || chr(92) || 'u00f7deker (', 'Victoria Bodeker ('),
    'Victoria B' || chr(92) || 'u00f6deker (', 'Victoria Bodeker (')
WHERE contains(scoring_members, 'Victoria B�deker (')
   OR contains(scoring_members, 'Victoria B÷deker (')
   OR contains(scoring_members, 'Victoria Bödeker (')
   OR contains(scoring_members, 'Victoria B' || chr(92) || 'ufffddeker (')
   OR contains(scoring_members, 'Victoria B' || chr(92) || 'u00f7deker (')
   OR contains(scoring_members, 'Victoria B' || chr(92) || 'u00f6deker (');
