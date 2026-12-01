import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "grohote.html"

for _stream in (sys.stdout, sys.stderr):  # same as check.main(): č/š/emoji on Windows consoles
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def page(today="0.0", jucer="0.2", prekjucer="18.3", mjesec="133.0", ts="17:59 - 28.11.2026."):
    """Minimal page shaped like pljusak.com (incl. the wind block's 'maks. jučer')."""
    return f"""<html><head><title>9.1°C - Šolta, Grohote polje</title></head><body>
<h1>Šolta, Grohote polje<br>{ts}</h1>
<div class="blok">Vjetar m/s<hr />maks. danas <h2>3.6</h2><br>maks. jučer <h2>7.7</h2></div>
<div class="blok"><img alt="oborine">
<br><h2>{today}</h2><br>Oborine danas mm<hr size="1" />jučer <h2>{jucer}</h2><br>prekjučer <h2>{prekjucer}</h2><br>Ovaj mjesec <h2>{mjesec}</h2>
</div>
<div class="blok">Osjet hladnoće <h2>9.1</h2> °C</div></body></html>"""


def reading(jucer, prekjucer=0.0, month=0.0, today_mm=0.0, ts=datetime(2026, 6, 3, 6, 10)):
    return check.Reading(today_mm, jucer, prekjucer, month, ts)


