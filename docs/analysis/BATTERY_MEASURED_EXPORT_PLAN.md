# Plan: measure the Safe Export target at the battery, not the grid meter

Status (26 Dec 2026): carried out.
The battery measure went live on the HA box on 26 Dec at about 10:37; the first session on it ran that evening from 18:01 and stopped at the 50 % floor, 336 Wh short of its 6000 Wh target.
The decision, shadow and first-session evidence, rollback triggers and rollback steps are in `docs/DECISIONS.md` "Export target measured at the battery", and the live chain is in `LIVE_INTEGRATION.md`.
The rest of this file is the plan as drafted on 16 Dec and differs from what was built in places.

**Correction (26 Dec) to the safety claim in §8 Q7:** the 50 % stop does not keep the battery measure as safe as that update says.
The backtest lets the floor account for the whole 18:00–21:00 load before any export, but real exports are front-loaded.
At P50 over 116 nights from 31 Aug, the battery measure had 2 floor hits and 0.5 kWh imported when the floor sees all of the evening load, 10 and 3.6 kWh when it sees two thirds, and 12 and 5.8 kWh when it sees none (grid measure: 2, 2 and 3 hits).
This was not simulated minute by minute.

Labels: **[verified]** = read in this repo, its git history, or the 16 Dec box handoff; **[box]** = answered by the read-only HA box session on 16 Dec (§8 Q1–4), with its confidence; **[inferred]** = my reasoning from those facts; **[assumption]** = not checked, needs confirming.
Updated 16 Dec with the box answers to §8 Q1–4, Jon's decisions on Q5–8, the no-curtailment invariant (§5), the inverter settings read on 16 Dec, and the implementation order (§9).

## 1. The problem in one paragraph

The model sizes the export as battery energy: `safe_export = (SoC − min_soc) × capacity − consumption(18:00–11:00) − buffer`, with no solar term (`src/model.py`, DECISIONS "Solcast full-day forecast as cloud-cover proxy only") **[verified]**.
The execution chain counts "delivered" at the grid meter (`smart_meter_63a_1_real_energy_produced − start_wh`) in four places plus the dashboard **[verified, handoff]**.
Grid export = battery + evening PV − house load − losses, so on sunny evenings PV fills part of the target and the battery gives less than the model planned.
15 Dec: target 4958 Wh, grid 4995 Wh, but battery 3.41 kWh against 6.31 kWh planned (4958 + 1.35 kWh evening load); trough 51.1 % instead of ~16 % **[verified, handoff]**.
Measuring delivered at the battery makes execution do what the model already assumes.
It adds no forecast and does not touch the locked "no solar credit" decision, because the model formula is unchanged.
In effect it is a credit for evening solar measured as it happens, limited to the export window, rather than a forecast credit **[inferred]**.

## 2. Options

### Option A — battery-side counter (recommended)

Define the session's delivered energy as battery net discharge minus house load:

```text
delivered_wh = ∫ (P_battery_discharge − P_battery_charge − P_load) dt   over the session
```

PV and battery power are DC; `load_consumed` is AC and excludes conversion losses **[box, fairly sure]**.
So by energy balance (`PV_dc + battery_dc = grid + load + losses`) this equals `grid_export − PV + conversion losses` **[inferred]**.
15 Dec check: 3.41 − 1.35 = 2.06 kWh delivered by this measure, against 4.995 kWh at the meter; the ~2.9 kWh gap is the evening PV less ~0.23 kWh losses (6.57 kWh in vs 6.34 kWh out, ~3.5 %) **[box]**.
Under A that night would have drained ~2.9 kWh more, a trough of very roughly 30 % rather than 51 % (at the 13.8 kWh capacity in the README) **[inferred]**.

Why load is subtracted: evening load is already inside the 18:00–11:00 consumption forecast.
Counting total battery discharge would charge the evening load twice and under-export **[inferred]**.

Box implementation:

1. A template sensor `sensor.grid_export_battery_net_power` = `solarnet_power_battery_discharge − solarnet_power_battery_charge − solarnet_power_load_consumed` (W, may go negative).
2. An `integration` (Riemann, left method, `max_sub_interval` ~1 min) helper turning it into a cumulative Wh sensor, `state_class: total`.
3. A new `input_text.grid_export_start_battery_wh` (recorder-excluded like the existing one) written by `script.grid_export_start` alongside the grid start value.

Option A's sub-choice, energy source:

