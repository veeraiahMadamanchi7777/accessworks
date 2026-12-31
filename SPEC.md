# AccessWorks specification

AccessWorks answers one question: **which set of elevator repairs or upgrades gives the most
step-free journeys back?** It is a planning tool, not travel advice.

This file is the contract. Tests in `tests/` enforce it. Python 3.12+, standard library plus numpy only.

## 1. Network file (JSON)

| Key | Contents |
|---|---|
| `name`, `made_up` | `made_up: true` must be shown on every output |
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
