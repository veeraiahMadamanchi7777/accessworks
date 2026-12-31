# AccessWorks specification

AccessWorks answers one question: **which set of elevator repairs or upgrades gives the most
step-free journeys back?** It is a planning tool, not travel advice.

This file is the contract. Tests in `tests/` enforce it. Python 3.12+, standard library plus numpy only.

## 1. Network file (JSON)

| Key | Contents |
|---|---|
| `name`, `made_up` | `made_up: true` must be shown on every output |
| `notes` | optional list of plain caveats, shown on every report |
| `settings` | `change_seconds` (default 60), `max_journey_minutes` (default 180) |
| `stations` | `id, name, x, y` |
| `nodes` | `id, station, kind` (`street`, `mezzanine`, `platform`), optional `label`. Each travel direction may have its own platform; an island platform is one node used by both |
| `links` | `id, from, to, kind, seconds, elevator, evidence, source`. Two-way |
| `elevators` | `id, station, status` (`existing`, `proposed`), `cost`, `label`, `source` |
| `trips` | `id, line, stops: [{platform, arrive, depart}]`, seconds after midnight |
| `demand` | `id, origin, destination, depart, riders, source`. Origin and destination are stations |
| `outages` | `id, elevator, start, end, end_kind, source`. ISO local datetimes, half-open `[start, end)`; `end` may be null |

Link `kind`: `elevator`, `ramp`, `level`, `stairs`, `unknown`. `evidence`: `documented`, `inferred`, `unknown`.
An `elevator` link must name an elevator. One elevator may appear on several links (three landings).
An `unknown` link may name an elevator. Outage `end_kind`: `confirmed`, `notice_removed`, `open`.

Loading rejects, with `NetworkError` naming the offending id: duplicate ids, dangling references, links under
30 seconds, negative or non-finite riders, non-positive costs, a trip hop that does not take positive time,
a stop departing before it arrives, origin equal to destination, an outage ending before it starts, unknown
enum values, `end_kind` `open` with an end (or no end without `open`).

## 2. State and step-free rules

A **state** is the frozen set of unavailable elevators. Proposed elevators are unavailable until built, so
`baseline_state` = all proposed elevators, and applying work R to state S gives S - R.

A link is usable when: it is not `stairs`; its elevator (if any) is available; and, if `unknown`, only in the
*optimistic* pass. Links are never made usable by a missing fact.

Each journey is routed twice, *cautious* (unknown links unusable) and *optimistic* (unknown links usable):

| Cautious | Optimistic | Status |
|---|---|---|
| arrives | - | `accessible` |
| fails | arrives | `unknown` |
| fails | fails | `impossible` |

`unknown` is never counted as accessible, lost for certain, or restored.

## 3. Routing

Earliest arrival, from any street node of the origin at `depart`, to any street node of the destination.
- Walk links in either direction at their stated seconds. Paths may cross stations through links joining them.
- Board a trip at a platform if you are ready no later than its departure. Alight at any later stop.
- After alighting, boarding again **at the same platform** needs `change_seconds`. Walking elsewhere costs the
  links only. Staying on a trip costs nothing extra.
- Riding past and coming back is allowed; it falls out of the rules.
- Arriving more than `max_journey_minutes` after `depart` counts as failing. Exactly the limit is allowed.
- A boarding and arrival at the same second counts (ready 08:20, train 08:20: caught).

## 4. Outage impact, against `baseline_state`

For each demand record accessible in the baseline: **lost** if now `impossible`; **became unknown** if now
`unknown`; else **extra minutes** = minutes now - minutes in baseline. Totals weight by riders.
Journeys not accessible in the baseline are reported apart, never blamed on an outage.

## 5. Value of a set of work R

Over a set of weighted states ("slots": a departure time, a state, a number of days):

- `restored` = sum of days x riders over journeys not accessible in S but accessible in S - R.
- `minutes_saved` = sum of days x riders x minutes cut, over journeys accessible in both.

Sets are compared by `(restored, minutes_saved)`, larger first, then lower cost, then smallest sorted ids.