- **A1 (recommended): integrate the 10 s power sensors** as above.
  They update fast enough for the stop-early trigger.
- **A2: Fronius lifetime DC energy sensors** (`fronius_primo_gen24_storage_discharging/charging_lifetime_energy`) minus a load energy sensor.
  These updated less often than the 10 s power sensors on 15 Dec **[verified, handoff]**, so the stop-early trigger would overshoot, and there is no load energy sensor today.
  They are assumed DC but that is unchecked **[box]**; confirm before trusting them as the cross-check.
  Use them only as an end-of-session cross-check in the stop notification.
- **A3: SoC delta.**
  SoC steps are ~1 % ≈ 138 Wh **[assumption on resolution]** and it still needs load subtracted; cross-check only.

### Option B — keep the grid meter and raise the target live by measured PV

`delivered_wh = (meter_produced − start_wh) − ∫ P_pv dt`.
This is the same quantity as A without losses: it ignores conversion losses, so it would over-drain the battery by ~3.5 % of evening inverter throughput (~0.23 kWh on 15 Dec) **[inferred from box figures]**.
It keeps the trusted meter in the formula, but it needs a PV energy integral anyway, so it has no real advantage over A.
Recommend A; keep B only as an alternative if the battery power sensor turns out to be unreliable.

### Option C — keep the grid meter and add a forecast evening credit to the target

This is what the Solcast evening sensors and the 15 Jan backtest were set up for.
Rejected in favour of A: it uses a forecast where A uses the measurement, and its error lands on the battery.

### How a later solar credit interacts (no double counting)

- Under A, evening PV during the session is already exported on top of the target.
  An evening credit (18:00–midnight Solcast) would then count the same solar twice: once as extra grid export and once as a higher battery target **[inferred]**.
  Only PV after the session ends (21:00–midnight, ~0) could be credited, which is not worth having.
- A **morning** credit (PV before the overnight low, ~07:00–08:00) is a separate question and stays open; A does not affect it.
- Under the current grid meter, an evening credit would not double count, because PV already displaces battery energy there.
- So: choose A **or** an evening credit, never both.
  The 15 Jan reminder will be repurposed: compare realised A nights against the capped-P90 morning credit, not test an evening credit (decided, §8 Q7).

## 3. Box changes vs integration changes

The integration (`custom_components/safe_export/`) only publishes the target; the execution chain is HA YAML on the box (`packages/fronius.yaml` and automations) **[verified]**.
The box YAML is not in any local repo (the sibling `ha-config` folder is empty and not a git checkout) **[verified]**, so every chain change below is a manual edit on the box with no git history.
That makes a dated YAML backup before each step the rollback path.

### Box (all of the export logic)

Do it in four steps; steps 2 and 4 change behaviour, and each can be undone on its own:

1. **Refactor, no behaviour change.**
   Add one template sensor `sensor.grid_export_session_delivered_wh` that today returns the grid figure (`meter_produced − start_wh`, 0 when inactive).
   Point all four users at it: stop-early trigger, recompute's `remaining`, the stop message, and the dashboard "Session progress" card.
2. **PV-protecting control, still on the grid measure** (§5 invariant).
   Add the clip detector, the AC-headroom cap, the fast back-off, the voltage/frequency gate (should-have, §5), and a session clip-time counter (`history_stats` on the detector) reported in the stop message.
   This stops today's chain replacing curtailed PV with battery energy, so it is worth having even if the switch never happens.
3. **Shadow.**
   Add the A1 counter and its start value; also capture it in the start script and print both figures in the stop message ("Battery X / grid Y of target Z").
   Run several sessions with the grid figure still in control.
4. **Switch.**
   Change only the body of `sensor.grid_export_session_delivered_wh` to the battery figure.
   Rollback, as built: with no export session running, restore `packages/fronius.yaml` from `packages/fronius.yaml.pre-se-step8-20261226` on the HA box, run `ha core check`, then reload template entities and scripts.

Kept unchanged: the SoC ≤ `grid_export_min_soc` (50 %) stop, the contention guard, the stranded-discharge release, "Notify when charging left blocked", the 6000 Wh clamp in the copy automation, the 5000 W `grid_export_max_power` helper, the sunrise reset, and ZEROCHARGE's 11:00–14:00 use of the inverter mode (the session ends 20:59, so no overlap) **[verified, handoff]**.

### Integration and repo

