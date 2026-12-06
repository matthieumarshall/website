# Result-name standardisation (migration 0035)

Migration 0035 standardises known club and athlete names using its own frozen matching rules. A conflicting team name and club are left unchanged and logged. An unexpected duplicate team stops the migration and rolls it back for review.

The reviewed duplicate groups are queued for a separate scoring step. Original imported standings in the affected historical categories, and original calculated standings and round results for the affected current season, are saved in `standardise_0035_team_archive` and `standardise_0035_round_archive` before changes. The follow-up recalculates each reviewed historical team from athlete results, retains other imported teams' scores, and reorders the affected categories. Positions therefore compare recalculated scores with the retained imported scores. The affected current season is recalculated from athlete results.

Application startup and `scripts/_apply_migrations.py` run the follow-up after the database migration. Its changes are transactional: if scoring fails, the queued rows remain in `standardise_0035_pending` for a retry. Calling `run_migrations` alone leaves that follow-up queued; call `complete_standardisation` separately or start the application. Other calculated seasons are marked stale and can be recalculated through the staff standings controls.