class ParserTests(unittest.TestCase):
    def test_fixture_values(self):
        r = check.parse_station(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(r.today_mm, 0.0)
        self.assertEqual(r.yesterday_mm, 0.0)
        self.assertEqual(r.day_before_mm, 0.0)
        self.assertEqual(r.month_mm, 133.0)
        self.assertEqual(r.station_time, datetime(2026, 11, 30, 16, 19))

    def test_distinct_values_not_confused_with_wind_block(self):
        r = check.parse_station(page())
        self.assertEqual((r.today_mm, r.yesterday_mm, r.day_before_mm, r.month_mm),
                         (0.0, 0.2, 18.3, 133.0))
        self.assertEqual(r.station_time, datetime(2026, 11, 28, 17, 59))

    def test_comma_decimals(self):
        r = check.parse_station(page(jucer="1,5", prekjucer="18,3", mjesec="133,0"))
        self.assertEqual((r.yesterday_mm, r.day_before_mm, r.month_mm), (1.5, 18.3, 133.0))

    def test_html_entities(self):
        r = check.parse_station(page().replace("jučer", "ju&#269;er"))
        self.assertEqual((r.yesterday_mm, r.day_before_mm), (0.2, 18.3))

    def test_missing_precipitation_block(self):
        html = FIXTURE.read_text(encoding="utf-8")
        start = html.index('alt="oborine"')
        stripped = html[:start] + html[html.index("</div>", start):]
        with self.assertRaisesRegex(check.CheckError, "Oborine danas"):
            check.parse_station(stripped)

    def test_each_value_is_required(self):
        cases = {
            "jučer": page().replace("jučer <h2>0.2</h2>", ""),
            "prekjučer": page().replace("prekjučer", "xx"),
            "Ovaj mjesec": page().replace("Ovaj mjesec", "Mjesec"),
            "vrijeme": page(ts="--:--"),
        }
        for label, html in cases.items():
            with self.subTest(label), self.assertRaisesRegex(check.CheckError, label):
                check.parse_station(html)

    def test_non_numbers_rejected(self):
        for kw in ({"jucer": "---"}, {"prekjucer": "n/a"}, {"mjesec": ""}, {"today": "-"}):
            with self.subTest(kw), self.assertRaises(check.CheckError):
                check.parse_station(page(**kw))


class DiaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.csv = self.dir / "rain-2026.csv"

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        return self.csv.read_text(encoding="utf-8").splitlines()

    def test_writes_yesterday_and_backfills_day_before(self):
        check.save_diary(self.csv, {date(2026, 4, d): (0.0, "jucer") for d in range(1, 9)})
        res = check.log_rain(reading(1.5, prekjucer=7.0), date(2026, 4, 11), self.dir)
        self.assertEqual(sorted(res.added), [(date(2026, 4, 9), 7.0, "prekjucer"),
                                             (date(2026, 4, 10), 1.5, "jucer")])
        self.assertEqual(self.rows()[-2:], ["2026-04-09,7.0,prekjucer", "2026-04-10,1.5,jucer"])

    def test_idempotent(self):
        check.log_rain(reading(1.5, prekjucer=7.0), date(2026, 4, 3), self.dir)
        first = self.csv.read_bytes()
        res = check.log_rain(reading(1.5, prekjucer=7.0), date(2026, 4, 3), self.dir)
        self.assertEqual(res.added, [])
        self.assertEqual(self.csv.read_bytes(), first)

    def test_never_overwrites(self):
        check.save_diary(self.csv, {date(2026, 4, 1): (3.0, "jucer"),
                                    date(2026, 4, 2): (4.0, "jucer")})
        check.log_rain(reading(99.0, prekjucer=88.0), date(2026, 4, 3), self.dir)
        self.assertEqual(self.rows(), ["date,rain_mm,source",
                                       "2026-04-01,3.0,jucer", "2026-04-02,4.0,jucer"])

    def test_older_gaps_marked_missing(self):
        check.save_diary(self.csv, {date(2026, 4, 1): (0.0, "jucer")})
        check.log_rain(reading(2.0, prekjucer=1.0), date(2026, 4, 6), self.dir)
        self.assertEqual(self.rows()[1:], [
            "2026-04-01,0.0,jucer", "2026-04-02,,missing", "2026-04-03,,missing",
            "2026-04-04,1.0,prekjucer", "2026-04-05,2.0,jucer"])

    def test_season_edges(self):
        # 2 Apr: yesterday 1 Apr logged, 31 Mar (prekjucer) not
        res = check.log_rain(reading(5.0, prekjucer=6.0), date(2026, 4, 2), self.dir)
        self.assertEqual(res.added, [(date(2026, 4, 1), 5.0, "jucer")])
        # 1 Apr and 2 Oct: yesterday out of season, nothing written
        for today in (date(2026, 4, 1), date(2026, 10, 2)):
            self.assertEqual(check.log_rain(reading(1.0), today, self.dir).added, [])
        self.assertFalse((self.dir / "rain-2026.csv").read_text().count("2026-03-31"))

    def test_dry_run_writes_nothing(self):
        check.log_rain(reading(1.0), date(2026, 4, 3), self.dir, dry_run=True)
        self.assertFalse(self.csv.exists())

    def test_sanity_mismatch_note(self):
        check.save_diary(self.csv, {date(2026, 6, d): (1.0, "jucer") for d in range(1, 3)})
        ok = check.log_rain(reading(1.0, prekjucer=1.0, month=4.0, today_mm=1.0),
                            date(2026, 6, 4), self.dir)
        self.assertIsNone(ok.note)  # logged 3.0 vs station 4.0-1.0
        self.csv.unlink()
        check.save_diary(self.csv, {date(2026, 6, d): (1.0, "jucer") for d in range(1, 3)})
        bad = check.log_rain(reading(1.0, prekjucer=1.0, month=9.5, today_mm=0.0),
                             date(2026, 6, 4), self.dir)
        self.assertEqual(bad.note, "za lipanj dnevnik ima 3 L/m², stanica 10 L/m²")

    def test_freshness(self):
        now = datetime(2026, 6, 3, 6, 17)
        check.check_fresh(reading(0, ts=datetime(2026, 6, 3, 6, 10)), now, now.date())
        with self.assertRaises(check.StaleError):
            check.check_fresh(reading(0, ts=datetime(2026, 6, 2, 23, 0)), now, now.date())
        with self.assertRaisesRegex(check.CheckError, "nije današnji"):
            check.check_fresh(reading(0, ts=datetime(2026, 6, 3, 6, 10)), now, date(2026, 6, 4))


# Real 2026 Grohote station data (all other days 0 mm)
RAIN_2026 = {
    5: {5: 1.3, 7: 6.81, 10: 5.11, 11: 3.1, 15: 0.2, 16: 7.9, 19: 1.5},
    6: {1: 2.01, 2: 0.3, 3: 41.1, 30: 4.39},
    7: {1: 0.2, 21: 5.11, 22: 3.51, 26: 0.3},
    8: {25: 0.2},
    9: {10: 0.3, 11: 1.5, 17: 6.4, 25: 18.01},
}


def rain_2026():
    rain = {}
    d = date(2026, 5, 1)
    while d <= date(2026, 9, 30):
        rain[d] = RAIN_2026.get(d.month, {}).get(d.day, 0.0)
        d += timedelta(days=1)
    return rain


class ModelTests(unittest.TestCase):
    def test_2026_regression(self):
        expected = {
            date(2026, 5, 18): ("SKIP", 33.4),
            date(2026, 5, 25): ("WATER", 15.9),
            date(2026, 6, 1): ("WATER", 0.0),
            date(2026, 6, 8): ("WATER", 16.9),
            date(2026, 9, 28): ("WATER", 7.5),
        }
        monday = date(2026, 6, 15)
        while monday <= date(2026, 9, 21):
            expected[monday] = ("WATER", 0.0)
            monday += timedelta(days=7)
        self.assertEqual(len(expected), 20)
        rain = rain_2026()
        for monday, (verdict, store) in sorted(expected.items()):
            with self.subTest(monday=monday):
                s, missing = check.simulate(rain, date(2026, 5, 1), monday - timedelta(days=1))
                self.assertEqual(missing, [])
                self.assertEqual((check.verdict_for(s), round(s, 1)), (verdict, store))

    def test_missing_counts_as_zero(self):
        rain = {date(2026, 4, 1): 10.0}
        s, missing = check.simulate(rain, date(2026, 4, 1), date(2026, 4, 3))
        self.assertEqual(missing, [date(2026, 4, 2), date(2026, 4, 3)])
        self.assertAlmostEqual(s, 60 - 3 * 2.1)

    def test_small_rain_ignored_and_reserve_capped(self):
        s, _ = check.simulate({date(2026, 7, 1): 4.9}, date(2026, 7, 1), date(2026, 7, 1), store=10)
        self.assertAlmostEqual(s, 6.5)
        s, _ = check.simulate({date(2026, 7, 1): 100}, date(2026, 7, 1), date(2026, 7, 1), store=10)
        self.assertAlmostEqual(s, 60 - 3.5)


class ReportTests(unittest.TestCase):
    def report(self, rows, monday, notes=None):
        with tempfile.TemporaryDirectory() as tmp:
            check.save_diary(Path(tmp) / "rain-2026.csv", rows)
            return check.weekly_report(monday, tmp, {"notes": notes or {}})

    def season(self, april_rain=0.0):
        rows = {d: (mm, "jucer") for d, mm in rain_2026().items()}
        rows.update({date(2026, 4, d): (0.0, "jucer") for d in range(1, 31)})
        for d in (10, 20, 30):
            rows[date(2026, 4, d)] = (april_rain, "jucer")
        return rows

    def test_water_with_missing_days_and_sanity_note(self):
        rows = self.season()
        del rows[date(2026, 6, 5)]
        rows[date(2026, 6, 6)] = (None, "missing")
        r = self.report(rows, date(2026, 6, 8),
                        {"2026-06-04": "za lipanj dnevnik ima 1 L/m², stanica 4 L/m²"})
        self.assertEqual((r.title, r.priority, r.tags),
                         ("Masline: ZALIJEVAJ", "high", "droplet"))
        self.assertEqual(r.body.splitlines(), [
            "Tlo se suši, voda od kiše je pri kraju. Ovaj tjedan padala je kiša: 3.6. (41 L/m²).",
            "Kiša ne nadoknađuje ono što masline troše – zalijevaj.",
            "▰▰▱▱▱▱ voda u tlu: 17 od 60 L/m²",
            "⚠️ Stanica nije javila kišu za 2 dana (5.6., 6.6.), računam kao da nije padala.",
            "🔎 Dnevnik kiše ne slaže se sa stanicom (za lipanj dnevnik ima 1 L/m², "
            "stanica 4 L/m²). Provjeri pljusak.com.",
        ])

    def test_water_only_light_showers(self):
        r = self.report(self.season(), date(2026, 7, 6))
        self.assertEqual(r.body.splitlines()[0],
                         "Tlo je suho, voda od kiše je potrošena. Ovaj tjedan samo slaba kiša "
                         "(5 L/m²), koja ispari. Zadnja jača kiša bila je 3.6., prije više od "
                         "mjesec dana.")

    def test_skip_runs_dry_before_next_monday(self):
        r = self.report(self.season(april_rain=80.0), date(2026, 5, 18))
        self.assertEqual((r.title, r.priority, r.tags),
                         ("Masline: NE ZALIJEVAJ", "default", "white_check_mark"))
        self.assertEqual(r.body.splitlines(), [
            "Tlo je još vlažno. Ovaj tjedan padala je kiša: 16.5. (8 L/m²).",
            "⏰ Bez nove kiše zalijevanje treba krenuti oko petka, 22.5. "
            "– ne čekaj idući ponedjeljak.",
            "▰▰▰▱▱▱ voda u tlu: 31 od 60 L/m²",
        ])

    def test_skip_later_and_no_rain_at_all(self):
        rows = {date(2026, 4, 1) + timedelta(days=i): (0.0, "jucer") for i in range(30)}
        r = self.report(rows, date(2026, 4, 6))  # manual notify, early April
        self.assertEqual(r.body.splitlines(), [
            "Tlo je dobro natopljeno. Ovaj tjedan nije bilo kiše. Od 1.4. nije bilo jače kiše.",
            "Bez nove kiše zalijevanje treba krenuti oko ponedjeljka, 20.4.",
            "▰▰▰▰▰▱ voda u tlu: 49 od 60 L/m²",
        ])

    def test_words(self):
        self.assertEqual(check.ago_words(1), "jučer")
        self.assertEqual(check.ago_words(5), "prije 5 dana")
        self.assertEqual(check.ago_words(21), "prije 3 tjedna")
        self.assertEqual(check.ago_words(40), "prije više od mjesec dana")
        self.assertEqual(check.litres(0.4), "0,4 L/m²")
        self.assertEqual(check.litres(41.1), "41 L/m²")
        self.assertEqual(check.gauge(0), "▱▱▱▱▱▱")
        self.assertEqual(check.gauge(60), "▰▰▰▰▰▰")

    def test_ntfy_payload_is_utf8_json(self):
        with mock.patch.object(check, "http_request") as req:
            check.Notifier("topic-x", False).send("Masline: čćšžđ", "tijelo", "high", "droplet")
        sent = req.call_args[0][0]
        self.assertEqual(sent.full_url, "https://ntfy.sh")
        self.assertEqual(json.loads(sent.data.decode("utf-8")),
                         {"topic": "topic-x", "title": "Masline: čćšžđ", "message": "tijelo",
                          "priority": 4, "tags": ["droplet"]})


class ScheduleTests(unittest.TestCase):
    def test_notify_days(self):
        self.assertFalse(check.is_notify_day(date(2026, 5, 11)))
        self.assertFalse(check.is_notify_day(date(2026, 10, 6)))
        self.assertFalse(check.is_notify_day(date(2026, 10, 5)))  # Monday, after season
        self.assertFalse(check.is_notify_day(date(2026, 5, 19)))  # Tuesday
        self.assertTrue(check.is_notify_day(date(2026, 5, 18)))
        self.assertTrue(check.is_notify_day(date(2026, 9, 28)))

    def test_auto_mode_end_to_end(self):
        sent = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(check.Notifier, "send",
                                  lambda self, title, *a, **k: sent.append(title)):
            def run(day, station_time=None):
                sent.clear()
                now = datetime.combine(day, datetime.min.time()) + timedelta(hours=6, minutes=17)
                ts = station_time or now - timedelta(minutes=8)
                args = check.parse_args(["--today", day.isoformat()])
                html = page(jucer="1.0", prekjucer="2.0", ts=f"{ts:%H:%M - %d.%m.%Y}.")
                return check.run(args, now=now, data_dir=tmp, fetch=lambda: html)

            self.assertEqual(run(date(2026, 5, 11)), 0)
            self.assertEqual(sent, [])                      # Monday before 15 May: log only
            self.assertEqual(run(date(2026, 5, 18)), 0)
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0].startswith("Masline: "))
            self.assertEqual(run(date(2026, 9, 28)), 0)
            self.assertEqual(len(sent), 1)
            self.assertEqual(run(date(2026, 10, 6)), 0)
            self.assertEqual(sent, [])

            # stale station on a Monday: verdict still sent, then one FAILED, exit 1
            day = date(2026, 9, 21)
            self.assertEqual(run(day, station_time=datetime(2026, 9, 20, 12, 0)), 1)
            self.assertEqual(sent, ["Masline: ZALIJEVAJ", "Provjera maslina NIJE USPJELA"])
            self.assertEqual(json.loads((Path(tmp) / "state.json").read_text())["stale_warned"],
                             "2026-09-21")
            self.assertEqual(run(day, station_time=datetime(2026, 9, 20, 12, 0)), 1)
            self.assertEqual(sent, ["Masline: ZALIJEVAJ"])  # warning not repeated same day


if __name__ == "__main__":
    unittest.main()