- No change to `src/model.py`, the bundled copy, coefficients or the integration code: the target already means battery energy.
  So no integration version bump or release is needed.
- Docs: a new DECISIONS entry ("Export target measured at the battery"), saying why it does not reopen "no solar credit"; update `docs/analysis/LIVE_INTEGRATION.md` steps 4–6 and the gotchas; CHANGELOG.
- `tools/backtest.py`: see §6.

## 4. AC/DC and losses

- Sensors: `solarnet_power_photovoltaics` and `solarnet_power_battery*` are DC; `solarnet_power_load_consumed` is AC and excludes losses **[box, fairly sure]**.
- 15 Dec 18–21 h: 6.57 kWh in (PV 3.16 + battery 3.41, DC) vs 6.34 kWh out (grid 4.995 + load 1.35, AC), so ~0.23 kWh (~3.5 %) went to conversion losses, 50–170 W per 5-min interval while exporting, ~25–30 W overnight self-use **[box]**.
- The model's `available` is SoC × capacity, a battery-side (DC) quantity.
  A1 (`battery_dc − load_ac`) books all conversion losses, on both the PV and battery paths, as delivered.
  So the battery discharges exactly E plus the AC house load, in DC terms, matching the model's unit **[inferred]**.
  Put the other way, the battery's DC discharge is about the AC export it causes plus 4–7 %, plus the house load **[box]**; A1 already includes that, so no η factor is needed in the target.
- Small conservative bias: PV-path losses count against the target, so A slightly under-exports compared with a perfect DC accounting **[inferred]**.
  Accept it; it is a few percent of the PV that flows during the session.
- The grid sees roughly `E + evening PV − losses`, so revenue rises on sunny evenings; that is the point.
- Verify in shadow sessions: `Δ counter ≈ Δ meter − ∫PV + losses` should close within ~5 %, and should agree with the Fronius lifetime discharge sensor once that is confirmed DC.

## 5. The 6000 Wh clamp, the 50 % floor and the 5 kW cap

### Clamp history

Repo history cannot confirm the intent Jon remembers.
`docs/analysis/LIVE_INTEGRATION.md` said "clamped to 0–8000 Wh" from commit c2da0d3 (31 May 2026) until 78bc445 (1 Nov 2026, "align export chain details with live HA config") changed it to 0–6000.
No rationale is recorded in the repo, CHANGELOG or TODO **[verified]**.
The timing fits a change made around the 25 Oct audit, which put the 50 % floor into the locked safety design and noted the largest ~6 kWh exports in the warm zones, but that is **[inferred]**.

### Clamp under A

Today the clamp caps grid export, so battery drain is ≤ 6000 − PV.
Under A it caps battery drain directly, which is what a safety margin on the battery should cap.
**Decided (Jon, 16 Dec): keep 6000 Wh, measured at the battery, from the switch onward (no lower starting value).**
That is less conservative than today by the evening PV; say so explicitly in the DECISIONS entry.

### 50 % floor under A

The floor becomes the binding stop more often.
From 100 %, 50 points ≈ 6.9 kWh (13.8 kWh capacity, as in the README); a 6000 Wh target plus ~1.35 kWh evening load needs ~7.35 kWh, so the guard would stop ~0.45 kWh short on the biggest nights **[inferred]**.
That is the backstop doing its job; keep it.
13 Dec (0.67 kWh evening PV) already stopped on the guard at 20:30; under A it would stop at about the same time **[inferred]**.

### Recompute's power formula under the 5 kW cap

Today: `target_power = min(needed_w + house_load, 5000)` → `number.byd…grid_discharge_power` **[verified, handoff]**.

- The number is a battery discharge setpoint: the integration writes it as a negative `InWRte` (% of max discharge), only in discharge_to_grid, and battery power tracked it to the watt on 12 Dec (3072 vs 3072.1 W) and within ~30 W on 15 Dec **[box, very sure]**.
  Export = PV + battery − load, so evening PV goes out on top of the setpoint.
- So `needed_w + house_load` is already the right battery-side formula: battery power = export rate beyond load + load.
  Under the grid measure it should also have subtracted PV, so the current formula already assumes battery-side delivery **[inferred]**.
  Under A, `remaining` comes from the battery counter and this term stays as it is.