- `exact`: the true best set within budget. Must prove it (full search with a valid bound only).
- `greedy_single`: repeatedly add the single item with best gain per cost. Stops when nothing affordable gains.
- `greedy_bundle`: same, but may add a group at once. Groups are the broken elevators that a journey's
  all-repaired route depends on, plus every single item. This is the recommended method.
- `gap(method)` = (exact.restored - method.restored) / exact.restored; 0 when exact is 0.

Baselines: `busiest_station` (riders starting or ending at the elevator's station, then longest outage),
`longest_outage`, `hours_times_riders` (outage time x station riders, the method of earlier public projects),
`random` (mean over seeded draws). Each walks its order and takes whatever still fits the budget.

Candidates are elevators unavailable in at least one slot.

## 6. Replay

A period is a list of service dates. For each date and distinct departure time, the state is every elevator with
an outage covering that instant, plus proposed ones; it is assumed constant for the journey. Outages with
`end_kind` `notice_removed` end when the notice vanished, which does **not** prove a repair; outputs say so.

Output, ranked: each piece of work with journeys restored, the rows behind it (demand id, riders, days, outage
ids, links and their evidence) and those rows must sum to the headline number exactly.

Choosing on one period and scoring on a later one is how methods are compared. No tuning on the later one.

## 7. Honesty

- General ridership stands in for disabled riders' demand. It is not a count of disabled riders.
- Unknown accessibility stays unknown. Inferred links are usable but every journey relying on one is flagged.
- Results on made-up networks say nothing about New York.

## 8. Python interface

```python
from accessworks.model import load_network, network_from_dict, NetworkError   # Network: attributes named as in section 1
net.baseline_state            # frozenset of proposed elevator ids

from accessworks.router import Router
r = Router(net)
res = r.evaluate(state)       # state: iterable of unavailable elevator ids, taken literally; cached by state
res.status[demand_id]         # 'accessible' | 'impossible' | 'unknown'
res.minutes[demand_id]        # float when accessible, else None (optimistic minutes are never exposed)
leg = r.trace(demand_id, state)   # None unless accessible, else dict:
#   {'arrive': int, 'minutes': float, 'elevators': [ids in order], 'links': [ids in order],
#    'relies_on_inferred': bool, 'legs': [{'type':'walk','links':[...],'depart','arrive'} |
#     {'type':'ride','trip','line','from','to','depart','arrive'}]}
# Walking legs and rides must join up in time and place, and end exactly at 'arrive'.

from accessworks.impact import outage_impact
i = outage_impact(r, state)   # .lost, .became_unknown, .extra_rider_minutes, .not_accessible_before (riders)
                              # .rows: one dict per affected demand record: demand, riders, effect, minutes_before, minutes_after

from accessworks.replay import build_slots, Slot
slots = build_slots(net, dates)   # dates: iterable of datetime.date. Slot(depart:int, state:frozenset, days:int, dates:tuple)
                                  # identical (depart, state) pairs are merged; Slot covers only demand with that depart

from accessworks.optimize import Problem
p = Problem(r, slots, costs=None)     # costs: optional {elevator: cost}; default from the network
p.candidates                          # sorted elevator ids
p.value(R)                            # Value(restored, minutes_saved), a NamedTuple; cached
p.rows(R)                             # audit rows, one per (slot, demand) restored; see section 6
p.exact(budget), p.greedy_single(budget), p.greedy_bundle(budget)   # Plan(method, chosen:tuple sorted, steps, cost, value)
                                      # steps: [{'added': tuple, 'cost', 'gain': Value, 'total': Value}]; exact has one step
                                      # exact raises ValueError when more than `max_candidates=20` candidates
from accessworks.baselines import busiest_station, longest_outage, hours_times_riders, random_mean
# each (problem, budget) -> Plan; random_mean(problem, budget, draws=200, seed=0) -> Value (mean)
# outage length for ordering = total days in the slots during which the elevator was unavailable
from accessworks.optimize import gap
```

## 9. New York loader (`accessworks/nyc.py`)

Reads files already on disk; it never downloads. `tools/fetch_nyc.py` lists every file, source, size and licence,
and downloads only with `--yes`.

| File in `data/nyc/` | Source | Used for |
|---|---|---|
| `gtfs_subway.zip` | MTA static timetable | trips on one service date |
| `stations.csv` | data.ny.gov `39hk-dx4f` | complexes, stop ids, accessibility by direction |
| `assets.csv` | data.ny.gov `94fv-bak7` | each elevator's landings, direction |
| `od.csv` | data.ny.gov `28vm-gjqr`, one weekday and hour range | demand |
| `paths.csv` | Data Clinic (Two Sigma) station graphs, 2021, Apache-2.0 | elevator paths in complexes |
| `outages.csv` | Transit Lab `elevator_outages`, converted by `tools/parquet_to_csv.py` | outage notices |
| `availability.csv` | data.ny.gov `rc78-7x78` | cross-check only: monthly totals cannot be replayed |

```python
from accessworks.nyc import build
raw, report = build(folder, service_date, hours=(8,), departures_per_hour=2, window_minutes=180)
# raw: network dict (section 1) with made_up False. report: dict of counts, including everything dropped or guessed
```

**Stations** are complexes (`complex_id`), because ridership is per complex; name = distinct member `stop_name`s joined
by " / ". Numbers are zero-padded in some files: compare station numbers as integers. Member stations keep their
`station_id` (MRN) and `gtfs_stop_id`.

**Elevators**: rows of `assets.csv` that are elevators, `ada_compliant` YES, `revenue_machine` YES (or column absent),
status not starting "Removed", with a known station. The rest are ignored. `MRN_FIX` in the code supplies station
numbers missing from the source (EL787 and EL788: New Dorp, by their notes); others without a station are counted.

**Which paths to trust**, per complex:
1. *Data Clinic graph* (`paths.csv`, optional) when it covers the complex and either the complex has several member
   stations or every current elevator there appears in the graph.
2. Otherwise the *inventory rule*, per member station. Streets of the member stations of one complex are then joined by
   `unknown` links (120 s): no source documents a step-free passage.

*Data Clinic graph.* Columns `station_name, from, from_type, to, to_type`; types Elevator, Street, Train, Platform, and
anything else is a mezzanine. An elevator is a machine with landings (its neighbours): link every pair of its landings
(90 s). Edges between two non-elevator places are `level` links, 60 s, `inferred`. Elevator links are `documented` when the
inventory fields name the same landings (street, any mezzanine, platform; compared as a set), else `inferred`.
Where the inventory sends an elevator to one direction and the graph to the other, that link is `unknown`.
A graph elevator that is no longer a current elevator contributes nothing. One `station_name` may cover several
complexes: an edge belongs to the complex of its elevator; other edges to the complex their places already belong to
if unique, else they are dropped and counted. Each graph platform is one node `<complex>:<pid>`.
A Train `X-word` on a platform says which trains stop there: line X, and direction N or S. `north`/`south` are literal; for
other words the timetable decides: the direction in which line X's later stops are in that borough or carry that name.
Only if neither direction matches are the station list's direction labels tried (some contradict each other). No match or
two matches: the entry is ignored and counted.
A trip stop is matched by **stop id and line together**, so local and express platforms stay apart: the platform
listing that member station, line and direction; if none, the platform other lines use at that stop, when there is
exactly one; otherwise its own node named by the stop id. Where the station list says only the local platform is
step-free (`LOCAL_ONLY`: 86 St on Lexington Av), express trains get a separate stairs-only node.

*Inventory rule.* Landings from fields: street if `street_access` YES; mezzanine 1, 2, platform where `+`. Landings from
`notes`, when they read "P to Q": each side names mezzanine if it contains "mezz", platform if it contains "platform", and the
left side is the street if it names neither. If the notes give fewer than two landings use the fields; if both agree (mezzanine 1 and 2
count as the same thing) or there are no usable notes, `documented`; if they disagree use the notes, `inferred`, with the
mezzanine the fields mark (else mezzanine 1). Link every pair of landings, 90 s. The platform landing means the N, S or both platform
nodes per `elevator_direction_serviced` (Northbound, Southbound, Both), checked against the notes ("to Manhattan-bound
platform", "Uptown platform"). "Both" often describes the station rather than the platform and would invent a backup
elevator: where the notes name exactly one direction they win (`inferred`), except at the end of a line. Direction missing, or
the field and the notes naming opposite directions: those links are kind `unknown`, naming the elevator. 34 St-Penn Station on
7 Av (stop 128) has one stop id for separate local and express platforms: `LINE_GROUPS` and `ELEVATOR_GROUP` split it. An elevator whose platform landing serves both directions implies one island: N-S `level` link, 30 s,
`inferred`.
Nodes: `<mrn>.street`, `<mrn>.mezzanine`, `<mrn>.mezzanine2`, platforms `<gtfs_stop_id>N` / `S`.

**Checking against the accessibility flags**, last, for each member station and direction (all elevators working):
- flag 0: every elevator or level link touching that direction's own platform node becomes `unknown`; if there is none, a `stairs`
  link. Such a stop always has its own node, never a shared graph platform.
- flag 1 and connected to a street by known links: nothing to do.
- flag 1, not connected, no elevator at the whole complex, `structure` "At Grade" or "Open Cut": `ramp`, 60 s, `inferred`.
- flag 1, not connected, otherwise: `unknown` street-platform link, 90 s. This is what stops an elevator filed under a
  sister station from looking like a ramp.
- anything else (blank): `unknown` link.

**Trips**: services running on the date by `calendar.txt` and `calendar_dates.txt`. Hops that take no time are dropped by
removing the later stop (counted). Trips outside the window are left out. Trips from the previous service day that run
past midnight are not included (matters only before about 2 a.m.). `line` is `route_short_name`.

**Demand**: each origin-destination-hour estimate is split evenly across `departures_per_hour` moments, centred in equal
parts of the hour. Same-complex rows and unknown complexes are dropped and their riders counted in the report.

**Outages** (one row per change event): keep `equipment_type` EL, `ada` true, `is_upcoming` false, known elevator.
Group by (`equipment`, `outage_start`). Start = `outage_start` (New York time) if parseable, else first sighting. End =
first `removed` sighting after the last other sighting, converted from UTC, as `notice_removed`; if none and the notice
is absent from a later day's `baseline` rows, end = that baseline's time, `notice_removed`; else `open`. A group whose
end is not after its start is dropped and counted. Overlaps of one elevator are fine.

## 10. Report and command line

```
python3 -m accessworks impact NETWORK --out A1,A2
python3 -m accessworks replay NETWORK --from 2030-01-01 --to 2030-01-10 --budget 4 --outdir out/ [--weekdays]
python3 -m accessworks nyc FOLDER --date 2026-11-04 --hours 8 --out out/nyc.json
```
`replay` traces each step's new rows once and reuses them for smaller budgets with the same choices. `replay` writes `plan.json`, `plan.csv` and a self-contained `index.html`. Errors a user can cause print one plain line and exit 2.

```python
from accessworks.report import build_report, write_report
rep = build_report(net, dates, budget)    # JSON-ready dict; write_report(rep, folder)
```
`rep`: `name, made_up, period {from, to, days}, budget, caveats [str], totals {riders, accessible_when_all_work,
not_accessible_even_then, unknown_even_then, lost}` (all in journeys = riders x days; `lost` counts baseline-accessible
journeys not accessible during the period), `plans`: for each budget 1..budget `{budget, steps, chosen, cost, restored,
minutes_saved, comparison: {accessworks, busiest_station, longest_outage, hours_times_riders, random, exact (null when
over 20 candidates)}}` in restored journeys, `stations`, `lines`, `elevators`.

Each step: `rank, elevators [{id, station, station_name, label, status, days_out}], restored, minutes_saved, together`
(true when several elevators were added at once and no single one of them restores as much alone at that point), `alone`
({elevator: restored if only it is added to the earlier steps}), `rows`: the audit rows newly restored by this step, whose
`restored` values sum to the step's `restored`. A row shows readable station names as well as ids.

`caveats` always include: ridership is a stand-in and not a count of disabled riders; planning tool, not travel advice;
and, only when they apply: made-up network; removed notices do not prove repairs; how many restored journeys rely on
inferred links; how many journeys have unknown accessibility.
