"""The New York loader on tiny made-up files that use the documented column names. No real data involved."""
import csv
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from accessworks.model import network_from_dict
from accessworks.nyc import build
from accessworks.router import Router

GTFS = {
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "WK,1,1,1,1,1,0,0,20260101,20261231\nSA,0,0,0,0,0,1,0,20260101,20261231\n"
                    "OLD,1,1,1,1,1,0,0,20250101,20251231\nSP,0,0,0,0,0,0,0,20260101,20261231\n",
    "calendar_dates.txt": "service_id,date,exception_type\nWK,20261111,2\nSP,20261111,1\n",
    "routes.txt": "route_id,route_short_name\n1,1\n2,2\n",
    "trips.txt": "route_id,service_id,trip_id,direction_id\n1,WK,n1,0\n1,WK,n2,0\n1,WK,s1,1\n2,WK,x1,0\n1,SA,sat,0\n"
                 "1,OLD,old,0\n1,SP,hol,0\n1,WK,late,0\n",
    "stop_times.txt": "trip_id,stop_id,arrival_time,departure_time,stop_sequence\n" + "".join(
        f"{t},{s},{a},{a},{i}\n" for t, rows in {
            # rows out of order in the file on purpose for n1
            "n1": [("103N", "08:20:00", 3), ("101N", "08:10:00", 1), ("102N", "08:15:00", 2)],
            "n2": [("101N", "08:40:00", 1), ("102N", "08:40:00", 2), ("103N", "08:50:00", 3)],
            "s1": [("103S", "08:30:00", 1), ("102S", "08:35:00", 2), ("101S", "08:40:00", 3)],
            "x1": [("201N", "08:30:00", 1), ("202N", "08:36:00", 2)],
            "sat": [("101N", "08:11:00", 1), ("103N", "08:12:00", 2)],
            "old": [("101N", "08:11:00", 1), ("103N", "08:12:00", 2)],
            "hol": [("101N", "08:12:00", 1), ("103N", "08:30:00", 2)],
            "late": [("101N", "25:10:00", 1), ("103N", "25:20:00", 2)]}.items() for s, a, i in rows),
}
# complex 10 = stations 1 and 5 (a transfer complex); 2, 3, 4 stand alone
STATIONS = [("101", 1, 10, "First Av", 1, 1, 1), ("201", 5, 10, "First Av", 1, 1, 1), ("102", 2, 2, "Middle St", 0, 0, 0),
            ("103", 3, 3, "Third Pl", 2, 1, 0), ("202", 4, 4, "Ramp End", 1, 1, 1)]
STRUCTURE = {"202": "At Grade"}
A = "equipment_code elevator_or_escalator station_mrn station_complex_mrn ada_compliant street_access elevator_direction_serviced elevator_mezzanine_1_access elevator_mezzanine_2_access elevator_platform_access elevator_loading_class notes".split()
ASSETS = [("EL1", "Elevator", "001", 10, "YES", "YES", "", "+", "-", "-", "Passenger"),
          ("EL2", "Elevator", 1, 10, "YES", "NO", "Both", "+", "-", "+", "Passenger"),
          ("EL3", "Elevator", 3, 3, "YES", "YES", "Northbound", "-", "-", "+", "Passenger"),
          ("EL4", "Elevator", 5, 10, "YES", "YES", "", "-", "-", "+", "Passenger"),     # direction missing
          ("EL9", "Elevator", 2, 2, "NO", "YES", "Both", "-", "-", "+", "Passenger"),   # not on a step-free path
          ("ES1", "Escalator", 1, 10, "NO", "YES", "Both", "+", "-", "+", "Passenger")]