- No export limit was found beyond the 5 kW: inverter output limit 5050 W, helper 5000 W, `ac_limit_enable` and `throttle_control` off, `export_soft_limit` unavailable since 10 Dec, BYD `target_feed_in` 0 **[box, fairly sure]**.
  Jon read the inverter itself on 16 Dec (Customer login, System > Information): a Primo GEN24 5.0 (5 kW AC), with Export limitation Power Control **off** and the absolute generation limit **off** **[Jon, read from the inverter]**.
  So the 5050 W output limit is the only cap in normal operation.
- Two grid-support functions can cut output below 5050 W **[Jon, read from the inverter]**:
  - volt-watt: on, starting above 253 V, down to 20 % power at 260 V;
  - over-frequency power reduction: on, starting at 50.25 Hz.
  In the 30 days to 16 Dec the grid never reached either: voltage peaked at 241.4 V and frequency at 50.08 Hz **[box]**.
- At the AC limit the GEN24 **curtails PV and holds the battery setpoint** **[box, fairly sure, one episode]**.
  12 Dec 18:04–18:07: PV + battery sat flat at 5261–5268 W DC; as recompute lowered the setpoint 3072 → 2993 W, PV rose ~2190 → 2270 W.
  `throttle_reason` / `output_limited` never flagged it, so the clipping is invisible except in the DC sum.
  It was the 5050 W output cap, not a grid-support function: voltage was 237.3–238.1 V and frequency 50.01–50.03 Hz throughout, while PV + battery held flat **[box, highly confident]**.
  The 15 Dec peak was 4.5 kW, so it did not clip that night.
- Consequence: a setpoint that pushes PV + battery past the limit throws away free PV while the battery keeps draining at its setpoint.
  Under the grid measure that is worse than it looks: the meter still reaches the target, so curtailed PV is replaced one-for-one by extra battery drain (the 12 Dec episode did this for ~3 minutes) **[inferred from box figures]**.
  Under A the battery drain is fixed by the counter, so curtailment is pure lost revenue.
  Either way it breaks the invariant below.

### Invariant: never discharge the battery for export while free PV is being curtailed

Jon's hard requirement (16 Dec): whatever the measure, the chain must not export from the battery while PV is being thrown away, because that drains the battery for no gain.

Stated so it can be checked: **while a session is active, the battery setpoint must never hold the inverter at its AC output limit.**
At the limit the GEN24 curtails PV first **[box]**, so "at the limit with the battery discharging" is the same thing as "battery energy displacing free PV", whether that energy goes to the grid or to the house.

#### Why the plain cap `min(needed_w + house_load, 5000, ~5260 − pv_now − 100)` does not guarantee it

- **It reads curtailed PV.**
  `pv_now` is what the panels are allowed to produce, not what they could produce.
  Once clipping starts, `pv_now` already reads low, so the cap only backs off by the 100 W margin each recompute.
  Worked from 12 Dec: PV + battery = 5265 W, PV 2190 W, so the cap is 2970 W, the setpoint drops ~100 W, PV rises ~100 W into the gap, and the next minute repeats.
  With 1 kW of hidden PV that is ~10 minutes of curtailment **[inferred]**.
- **5260 W is one episode's DC plateau.**
  It moves with inverter efficiency (temperature, DC voltage); a plateau a little below 5260 means the cap never bites **[inferred]**.
- **Lag.**
  The power sensors update every ~10 s and recompute runs once a minute, so a cloud clearing mid-minute clips until the next run.

So the cap stays as a pre-emptive limit, but the guarantee needs a detector and a fast back-off.

#### Proposed control: AC headroom plus clip back-off

1. **Measure the limit on the AC side, where it is defined.**
   Inverter AC output = `grid_export − grid_import + load_consumed` (all AC), or the inverter's own AC output sensor if one updates every ~10 s (`sensor.solar_power` is documented as the inverter's total AC output, gotcha #4; its update rate is **[assumption]**).
   The limit is the configured 5050 W, so the unconfirmed 5260 W DC figure drops out; keep it only as a cross-check.
2. **Clip detector.**
   A template `binary_sensor.grid_export_inverter_at_limit`: on when AC output ≥ 5050 − 75 W (tolerance for sensor noise and lag between the grid and load readings), `delay_on: 20 s`, `delay_off: 60 s`, and only while `grid_export_active` is on and the setpoint is above 0.
3. **Pre-emptive cap (every recompute):**
   `target_power = max(0, min(needed_w + house_load, grid_export_max_power, setpoint_now + (5050 − margin − ac_out_now) / 0.96))`, with `margin` ~250 W.
   This only lets the setpoint grow into headroom that exists now; the 0.96 converts AC headroom to DC battery watts (~3.5–4 % loss, §4).
   The 250 W margin (not 100) covers the ~10 s sensor lag and a minute of PV rising after a cloud.
