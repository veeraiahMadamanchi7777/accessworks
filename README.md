# AccessWorks

**If a city can fix or build only a few subway elevators, which ones give the most people their step-free journeys back?**

AccessWorks simulates whole journeys, street to street, on the real timetable, without stairs. It replays past elevator
outages, counts the journeys each one took away, and picks the best set of repairs for a budget. New York is the first city.

It is a planning tool, **not travel advice**. [Watch the 66-second demo](demo/accessworks-demo.mp4).

## What it found

**New York, weekday mornings.** It chose elevators from outages between 5 October and 25 November 2026, then was scored on
30 November to 30 December. The design was fixed before the first run. Numbers are estimated 8 to 9 a.m. trips over 21 mornings
that would have been step-free if the chosen elevators had stayed in service.

| Choose by | 5 elevators | **10 elevators** | 20 elevators |
|---|---:|---:|---:|
| **AccessWorks** | 94,275 | **112,376** | 117,447 |
| Longest outage first | 44,804 | 45,382 | 90,332 |
| Hours out × station riders | 44,804 | 44,804 | 94,275 |
| Random (average of 20) | 4,111 | 11,713 | 20,052 |
| Busiest station first | 0 | 0 | 6,458 |

Repairing everything would have restored 160,563. Read this with care:

- **One elevator matters a lot.** Flushing-Main St has a single elevator, which was out from February to 19 December, when MTA
  records a new one. It accounts for 45,320 of the 112,376, and the two better simple rules found it too.
- **Long outages ran through both periods**, so the past partly gives the answer away. We checked this *after* seeing the
  result: counting only failures that began on or after 26 November, AccessWorks' ten restored **24,563 of 72,751** trips. The
  best simple rule restored 6,462, and that was a kinder version of "busiest station first" limited to one elevator per station.
- **"Busiest station first" is a weak opponent here.** The busiest hubs often have a second elevator, or theirs failed outside
  the hour we looked at.
- It is one city, one morning hour and three months. The lead rests on a handful of elevators.

**Made-up cities** (20 cities, 5 repairs, scored on later days): AccessWorks restored 3.9 times as much as busiest station first
and 1.6 times as much as longest outage first, losing to each in 2 of the 20. This checks that the method works as intended. It
says nothing about a real city.

**Do elevators need planning in groups?** One elevator is often useless while the next one is out. Against the provably best
set, on small made-up cases:

| | Cases | One at a time: average (worst) shortfall | In groups: average (worst) shortfall |
|---|---:|---:|---:|
| Choosing repairs | 75 | 0% (0%) | 0% (0%) |
| Choosing new elevators | 72 | 55% (100%) | 0.9% (25%) |

So for repairs, planning in groups made no difference, there or in the 20 cities above. For new elevators it was decisive. The
second row was added after the first showed no gap. For New York the best set cannot be proven, so its gap is unknown.

## What has not been proven

- **The real kill test has not been run.** It needs 200 journeys across 30 real stations checked by people, with at least 98%
  right and none wrongly called accessible. The rehearsal on a made-up city got 200 of 200. On the real New York network,
  224 of 224 answers matched a second, separately written router. Both check the routing, **not whether the station records
  are true**.
- **Nobody has visited a station.** Elevator paths come from MTA's inventory and from 2021 maps by Data Clinic. Paths worked
  out rather than documented are labelled `inferred`.
  They matter: in the full October to December report, 253,235 of the 403,602 restored journeys use at least one.
- **Ridership means all riders.** It is only a stand-in for disabled riders' demand, which may look quite different.
- **A removed outage notice does not prove a repair.** The archive shows only that the notice went away.
- **Unknown stays unknown.** With every elevator working, 29% of the morning's trips are step-free on record, 65% are not and 6%
  cannot be told from the records. Unknown is never counted as accessible, so some good repairs may be undervalued.
- Assumed: 90 seconds per elevator ride, 60 seconds to change trains, a timetable that runs as printed, one October Wednesday's
  ridership for every day, and no change in elevators during a journey. Every repair costs the same.
- Not tested: other browsers than Chrome, screen readers, other cities, other hours.

## Try it

Python 3 and numpy. Tested on Python 3.15 only.

```bash
python3 -m unittest
python3 -m accessworks replay fixtures/harbor.json --from 2030-01-01 --to 2030-01-10 --budget 4 --outdir out/harbor
```

Open `out/harbor/index.html`. Harbor City is made up and small enough to check by hand. Every number on the page opens to the
journeys, outages and station links behind it, and `plan.csv` holds them all.

For New York, `python3 tools/fetch_nyc.py` lists each source file, its size and licence, and downloads only with `--yes`
(`pip install pyarrow` is needed to convert the outage files with `tools/parquet_to_csv.py`). Then:

```bash
python3 -m accessworks nyc data/nyc --date 2026-11-04 --hours 8 --out out/nyc.json
python3 -m accessworks replay out/nyc.json --from 2026-10-05 --to 2026-12-30 --weekdays --budget 10 --outdir out/nyc
```

The second command took 8.5 minutes on an 8-core laptop and wrote about 385 MB, because it lists every journey behind every
number. One week with `--budget 3` is much quicker.

| To repeat | Run | Result file |
|---|---|---|
| New York comparison | `tools/nyc_holdout.py` | `docs/nyc_holdout.json` |
| Checks made after seeing it | `tools/nyc_followup.py` | `docs/nyc_followup.json` |
| Made-up cities | `tools/killtest.py` | `docs/killtest.json` |
| Gap to the best set | `tools/gap.py` | `docs/gap.json` |

## How it works

1. **Network.** Streets, mezzanines and platforms joined by elevators, ramps, level paths, stairs or `unknown`.
2. **Journeys.** For each origin, destination and departure, the earliest arrival by timetable using no stairs. It is worked out
   twice, trusting only known links and then hoping the unknown ones are fine. That gives accessible, unknown or impossible.
3. **Cost of an outage.** Riders whose journey is lost, and extra minutes for those who can still go another way.
4. **Choosing.** Repairs are valued as sets, never added up one by one. Groups worth trying come from the routes people would
   take if everything worked. For up to 20 candidates an exact search proves the best set.

[SPEC.md](SPEC.md) has the full rules. The test oracle in `tests/oracle.py` was written separately and before the engine.

## Earlier work

Others have ranked New York's elevators:
[mta-subway-outage-study](https://github.com/madhuradbhonsale99/mta-subway-outage-study) by hours out times station entries,
[FlowOps](https://vangelvega.github.io) by step-free access lost, and [Data Clinic](https://github.com/tsdataclinic/mta) by each
elevator's place in the network. AccessWorks adds whole timetabled journeys between real origins and destinations, repairs valued
as sets, and scoring on later outages.

## Data

No source data is in this repository, only results computed from it. MTA timetable, station, elevator and ridership data come
from the [MTA](https://www.mta.info/developers) and [data.ny.gov](https://data.ny.gov). The outage archive is by Transit Lab
(CC BY 4.0), converted and filtered here. Station maps are by Data Clinic at Two Sigma (Apache-2.0). None of them endorse this
project, and nothing here should be taken as MTA's own statement of what is accessible.

Built by Claude and Cursor's agent.
