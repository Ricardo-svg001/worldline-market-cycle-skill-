import csv
import json
import math
import subprocess
import sys
import tempfile
import unittest
from datetime import date,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from cycles import Point, Cycle, normalize, date_value, cycles, completed_in, summarize, wilson, check_freq, recommend

def pts(values):
    return [Point(date(2000,1,1)+timedelta(days=i),v) for i,v in enumerate(values)]

class TestCycle(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(date_value("79/01/04"),date(1990,1,4))
        self.assertEqual(date_value("01/02/1975"),date(1975,1,2))
        self.assertEqual(date_value("2020-03-23"),date(2020,3,23))
    def test_symmetric_extrema(self):
        p=pts([120,90,80,100,99,130,104,75,94,150,120,110])
        records,current=cycles(p,.2); eligible=completed_in(records,p[0].day,p[-1].day)
        bulls=[x for x in eligible if x.kind=="bull"]
        self.assertEqual([(x.start.close,x.end.close) for x in bulls],[(80,130),(75,150)])
        for x in eligible:
            subset=[r.close for r in p if x.start.day<=r.day<=x.end.day]
            self.assertIn(x.start.close,(min(subset),max(subset)))
            self.assertIn(x.end.close,(min(subset),max(subset)))
            self.assertGreater(x.end_confirm,x.end.day)
        self.assertEqual(current["kind"],"bear")
        self.assertEqual(len(completed_in(records,p[0].day,p[5].day)),0)
    def test_early_left_and_open(self):
        p=pts([100,130,104,80,100,120,119])
        r,open_cycle=cycles(p,.2)
        self.assertTrue(r[0].left_censored)
        self.assertFalse(any(c.kind=="bull" for c in completed_in(r,p[0].day,p[-1].day)))
        self.assertEqual(open_cycle["kind"],"bull")
    def test_mean_sd_ci(self):
        a=pts([100,125,150,200])
        r=[Cycle("bull",a[0],x,x.day,x.day+timedelta(days=1)) for x in a[1:]]
        s=summarize(r,"bull",.95)
        self.assertAlmostEqual(s["mean"],175/3)
        self.assertAlmostEqual(s["sd"],38.188130792358)
        self.assertAlmostEqual(s["mean_ci"][1],153.197,places=2)
        self.assertEqual(s["levels"][0]["upper_count"],1)
        self.assertGreater(wilson(0,3,.95)[1],0)
        self.assertIsNone(summarize(r[:1],"bull",.95)["sd"])
        self.assertEqual(summarize([],"bull",.95)["count"],0)
    def test_duplicates_frequency(self):
        with self.assertRaises(ValueError):normalize([("2020-01-01",1),("2020-01-01",2)])
        p,m=normalize([("2020-01-01",1),("2020-01-01",1),("2020-01-02",0),("2020-01-03",3)])
        self.assertEqual(m,{"invalid_or_missing_rows":1,"identical_duplicates":1})
        self.assertEqual(check_freq(p)["median_calendar_gap"],2)
    def test_cli_report(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);p=d/"fixture.csv"
            with p.open("w") as f:
                w=csv.writer(f);w.writerow(["Date","Close"]);w.writerows((x.day,x.close) for x in pts([130,90,80,100,150,120,90,75,95,130,104,80]))
            script=Path(__file__).resolve().parents[1]/"scripts/cycles.py"
            subprocess.run([sys.executable,str(script),"discover","--provider","csv","--symbol","SYNTH","--basis","price","--input",str(p),"--out",str(d/"data")],check=True,capture_output=True)
            subprocess.run([sys.executable,str(script),"analyze","--input",str(d/"data/prices.csv"),"--label","Synthetic","--out",str(d/"report")],check=True,capture_output=True)
            s=json.loads((d/"report/summary.json").read_text())
            self.assertEqual(s["models"]["0.2"]["stats"]["bull"]["count"],2)
            for n in ("report.html","cycles.csv","overview.png","returns.png","distribution.png","tail-probabilities.png"):
                self.assertGreater((d/"report"/n).stat().st_size,100)
if __name__=="__main__":unittest.main()