4. **Fast back-off (event-driven, not once a minute):**
   when the detector turns on, immediately set `setpoint = max(0, min(setpoint − 500 W, setpoint / 2))`, repeat every 20 s while it stays on, and let the pre-emptive cap regrow it only after the detector has been off for 60 s.
   Halving finds the hidden PV in two to three steps (~1 minute) instead of ten.
5. **Floor at 0, not at the house load.**
   If PV alone can cover the house and still hit the limit, the battery carrying the house load would also displace free PV, so the battery should stop entirely until PV fades.
   The setpoint is also never above `needed_w + house_load`, so the target is never overshot.

What this guarantees **[inferred, to be confirmed in shadow]**:

- Curtailment cannot persist: each clip episode is bounded by detection (~20–30 s) plus the back-off steps (~1 minute), so at most a few tens of Wh of PV per episode (e.g. 1 kW hidden for ~90 s ≈ 25 Wh).
- It is not a zero guarantee: a sudden clearing can clip briefly before the sensors see it.
  The measurable target is: total clip time per session under ~2 minutes and no episode over ~90 s.
- Deferred battery export moves later in the window as PV fades; if it cannot all fit by 20:59 the session ends short, which is the safe direction.
- Pre-sunset PV that exceeds the AC limit on its own (PV alone ≥ ~5.2 kW DC) will clip regardless; the back-off then holds the battery at 0, and the detector only counts episodes where the setpoint is above 0.

This control helps today's grid-measured chain just as much, so it ships before the battery measure (§3, step 2).

#### Should-have: also catch output cut by volt-watt or over-frequency

Jon's call (16 Dec): a should-have, to be dropped if it gets complex.
The detector above compares AC output with 5050 W, so it misses clipping when volt-watt or over-frequency reduction holds the inverter below that.
In that state the same thing happens: PV is curtailed first while the battery holds its setpoint **[inferred]**.

Options, simplest first:

1. **Gate (recommended).**
   While grid voltage is above ~251 V or frequency above ~50.2 Hz, treat the inverter as limited: set the battery setpoint to 0 and let the cap regrow it once both are back below for 60 s.
   It needs only the grid voltage and frequency sensors and two extra conditions on the existing detector, so it is a few lines.
   It does not model the derating curves, so it gives up all battery export during such an event, including some that might not have displaced PV.
   Given that neither threshold was approached in 30 days, that cost is close to zero.
2. **Voltage-aware ceiling.**
   Replace 5050 W in the headroom cap with `5050 × (1 − 0.8 × (V − 253) / 7)` above 253 V (the volt-watt line from 100 % at 253 V to 20 % at 260 V).
   More export kept during an event, but it relies on the exact curve shape, and the over-frequency gradient is not known, so frequency would still need the gate.
3. **Detect the flat-output pattern live.**
   Flag PV + battery DC flat (±10 W) while the setpoint falls and PV rises.
   This catches any cause of clipping, but it needs state across several samples and is noisy at 10 s resolution, so it is the most complex.
   Keep it as the after-session audit in §7 instead.

Recommendation: do option 1 as part of §3 step 2; it is cheap enough that there is no reason to drop it.
Keep option 3 as the audit; skip option 2 unless the gate is seen to cost real export.

## 6. What `tools/backtest.py` assumes, and what it means

What the code does **[verified]**:

- `accum_night`: exporting E lowers the trough by `E / capacity`, so the whole target comes off the battery.
- `baseline_trough_soc`: the no-export trough = actual trough + `evening_grid_export_wh / capacity` (+ full-charge shift).
  That adds back the whole grid export as if it were all battery energy.
- The main tool applies neither the 6000 Wh clamp nor the 50 % floor (the 8 Dec ad-hoc script added both).
  It ignores losses.

Consequences **[inferred]**:

- On nights **without** real export (most of the history), the baseline is right (apart from the documented summer full-battery PV caveat), and drain = E matches A execution.
  Its floor-hit rates are roughly right for A, and **pessimistic** for today's grid-measured execution, where PV covers part of E.
