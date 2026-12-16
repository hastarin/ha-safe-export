-- Migration 009: add evening_load_wh (schema 1.9.0, issue #80).
--
--   evening_load_wh = SUM(ABS(load.mean)) over the 18:00, 19:00 and 20:00 buckets
--                     (the night before the row's date); NULL unless all three exist.
--
-- House load over the 6–9pm peak, from the sign-flipped load sensor (gotcha #2).
-- The backtest's export-floor stop uses it in place of a fixed evening load:
-- battery-carried load ≈ max(0, evening_load_wh − evening_solar_wh).
--
-- Existing rows get NULL; re-extract (or --rebuild) to backfill them.

ALTER TABLE daily_observations ADD COLUMN evening_load_wh INTEGER;  -- Wh, house load over 6–9pm peak