OD = [(10, 3, 8, 12.0), (3, 10, 8, 6.0), (10, 2, 8, 5.0), (10, 4, 8, 4.0), (10, 10, 8, 9.0), (10, 99, 8, 7.0), (10, 3, 9, 100.0)]
O = "observed_at event equipment equipment_type ada is_upcoming outage_start".split()
OUT = [("2026-11-02 05:00:00", "baseline", "EL1", "EL", "true", "false", "11/01/2026 10:00:00 AM"),
       ("2026-11-03 05:00:00", "baseline", "EL1", "EL", "true", "false", "11/01/2026 10:00:00 AM"),
       ("2026-11-03 17:30:00", "removed", "EL1", "EL", "true", "false", "11/01/2026 10:00:00 AM"),
       ("2026-11-02 05:00:00", "baseline", "EL3", "EL", "true", "false", "11/01/2026 11:00:00 PM"),  # vanishes over midnight
       ("2026-11-03 12:00:00", "added", "EL2", "EL", "true", "false", "11/03/2026 06:00:00 AM"),     # never removed
       ("2026-11-03 12:00:00", "added", "EL4", "EL", "true", "true", "12/03/2026 06:00:00 AM"),      # planned, not begun
       ("2026-11-03 12:00:00", "added", "EL77", "EL", "true", "false", "11/03/2026 06:00:00 AM"),    # no such elevator
       ("2026-11-03 12:00:00", "added", "ES1", "ES", "false", "false", "11/03/2026 06:00:00 AM")]


def write(folder):
    with zipfile.ZipFile(folder / "gtfs_subway.zip", "w") as z:
        for k, v in GTFS.items():
            z.writestr(k, v)

    def table(name, head, rows):
        with open(folder / name, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)
    table("stations.csv", "gtfs_stop_id station_id complex_id stop_name ada ada_northbound ada_southbound structure daytime_routes north_direction_label south_direction_label gtfs_latitude gtfs_longitude".split(),
          [(*s, STRUCTURE.get(s[0], "Subway"), s[0][0], "Uptown", "Downtown", 40.7 + i / 100, -73.9) for i, s in enumerate(STATIONS)])
    table("assets.csv", A, [(*a, "") for a in ASSETS])
    table("od.csv", "origin_station_complex_id destination_station_complex_id hour_of_day estimated_average_ridership".split(), OD)
    table("outages.csv", O, OUT)


class Loader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        write(cls.dir)
        cls.raw, cls.report = build(cls.dir, date(2026, 11, 4), hours=(8,), departures_per_hour=2)
        cls.net = network_from_dict(cls.raw)
        cls.r = Router(cls.net)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def status(self, o, d, out=()):
        i = next(x["id"] for x in self.raw["demand"] if (x["origin"], x["destination"]) == (o, d) and x["depart"] == 8 * 3600 + 900)
        res = self.r.evaluate(out)
        return res.status[i], res.minutes[i]

    def test_not_made_up(self):
        self.assertIs(self.raw["made_up"], False)

    def test_only_trips_on_the_date(self):
        self.assertEqual({t["id"] for t in self.raw["trips"]}, {"n1", "n2", "s1", "x1"})
        holiday, _ = build(self.dir, date(2026, 11, 11))
        self.assertEqual({t["id"] for t in holiday["trips"]}, {"hol"})

    def test_zero_time_hop_removed_and_counted(self):
        n2 = next(t for t in self.raw["trips"] if t["id"] == "n2")
        self.assertEqual([s["platform"] for s in n2["stops"]], ["101N", "103N"])
        self.assertEqual(self.report["zero_time_stops_removed"], 1)

    def test_demand(self):
        got = sorted((d["origin"], d["destination"], d["depart"], d["riders"]) for d in self.raw["demand"])
        h = 8 * 3600
        self.assertEqual(got, sorted((o, d, h + t, n) for o, d, n in
                                     [("10", "3", 6), ("3", "10", 3), ("10", "2", 2.5), ("10", "4", 2)] for t in (900, 2700)))
        self.assertEqual((self.report["riders_same_complex_dropped"], self.report["riders_unknown_complex_dropped"]), (9, 7))

    def test_step_free_answers(self):
        # leave 08:15; First Av two lifts 3 min, train 08:40, Third Pl 08:50, one lift 1.5 min
        self.assertEqual(self.status("10", "3"), ("accessible", 36.5))
        for e in ("EL1", "EL2", "EL3"):
            self.assertNotEqual(self.status("10", "3", {e})[0], "accessible")
        self.assertEqual(self.status("3", "10")[0], "impossible")   # Third Pl southbound is flagged 0: stairs
        self.assertEqual(self.status("10", "2")[0], "impossible")   # Middle St: stairs, EL9 does not count
        # only route is station 5's platform, whose lift has no recorded direction
        self.assertEqual(self.status("10", "4")[0], "unknown")

    def test_ramp_is_labelled_inferred(self):
        l = [x for x in self.raw["links"] if x["to"].startswith("202") or x["from"].startswith("202")]
        self.assertEqual({(x["kind"], x["evidence"]) for x in l}, {("ramp", "inferred")})

    def test_sources_present(self):
        for k in ("links", "elevators", "demand", "outages"):
            self.assertTrue(all(x["source"] for x in self.raw[k]), k)

    def test_outages(self):
        got = {o["elevator"]: (o["start"], o["end"], o["end_kind"]) for o in self.raw["outages"]}
        self.assertEqual(got, {
            "EL1": ("2026-11-01T10:00:00", "2026-11-03T12:30:00", "notice_removed"),  # 17:30 UTC, winter time
            "EL3": ("2026-11-01T23:00:00", "2026-11-03T00:00:00", "notice_removed"),  # missing from the 05:00 UTC baseline
            "EL2": ("2026-11-03T06:00:00", None, "open")})
        self.assertEqual(self.report["outages_unknown_elevator"], 1)


