-- Browse and the claim checks match work on coalesce(season_number, -1), as
-- the unique indexes do. Postgres keeps no statistics for that expression by
-- itself and guesses a handful of rows, so with many active claims of one
-- variant it scanned them all again for every catalog title. With these it
-- estimates them and picks a better plan (a deep browse page: 98 ms -> 8 ms).

CREATE STATISTICS st_claim_unit ON (COALESCE(season_number, '-1'::integer)) FROM public.claim;
CREATE STATISTICS st_release_unit ON (COALESCE(season_number, '-1'::integer)) FROM public.release;
CREATE STATISTICS st_tracker_request_unit ON (COALESCE(season_number, '-1'::integer)) FROM public.tracker_request;
CREATE STATISTICS st_hidden_suggestion_unit ON (COALESCE(season_number, '-1'::integer)) FROM public.hidden_suggestion;

ANALYZE public.claim, public.release, public.tracker_request, public.hidden_suggestion;