- On nights **with** real export and evening PV (Sep–Dec 2026), the add-back is too large by the PV share of the export (15 Dec: ~2.9 kWh, ~21 points).
  - Replaying the actual target under grid execution: the two errors cancel, so the simulated trough equals the actual.
  - Simulating A, or any target the battery really delivers: the reconstructed trough is too high by the evening PV, so floor-hit rates are **optimistic**.
- So the 8 Dec results (Sep–Dec 2026 lens: current 3 %, capped P90 3 %) were scored as if the battery delivered the target (A-like drain) on a baseline inflated by evening PV on export nights.
  They likely understate the floor-hit rate A would see on recent nights.
  The 554-night BOM lens has fewer export nights and is less affected.
- Losses: because the A1 counter is DC and already includes conversion losses, drain = E is exact for A.
  For today's grid execution the drain beyond load is `E − evening PV + losses` (~3.5 % of throughput) **[inferred from box figures]**.

Proposed backtest changes (repo, after approval):

1. Add the 6000 Wh clamp and the 50 % floor as `BacktestParams` fields (from config), defaulting to off for existing scenarios.
2. Add an `execution` mode: `grid` (drain = E − evening PV + losses) vs `battery` (drain = E).
3. Fix the baseline add-back to battery-side export (battery discharge − load over 18–21 h) instead of grid export.

Steps 2–3 need evening (18–21 h) PV and battery figures per night, which the dataset does not hold.
They come from two new dataset columns (decided, §8 Q6); what the 15 Jan backtest tests is §8 Q7.

## 7. Testing and rollout

Repo (when built): unit tests in `tests/test_backtest.py` for the clamp, the 50 % floor, both execution modes and the corrected baseline on a 15 Dec-shaped synthetic night; `ruff` + `pytest` green.

Box:

1. Before anything: back up `packages/fronius.yaml`, the automations and the dashboard; confirm the DC lifetime sensors (§8 Q4) without writing anything.
   The inverter's export settings were read by Jon on 16 Dec (§5), so that check is done.
2. Step 1 refactor, then one normal session; the stop message must match the meter exactly.
3. Step 2 PV-protecting control, then at least one sunny session.
   Detecting curtailment, since `throttle_reason` / `output_limited` never flag it:
   - live: the clip detector (AC output within 75 W of 5050 W while the setpoint is above 0) and its per-session clip time in the stop message;
   - after the session: from 10 s history, flag any interval where PV + battery DC is flat (±10 W) while the setpoint falls and PV rises, the 12 Dec signature, and confirm each one also tripped the detector;
   - pass if total clip time per session is under ~2 minutes, no episode lasts over ~90 s, and the detector never misses a signature interval.
   Also record the actual AC and DC plateaus here; that replaces the one-episode 5260 W figure.
4. Step 3 shadow for 5–7 sessions, ideally including a sunny evening, a dull one, and an HA restart during a session (Riemann gap behaviour; does the recorder-excluded `input_text` restore?).
   Pass if the counter closes against meter − PV + losses within ~5 % and against the DC lifetime sensor.
   Keep checking the clip-time figure; it must stay within the step 3 limits with the battery counter in shadow.
5. Step 4 switch, with the clamp at 6000 Wh (decided).
   Watch each night: battery delivered vs target, grid export, stop reason (target / 50 % guard / time), clip time, overnight trough, any import before 11:00.
6. Roll back (see `docs/DECISIONS.md` for how) if the trough goes below ~15 % on a night the model did not predict, or the counter disagrees with the DC sensor by more than ~10 %.
   Roll back step 2 on its own if a session shows clipping over the limits above (the setpoint control, not the measure, is then at fault).
7. After ~4 weeks: rerun the fixed backtest and add the live evidence to the DECISIONS entry (§8 Q8).

What would show the change is wrong: on sunny nights under A, a trough well below what `available − consumption − buffer` implies, while consumption was on forecast.
That would mean the counter undercounts drain (sign, AC/DC or load-definition error), not that the model is wrong.

## 8. Questions: answers and decisions

Answered by the box session on 16 Dec (folded into §2, §4 and §5):

- **Q1.** ~~Battery or grid setpoint?~~ Battery discharge setpoint (very sure).
- **Q2.** ~~DNSP export limit?~~ None: Jon read the inverter on 16 Dec, and Export limitation and the generation limit are both off. Volt-watt and over-frequency reduction are on (§5, should-have).
- **Q3.** ~~What clips at the AC limit?~~ PV is curtailed, the battery setpoint is held (fairly sure, one episode on 12 Dec).
- **Q4.** ~~AC or DC sensors?~~ PV and battery are DC; load is AC and excludes losses (fairly sure); the lifetime battery energy sensors are assumed DC but unchecked.