class Mapping(unittest.TestCase):
    """Awkward cases seen in the real inventory, rebuilt with made-up stations."""

    def build(self, stations, assets, paths=None, routes=None):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            write(d)
            head = "gtfs_stop_id station_id complex_id stop_name ada ada_northbound ada_southbound structure daytime_routes north_direction_label south_direction_label gtfs_latitude gtfs_longitude".split()
            with open(d / "stations.csv", "w", newline="") as f:
                csv.writer(f).writerows([head, *[(*s, "Queens Plaza", "Downtown and Brooklyn", 40.7, -73.9) for s in stations]])
            with open(d / "assets.csv", "w", newline="") as f:
                csv.writer(f).writerows([A, *assets])
            if paths:
                with open(d / "paths.csv", "w", newline="") as f:
                    csv.writer(f).writerows(["station_name from from_type to to_type".split(), *paths])
            raw, self.report = build(d, date(2026, 11, 4))
            network_from_dict(raw)
            return raw

    REST = [("102", 2, 2, "Middle St", 0, 0, 0, "Subway", "1"), ("202", 4, 4, "Ramp End", 1, 1, 1, "At Grade", "2")]

    def between(self, raw, a, b):
        return {(l["kind"], l["elevator"], l["evidence"]) for l in raw["links"] if {l["from"], l["to"]} == {a, b}}

    def test_elevator_filed_under_a_sister_station_is_not_a_ramp(self):
        raw = self.build([("101", 1, 10, "Hub", 1, 1, 1, "Subway", "1"), ("201", 5, 10, "Hub", 1, 1, 1, "Open Cut", "2"),
                          ("103", 3, 3, "Third Pl", 1, 1, 1, "Subway", "1"), *self.REST],
                         [("EL2", "Elevator", 1, 10, "YES", "YES", "Both", "-", "-", "+", "Passenger", "Street to platform")])
        self.assertEqual({k for k, _, _ in self.between(raw, "5.street", "201N")}, {"unknown"})
        # flagged accessible, underground, no elevator on file: unknown, not a ramp
        self.assertEqual({k for k, _, _ in self.between(raw, "3.street", "103N")}, {"unknown"})

    def test_notes_settle_impossible_landings(self):
        st = [("101", 1, 10, "Hub", 1, 1, 1, "Elevated", "1"), ("201", 5, 11, "X", 0, 0, 0, "Subway", "2"),
              ("103", 3, 3, "Third Pl", 0, 0, 0, "Subway", "1"), *self.REST]
        raw = self.build(st, [
            ("EL1", "Elevator", 1, 10, "YES", "YES", "Both", "+", "-", "-", "Passenger", "Main St (NE corner) to mezzanine"),
            # fields claim street, mezzanine and platform; the notes say it starts at the mezzanine
            ("EL2", "Elevator", 1, 10, "YES", "YES", "Northbound", "+", "-", "+", "Passenger", "Mezzanine to platform for uptown"),
            ("EL3", "Elevator", 1, 10, "YES", "YES", "Southbound", "-", "-", "+", "Passenger", "Street (NW corner) to downtown platform")])
        self.assertEqual(self.between(raw, "1.street", "101N"), set())
        self.assertEqual(self.between(raw, "1.mezzanine", "101N"), {("elevator", "EL2", "inferred")})
        self.assertEqual(self.between(raw, "1.street", "101S"), {("elevator", "EL3", "documented")})
        self.assertEqual(self.between(raw, "101N", "101S"), set())

    def test_complex_uses_data_clinic_paths(self):
        st = [("101", 1, 10, "Hub", 1, 1, 1, "Subway", "1"), ("201", 5, 10, "Hub", 1, 1, 1, "Subway", "2"),
              ("103", 3, 3, "Third Pl", 0, 0, 0, "Subway", "1"), *self.REST]
        e = "Elevator"
        raw = self.build(st, [
            ("EL1", e, 1, 10, "YES", "YES", "Both", "+", "-", "-", "Passenger", ""),
            ("EL2", e, 1, 10, "YES", "NO", "Both", "+", "-", "+", "Passenger", "")],
            [("Hub St", "EL1", e, "Hub St", "Street"), ("Hub St", "EL1", e, "Mezzanine", "Mezzanine"),
             ("Hub St", "Mezzanine", "Mezzanine", "EL2", e), ("Hub St", "pid_1", "Platform", "EL2", e),
             ("Hub St", "Mezzanine", "Mezzanine", "EL999", e), ("Hub St", "pid_9", "Platform", "EL999", e),
             ("Hub St", "pid_2", "Platform", "Mezzanine", "Mezzanine"),
             ("Hub St", "pid_1", "Platform", "1-north", "Train"), ("Hub St", "pid_1", "Platform", "1-brooklyn", "Train"),
             ("Hub St", "pid_2", "Platform", "2-queens", "Train"), ("Hub St", "pid_2", "Platform", "2-xyzzy", "Train")])
        self.assertEqual({s["platform"] for t in raw["trips"] for s in t["stops"] if t["line"] == "1" and s["platform"][:2] in ("10", "10")} & {"101N", "101S"}, set())
        used = {(t["id"], t["stops"][0]["platform"]) for t in raw["trips"]}
        self.assertIn(("n1", "10:pid_1"), used)
        self.assertIn(("x1", "10:pid_2"), used)
        self.assertEqual({t["stops"][-1]["platform"] for t in raw["trips"] if t["id"] == "s1"}, {"10:pid_1"})
        self.assertNotIn("EL999", {x["id"] for x in raw["elevators"]})
        r = Router(network_from_dict(raw))
        # from Ramp End nothing runs back, so check the way in: Hub to Ramp End uses the first lift and a level passage
        i = next(d["id"] for d in raw["demand"] if (d["origin"], d["destination"]) == ("10", "4"))
        self.assertEqual(r.evaluate(()).status[i], "accessible")
        self.assertEqual(r.trace(i, ())["elevators"], ["EL1"])
        self.assertTrue(r.trace(i, ())["relies_on_inferred"])
        self.assertNotEqual(r.evaluate({"EL1"}).status[i], "accessible")

    def test_local_and_express_platforms_are_not_merged(self):
        # line 2 also calls at stop 101N on trip "x9"; the graph puts line 1 and line 2 on different platforms
        e = "Elevator"
        GTFS["trips.txt"] += "2,WK,x9,0\n"
        GTFS["stop_times.txt"] += "x9,101N,08:31:00,08:31:00,1\nx9,103N,08:45:00,08:45:00,2\n"
        try:
            raw = self.build([("101", 1, 10, "Hub", 1, 1, 1, "Subway", "1 2"), ("103", 3, 3, "Third Pl", 0, 0, 0, "Subway", "1"), *self.REST],
                [("EL1", e, 1, 10, "YES", "YES", "Both", "-", "-", "+", "Passenger", "")],
                [("Hub St", "EL1", e, "Hub St", "Street"), ("Hub St", "pid_1", "Platform", "EL1", e),
                 ("Hub St", "pid_1", "Platform", "1-north", "Train"), ("Hub St", "pid_1", "Platform", "1-south", "Train"),
                 ("Hub St", "Passage", "Mezzanine", "pid_1", "Platform"),
                 ("Hub St", "Passage", "Mezzanine", "pid_2", "Platform"), ("Hub St", "pid_2", "Platform", "2-north", "Train")])
        finally:
            GTFS["trips.txt"] = GTFS["trips.txt"].replace("2,WK,x9,0\n", "")
            GTFS["stop_times.txt"] = GTFS["stop_times.txt"].replace("x9,101N,08:31:00,08:31:00,1\nx9,103N,08:45:00,08:45:00,2\n", "")
        first = {t["id"]: t["stops"][0]["platform"] for t in raw["trips"]}
        self.assertEqual((first["n2"], first["x9"]), ("10:pid_1", "10:pid_2"))

    MID = [("101", 1, 1, "First Av", 0, 0, 0, "Subway", "1"), ("102", 2, 2, "Middle St", 1, 1, 1, "Subway", "1"),
           ("103", 3, 3, "Third Pl", 0, 0, 0, "Subway", "1"), ("202", 4, 4, "Ramp End", 1, 1, 1, "At Grade", "2"),
           ("201", 5, 5, "Other", 0, 0, 0, "Subway", "2")]

    def test_a_backup_elevator_is_not_invented(self):
        # MTA's direction field says "Both" for each; the notes say each serves one side
        raw = self.build(self.MID, [
            ("EL1", "Elevator", 2, 2, "YES", "YES", "Both", "-", "-", "+", "Passenger", "Main St (NE corner) to Third Pl-bound platform"),
            ("EL2", "Elevator", 2, 2, "YES", "YES", "Both", "-", "-", "+", "Passenger", "Main St (SW corner) to First Av-bound platform")])
        self.assertEqual(self.between(raw, "2.street", "102N"), {("elevator", "EL1", "inferred")})
        self.assertEqual(self.between(raw, "2.street", "102S"), {("elevator", "EL2", "inferred")})
        self.assertEqual(self.between(raw, "102N", "102S"), set())

    def test_direction_field_against_notes_is_unknown(self):
        raw = self.build(self.MID, [("EL1", "Elevator", 2, 2, "YES", "YES", "Northbound", "-", "-", "+", "Passenger",
                                     "Main St to First Av-bound platform")])
        self.assertEqual({(k, e) for k, e, _ in self.between(raw, "2.street", "102N")}, {("unknown", "EL1"), ("unknown", None)})

    def test_graph_against_mta_direction_is_unknown(self):
        e = "Elevator"
        raw = self.build(self.MID, [("EL1", e, 2, 2, "YES", "YES", "Southbound", "-", "-", "+", "Passenger", "")],
                         [("M", "EL1", e, "M", "Street"), ("M", "EL1", e, "pid_1", "Platform"), ("M", "pid_1", "Platform", "1-north", "Train")])
        self.assertIn(("unknown", "EL1", "unknown"), self.between(raw, "2:street:M", "2:pid_1"))
        self.assertNotIn("elevator", {k for k, _, _ in self.between(raw, "2:street:M", "2:pid_1")})

    def test_train_direction_comes_from_the_timetable(self):
        from accessworks.nyc import _train_direction

        class Service:
            later = {("7N", "F"): [dict(stop_name="Roosevelt Island", borough="M"), dict(stop_name="Jamaica-179 St", borough="Q")],
                     ("7S", "F"): [dict(stop_name="Coney Island-Stillwell Av", borough="Bk")]}

            def later_stops(self, stop, line):
                return self.later.get((stop, line), [])
        m = dict(gtfs_stop_id="7", north_direction_label="Last Stop", south_direction_label="Queens")
        for label, want in [("F-queens", "N"), ("F-jamaica", "N"), ("F-coney island", "S"), ("F-manhattan", "N"),
                            ("F-brooklyn", "S"), ("F-north", "N"), ("F-xyzzy", None), ("F", None)]:
            self.assertEqual(_train_direction(label, m, Service()), want, label)


if __name__ == "__main__":
    unittest.main()
