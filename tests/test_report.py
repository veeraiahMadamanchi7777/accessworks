import csv
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from accessworks.model import load_network
from accessworks.report import build_report, write_report

ROOT = Path(__file__).parent.parent
FILE = ROOT / "fixtures" / "harbor.json"
DAYS = [date(2030, 1, d) for d in range(1, 11)]


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = build_report(load_network(FILE), DAYS, 4)

    def test_totals_by_hand(self):
        # 900 riders x 10 days. F-G 300 impossible, F-H 200 unknown. Lost: 250 x 10 (A) + 80 (E-F)
        self.assertEqual(self.rep["totals"], dict(riders=9000, accessible_when_all_work=8500,
                                                  not_accessible_even_then=300, unknown_even_then=200, lost=2580))

    def test_plans(self):
        by = {p["budget"]: p for p in self.rep["plans"]}
        self.assertEqual(sorted(by), [1, 2, 3, 4])
        self.assertEqual([by[k]["restored"] for k in (1, 2, 3, 4)], [950, 2020, 2580, 2880])
        self.assertEqual(by[2]["comparison"]["exact"], 2020)
        # busiest first: C 350 (C3, twin working, no gain), then A 250 with longest outage first: A1
        self.assertEqual(by[2]["comparison"]["busiest_station"], 950)
        # longest first: A1 and C3 tie at 10 days with proposed G9
        self.assertEqual(by[2]["comparison"]["longest_outage"], 950)

    def test_every_step_is_the_sum_of_its_rows(self):
        demand = {d["id"]: d["riders"] for d in json.loads(FILE.read_text())["demand"]}
        for p in self.rep["plans"]:
            self.assertEqual(sum(s["restored"] for s in p["steps"]), p["restored"])
            for s in p["steps"]:
                self.assertEqual(sum(r["restored"] for r in s["rows"]), s["restored"])
                self.assertTrue(all(r["restored"] == demand[r["demand"]] * r["days"] for r in s["rows"]))

    def test_together(self):
        first = next(p for p in self.rep["plans"] if p["budget"] == 2)["steps"][0]
        self.assertEqual(([e["id"] for e in first["elevators"]], first["together"]), (["A1", "A2"], True))
        self.assertEqual(first["alone"], {"A1": 950, "A2": 0})

    def test_caveats(self):
        text = " ".join(self.rep["caveats"]).lower()
        for word in ("made-up", "stand-in", "not travel advice", "notice", "unknown"):
            self.assertIn(word, text)

    def test_files(self):
        with tempfile.TemporaryDirectory() as t:
            write_report(self.rep, Path(t))
            self.assertEqual(json.loads((Path(t) / "plan.json").read_text()), json.loads(json.dumps(self.rep)))
            page = (Path(t) / "index.html").read_text()
            self.assertNotRegex(page, r'(src|href)="https?://')
            self.assertIn("Harbor City", page)
            self.assertTrue(list(csv.DictReader(open(Path(t) / "plan.csv"))))

    def test_hostile_names_stay_text(self):
        raw = json.loads(FILE.read_text())
        raw["name"] = '</script><img src=x onerror=alert(1)>'
        from accessworks.model import network_from_dict
        with tempfile.TemporaryDirectory() as t:
            write_report(build_report(network_from_dict(raw), DAYS[:2], 1), Path(t))
            self.assertNotIn("</script><img", (Path(t) / "index.html").read_text())


class CommandLine(unittest.TestCase):
    def run_it(self, *a):
        return subprocess.run([sys.executable, "-m", "accessworks", *a], cwd=ROOT, capture_output=True, text=True)

    def test_impact(self):
        p = self.run_it("impact", str(FILE), "--out", "A1,A2")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("250", p.stdout)

    def test_user_errors_are_one_line(self):
        for a in (["impact", "missing.json", "--out", "A1"], ["impact", str(FILE), "--out", "ZZ9"],
                  ["replay", str(FILE), "--from", "2030-01-10", "--to", "2030-01-01", "--budget", "2", "--outdir", "out/x"]):
            p = self.run_it(*a)
            self.assertEqual((p.returncode, len(p.stderr.strip().splitlines())), (2, 1), p.stderr)


if __name__ == "__main__":
    unittest.main()