Decided by Jon on 16 Dec:

- **Q5.** ~~6000 Wh clamp?~~ Keep it at 6000 Wh, measured at the battery, with no lower starting value (§5).

Q6–8: Jon asked for a recommendation on each and **agreed with all three on 16 Dec**, so they are decided as written below.

### Q6. Backtest data: new dataset columns, not on-the-fly HA DB reads (decided)

Decision: add `evening_solar_wh` and `evening_grid_import_wh` (18:00–21:00, same hour boundaries as `evening_grid_export_wh`) to `daily_observations`.
The backtest then derives battery-side evening export as `evening_grid_export_wh − evening_grid_import_wh − evening_solar_wh` per night, from the same balance as gotcha #3.

Why:

- `evening_grid_export_wh` was added (schema 1.5.0) for exactly this job, the no-export trough add-back; these two columns finish it, and keep the backtest reading one database, as it does today.
- Every later tool gets them free: the 15 Jan backtest, retrain reviews, and any morning-credit work.
- HA's hourly statistics for these sensors are kept long-term, so both routes give the same numbers; the difference is where the logic lives and what it costs to maintain.

Trade-offs:

- Cost of columns: a schema bump to 1.8.0, `schema.sql` plus migration 008, `extract.py`, `docs/DATASET.md`, new expected values for the three validation fixtures, a `__version__` bump, CHANGELOG, then a full re-extract.
  That is the "When in doubt, ask" path in CLAUDE.md; Jon has now agreed to it.
- On-the-fly (as `tools/midday_usage.py` does) needs no schema change and is quicker for a one-off, but it gives the backtest a second database dependency and a second copy of the window logic.
- Either way the derived figure ignores conversion losses (~3.5 % of evening throughput), which makes the reconstructed baseline slightly high, the unsafe direction.
  Correct it with a loss factor in the backtest, kept as a parameter, rather than in the dataset.
