-- Migration 008: Add evening grid import and evening solar (schema 1.7.0 → 1.8.0)
-- Both cover the same 6–9pm peak window as evening_grid_export_wh (18:00–21:00
-- local prior day):
--   evening_grid_import_wh = consumed.sum_at(20:00) − consumed.sum_at(17:00)
--     (cum-delta convention: bucket T's sum is the reading at T+1h)
--   evening_solar_wh = SUM(MAX(pv.mean, 0)) over the 18:00, 19:00 and 20:00 buckets
--
-- With them the backtest can split the evening grid export into its battery and
-- solar shares: battery-side export ≈ evening_grid_export_wh
-- − evening_grid_import_wh − evening_solar_wh (conversion losses ignored).
-- That fixes the no-export trough reconstruction, which today adds back the whole
-- evening grid export as if it were battery energy (issue #73, parent #72).
--
-- Existing rows get NULL; re-extract (or --rebuild) to backfill them.

ALTER TABLE daily_observations ADD COLUMN evening_grid_import_wh INTEGER;  -- Wh, grid import over 6–9pm peak
ALTER TABLE daily_observations ADD COLUMN evening_solar_wh INTEGER;        -- Wh, PV over 6–9pm peak

UPDATE extraction_meta SET value = '1.8.0', updated_at = datetime('now')
WHERE key = 'schema_version';