- `evening_solar_wh` integrates hourly mean PV power (gotcha #4 sensor), so it carries the usual 5–15 % integration noise; acceptable for a correction of this size.

### Q7. 15 Jan reminder: repurpose it, in place (decided)

Decision: keep the scheduled task (same id, same 15 Jan 9 am date) and rewrite its prompt so the issue it opens asks for:

1. A live review of the battery-measured nights so far (or of the shadow sessions, if the switch has not happened yet): battery delivered vs target, grid export, stop reason, overnight trough, any import before 11:00.
2. The fixed backtest (Q6 columns, clamp and 50 % floor, `execution=battery`) scoring A alone against A plus the capped-P90 **morning** credit, at equal floor-hit rate.
   Run it at P50, P75 and P90 for both `execution=battery` and `execution=grid`, so the confidence level can be chosen alongside the measure.
   P90 is the **more** cautious level (a bigger consumption buffer, so a smaller target), not a lower one.

Why:

- Under A the evening credit it was set up to test would count evening solar twice (§2), so the original test no longer answers a live question.
- A morning credit (PV before the ~07:00–08:00 low) does not overlap A and is the remaining solar question.
- Editing in place keeps the run history and the date; a new task would add nothing.

Trade-offs:

- By 15 Jan there may be only 2–4 weeks of A nights, and the Q6 columns may not have landed; the issue should say to defer part 2 rather than run it on the old baseline.
- The Solcast evening P10–P90 sensors lose their original purpose; keep recording them, as they can still forecast how much evening PV will go out on top of the target and how likely the §5 cap is to bind.
- Changing the task is outside this plan-only session; it is step 2 of §9.

Update (16 Dec), from a first run of the fixed backtest (#74, merged in #78) on the 1.8.0 dataset, 1 Sep–16 Dec 2026, with the recorded forecast inputs, the 6000 Wh clamp, the 50 % floor and 3.5 % loss **[measured, ad hoc]**:

- With a fixed 1.35 kWh evening load before the 50 % stop, the battery measure at P50 had 8 floor hits against 2 for today's grid execution.
- With each night's measured 18:00–21:00 load instead, it had 2, the same as grid execution, while draining about 30 % more from the battery (278 vs 213 kWh); heavy-load nights such as 13 Dec (4.59 kWh) stop earlier at the floor.
- At P90 the battery measure had no floor hits but drained less than today's P50 (183 vs 213 kWh).
- **Superseded on 26 Dec (see the correction at the top):** so the measured evening load changes the conclusion: the 50 % stop, not a more cautious confidence level, is what keeps the battery measure safe in this lens.
  Keep P75 and P90 in the comparison, but do not assume a step down from P50 is needed.
- The backtest needs the per-night load for this; that is the schema 1.9.0 column in #80, and the comparison should wait for it.

### Q8. Framing: a new DECISIONS entry, not reopening "no solar credit" (decided)

Decision: add a new locked entry, "Export target measured at the battery (execution matches the model)", and add one "See also" line under the locked "no solar credit" entry without changing its status.

Why:

- The locked entry is about the formula: no forecast solar term in `safe_export`.
  A changes neither the formula nor `model.py`; it makes execution drain the battery by the amount the model already planned.
- The entry's safety argument (the battery must carry the full 17 hours on its own) is honoured more exactly under A than today.
- Reopening would imply re-running the solar-credit evaluation, which A does not need.

Trade-offs, which the new entry must state plainly:

- A exports more on sunny evenings, so in practice it does what an evening credit would have done, with measured solar instead of forecast.
  A reader could fairly call that a solar credit by another route.
- The live safety record since September (few floor hits, the 50 % floor rarely binding) was earned with evening PV cushioning the battery.
  It does not carry over to A automatically; the entry should say the shadow stage and the first weeks of A are the new evidence.
- The 25 Oct "Deployment confidence: keep P50 with the 50 % floor" entry should gain a note that under A the floor binds more often on big nights (§5).
- If Jon prefers to treat it as reopening, the plan itself does not change; only the doc wording and the bar for evidence (a full re-evaluation before the switch rather than shadow plus monitoring) do.

## 9. Implementation order

Nothing below has started; each step needs Jon's go-ahead when its turn comes.
Box steps are manual edits on the live HA box, each preceded by a dated YAML backup.
Repo steps are separate PRs in this repo.

1. **Box, read-only checks.**
   Back up `packages/fronius.yaml`, the export automations and the dashboard.
   Confirm the Fronius lifetime battery energy sensors are DC (§8 Q4); the inverter's export settings are already checked (§8 Q2).
2. **Done 16 Dec — scheduled task: rewrite the 15 Jan reminder in place** (§8 Q7).
   Jon renamed it "Reminder: battery-measured export review (15 Jan)" and replaced its prompt; it now runs at 10:00 on 15 Jan, Melbourne time.
3. **Box step 1: refactor "delivered" into one sensor** (§3), no behaviour change; one normal session must match the meter exactly.
4. **Box step 2: PV-protecting control** (§5 invariant): clip detector, AC-headroom cap, fast back-off, clip time in the stop message.
   Pass on at least one sunny session (§7 step 3); record the real AC and DC plateaus.
   This is the first behaviour change, and it is worth keeping even if the switch never happens.
5. **Box step 3: battery counter in shadow** for 5–7 sessions (§7 step 4).
6. **Repo PR A, in parallel with steps 3–5: schema 1.8.0** (§8 Q6).
   `schema.sql`, migration 008, `extract.py`, `docs/DATASET.md`, fixture values for the three validation samples, `__version__`, CHANGELOG; ruff + pytest; then a full re-extract.
7. **Repo PR B, after PR A: backtest** (§6).
   Clamp and 50 % floor as parameters, `execution` modes, the corrected baseline add-back, a loss factor; tests in `tests/test_backtest.py`.
8. **Box step 4: switch to the battery measure**, clamp 6000 Wh (§3, §7 step 5), only after step 5 passes.
9. **Repo PR C, with the switch: docs** (§8 Q8).
   New locked DECISIONS entry with the shadow evidence, a "See also" under "no solar credit", a note on the 25 Oct confidence entry, `docs/analysis/LIVE_INTEGRATION.md` steps 4–6 and gotchas, CHANGELOG.
   No integration code change and no release.
10. **15 Jan review** (the repurposed reminder): live nights so far; the backtest comparison, at P50, P75 and P90, only if PR B and the evening-load column (#80) have landed.
11. **~4 weeks after the switch:** rerun the fixed backtest and add the live evidence to the DECISIONS entry.

Steps 3–5 and 8 are the only HA changes; steps 6, 7 and 9 are the only repo changes; step 2 is the only scheduled-task change.
