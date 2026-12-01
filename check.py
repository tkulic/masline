#!/usr/bin/env python3
"""Weekly olive-watering reminder for Grohote, Solta.

Every morning (Apr-Sep data) it logs yesterday's rain from the pljusak.com station
into data/rain-YYYY.csv. Every Monday (15 May - 30 Sep) it runs a simple soil-water
balance on that diary and pushes WATER or SKIP to ntfy (texts in Croatian).

Standard library only. All decisions are deterministic. See BACKGROUND.md for the why.
"""

import argparse
import csv
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Soil-water model parameters (edit these to tune the decision)
# Units: 1 mm of rain = 1 litre per square metre (L/m2). Messages show L/m2.
# ---------------------------------------------------------------------------
RESERVE_MM = 60.0      # plant-usable water the soil can hold
WATER_BELOW_MM = 20.0  # below this -> WATER (about a week of midsummer use)
MIN_EVENT_MM = 5.0     # daily rain below this is ignored (evaporates)
EFFECTIVE = 0.8        # share of bigger rain that reaches the roots
# olive water use = 0.55 x mean reference evapotranspiration for Grohote, 2023-2026
USE_MM_PER_DAY = {4: 2.1, 5: 2.5, 6: 3.2, 7: 3.5, 8: 3.0, 9: 2.3}

# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------
SEASON_START = (4, 1)    # first day logged / model starts with a full reserve
SEASON_END = (9, 30)     # last day logged
NOTIFY_START = (5, 15)   # first Monday message on or after this date
NOTIFY_END = (9, 30)     # last Monday message on or before this date
NOTIFY_WEEKDAY = 0       # Monday

# ---------------------------------------------------------------------------
# Station, network and checks
# ---------------------------------------------------------------------------
STATION_URL = "https://pljusak.com/meteo.php?stanica=grohote"
STATION_LABEL = "Grohote polje"   # text right before the update timestamp
STATION_NAME = "Grohote"          # used in messages
USER_AGENT = ("olive-watering-checker/1.0 "
              "(personal irrigation reminder; one request per day; python-urllib)")
HTTP_TIMEOUT_S = 30
HTTP_RETRIES = 1
RETRY_DELAY_S = 10
STALE_AFTER = timedelta(hours=6)
SANITY_TOLERANCE_MM = 2.0
NTFY_SERVER = "https://ntfy.sh"
NTFY_PRIORITY = {"default": 3, "high": 4}

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
STATE_FILE = "state.json"
ONE_DAY = timedelta(days=1)

# ---------------------------------------------------------------------------
# Croatian wording for the phone
# ---------------------------------------------------------------------------
TITLE_WATER = "Masline: ZALIJEVAJ"
TITLE_SKIP = "Masline: NE ZALIJEVAJ"
TITLE_FAILED = "Provjera maslina NIJE USPJELA"
TITLE_TEST = "Masline: test"
BODY_TEST = "Test provjere maslina. Obavijesti stižu na mobitel."
MONTH_NOM = ["siječanj", "veljača", "ožujak", "travanj", "svibanj", "lipanj",
             "srpanj", "kolovoz", "rujan", "listopad", "studeni", "prosinac"]
MONTH_LOC = ["siječnju", "veljači", "ožujku", "travnju", "svibnju", "lipnju",
             "srpnju", "kolovozu", "rujnu", "listopadu", "studenom", "prosincu"]
WEEKDAY_GEN = ["ponedjeljka", "utorka", "srijede", "četvrtka", "petka", "subote", "nedjelje"]


class CheckError(Exception):
    """Any problem that should end in a 'Provjera maslina nije uspjela' message."""


class StaleError(CheckError):
    def __init__(self, station_time):
        self.station_time = station_time
        super().__init__(f"Stanica {STATION_NAME} ne šalje podatke od "
                         f"{station_time:%H:%M %d.%m.%Y}.")


# ---------------------------------------------------------------------------
# Time and formatting helpers (Europe/Zagreb without tz data: EU summer-time rule)
# ---------------------------------------------------------------------------
def _last_sunday(year, month):
    d = date(year, month + 1, 1) - ONE_DAY
    return d - timedelta(days=(d.weekday() - 6) % 7)


def zagreb_now(utc_now=None):
    """Current local time in Croatia as a naive datetime."""
    utc = (utc_now or datetime.now(timezone.utc)).replace(tzinfo=None)
    dst_start = datetime.combine(_last_sunday(utc.year, 3), datetime.min.time()) + timedelta(hours=1)
    dst_end = datetime.combine(_last_sunday(utc.year, 10), datetime.min.time()) + timedelta(hours=1)
    offset = 2 if dst_start <= utc < dst_end else 1
    return utc + timedelta(hours=offset)


def fmt_mm(v):
    """Number for the CSV (decimal point)."""
    return f"{v:.1f}" if round(v, 1) == v else f"{v:.2f}"


def hr_num(v, decimals=1):
    """Number for the phone (Croatian decimal comma)."""
    return f"{v:.{decimals}f}".replace(".", ",")


def hr_mm(v):
    return fmt_mm(v).replace(".", ",")


def hr_day(d):
    return f"{d.day}.{d.month}."


def dana(n):
    """'dan' or 'dana' after a number (1 dan, 2 dana, 5 dana, 21 dan)."""
    return "dan" if n % 10 == 1 and n % 100 != 11 else "dana"


def in_window(d, start, end):
    return (start[0], start[1]) <= (d.month, d.day) <= (end[0], end[1])


def in_season(d):
    return in_window(d, SEASON_START, SEASON_END)


def is_notify_day(d):
    return d.weekday() == NOTIFY_WEEKDAY and in_window(d, NOTIFY_START, NOTIFY_END)


def season_start(year):
    return date(year, *SEASON_START)


def season_end(year):
    return date(year, *SEASON_END)


# ---------------------------------------------------------------------------
# Fetch and parse
# ---------------------------------------------------------------------------
def http_request(req):
    last = None
    for attempt in range(1 + HTTP_RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")
        except (urllib.error.URLError, OSError) as e:
            last = e
            if attempt < HTTP_RETRIES:
                time.sleep(RETRY_DELAY_S)
    raise CheckError(f"zahtjev prema {req.host} nije uspio: {last}")


def fetch_station_page():
    req = urllib.request.Request(STATION_URL, headers={"User-Agent": USER_AGENT})
    return http_request(req)


@dataclass
class Reading:
    today_mm: float
    yesterday_mm: float      # "jucer"
    day_before_mm: float     # "prekjucer"
    month_mm: float          # "Ovaj mjesec"
    station_time: datetime   # local time of last station update


_NUMBER_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def _number(label, token):
    if token is None or not _NUMBER_RE.fullmatch(token):
        raise CheckError(f"stranica: vrijednost za '{label}' je {token!r}, nije broj")
    return float(token.replace(",", "."))


def html_to_text(page):
    page = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", page)
    text = re.sub(r"<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_station(page):
    """Extract the precipitation block and the station timestamp. Strict."""
    text = html_to_text(page)

    anchors = [m.start() for m in re.finditer(r"Oborine danas mm", text)]
    if len(anchors) != 1:
        raise CheckError(f"stranica: očekivan jedan blok 'Oborine danas mm', "
                         f"pronađeno {len(anchors)}")
    start = anchors[0]
    before = text[:start].split()
    today_tok = before[-1] if before else None
    block = text[start:start + 200]

    def after(label_re, label):
        m = re.search(label_re + r"\s+(\S+)", block)
        if not m:
            raise CheckError(f"stranica: '{label}' nedostaje u bloku oborina")
        return _number(label, m.group(1))

    # \b keeps 'jucer' from matching inside 'prekjucer' (and 'maks. jucer' lives in the wind block)
    yesterday = after(r"\bju[čc]er", "jučer")
    day_before = after(r"\bprekju[čc]er", "prekjučer")
    month = after(r"\bOvaj mjesec", "Ovaj mjesec")
    today = _number("Oborine danas", today_tok)

    m = re.search(re.escape(STATION_LABEL)
                  + r"\s+(\d{1,2}):(\d{2})\s*-\s*(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if not m:
        raise CheckError(f"stranica: vrijeme stanice iza '{STATION_LABEL}' nije pronađeno")
    hh, mi, dd, mo, yy = (int(g) for g in m.groups())
    try:
        station_time = datetime(yy, mo, dd, hh, mi)
    except ValueError as e:
        raise CheckError(f"stranica: neispravno vrijeme stanice {m.group(0)!r}: {e}")

    return Reading(today, yesterday, day_before, month, station_time)


# ---------------------------------------------------------------------------
# Rain diary (data/rain-YYYY.csv) and small state file
# ---------------------------------------------------------------------------
FIELDS = ["date", "rain_mm", "source"]
SOURCES = {"jucer", "prekjucer", "missing"}


def diary_path(data_dir, year):
    return Path(data_dir) / f"rain-{year}.csv"


def load_diary(path):
    """{date: (rain_mm or None, source)}. Raises on any malformed line."""
    path = Path(path)
    if not path.exists():
        return {}
    rows = {}
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS:
            raise CheckError(f"{path.name}: zaglavlje mora biti {','.join(FIELDS)}")
        for n, row in enumerate(reader, start=2):
            try:
                d = date.fromisoformat(row["date"])
                src = row["source"]
                if src not in SOURCES:
                    raise ValueError(f"nepoznat izvor {src!r}")
                mm = None if src == "missing" else float(row["rain_mm"])
                if mm is not None and mm < 0:
                    raise ValueError("negativna kiša")
            except (ValueError, TypeError) as e:
                raise CheckError(f"{path.name} redak {n}: {e}")
            if d in rows:
                raise CheckError(f"{path.name} redak {n}: datum {d} se ponavlja")
            rows[d] = (mm, src)
    return rows


def save_diary(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(FIELDS)
        for d in sorted(rows):
            mm, src = rows[d]
            w.writerow([d.isoformat(), "" if mm is None else fmt_mm(mm), src])


def load_state(data_dir):
    path = Path(data_dir) / STATE_FILE
    if not path.exists():
        return {"stale_warned": None, "notes": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise CheckError(f"{STATE_FILE}: {e}")
    state.setdefault("stale_warned", None)
    state.setdefault("notes", {})
    return state


def save_state(data_dir, state):
    path = Path(data_dir) / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                    encoding="utf-8")


@dataclass
class LogResult:
    added: list          # [(date, mm or None, source)]
    note: str = None     # sanity-check mismatch, if any


def check_fresh(reading, now, today):
    age = now - reading.station_time
    if age > STALE_AFTER:
        raise StaleError(reading.station_time)
    if age < -timedelta(hours=1):
        raise CheckError(f"sat stanice ide naprijed: {reading.station_time:%H:%M %d.%m.%Y}")
    if reading.station_time.date() != today:
        raise CheckError(f"datum stanice {reading.station_time.date()} nije današnji ({today})")


def log_rain(reading, today, data_dir, dry_run=False):
    """Write yesterday (jucer), backfill the day before (prekjucer) and mark
    older gaps as missing. Never overwrites an existing row."""
    yesterday = today - ONE_DAY
    day_before = today - 2 * ONE_DAY
    if not in_season(yesterday):
        print(f"log: {yesterday} is outside {SEASON_START}-{SEASON_END}, nothing written")
        return LogResult([])

    path = diary_path(data_dir, yesterday.year)
    rows = load_diary(path)
    added = []

    def add(d, mm, src):
        if d not in rows:
            rows[d] = (mm, src)
            added.append((d, mm, src))

    add(yesterday, reading.yesterday_mm, "jucer")
    if in_season(day_before):
        add(day_before, reading.day_before_mm, "prekjucer")
    d = season_start(yesterday.year)
    while d < day_before:
        add(d, None, "missing")
        d += ONE_DAY

    if added and not dry_run:
        save_diary(path, rows)
    tag = "(dry run) " if dry_run else ""
    gaps = sorted(d for d, mm, src in added if src == "missing")
    if gaps:
        print(f"log: {tag}{len(gaps)} unrecoverable day(s) marked missing: {gaps[0]} .. {gaps[-1]}")
    for d, mm, src in sorted(added):
        if src != "missing":
            print(f"log: {tag}{d} {fmt_mm(mm)} mm [{src}]")
    if not added:
        print(f"log: {yesterday} already in {path.name}, nothing to add")

    return LogResult(added, sanity_note(reading, today, rows))


def sanity_note(reading, today, rows):
    """Compare this month's logged days with the station's month total."""
    if not in_season(today) or today.day < 2:
        return None
    days = [date(today.year, today.month, n) for n in range(1, today.day)]
    if any(d not in rows or rows[d][0] is None for d in days):
        return None  # incomplete month: missing days are reported separately
    logged = sum(rows[d][0] for d in days)
    station = reading.month_mm - reading.today_mm
    print(f"sanity: month {today.month} logged {logged:.1f} mm, "
          f"station month-to-date excl. today {station:.1f} mm")
    if abs(logged - station) > SANITY_TOLERANCE_MM:
        return (f"za {MONTH_NOM[today.month - 1]} dnevnik ima {litres(logged)}, "
                f"stanica {litres(station)}")
    return None


# ---------------------------------------------------------------------------
# Soil-water model
# ---------------------------------------------------------------------------
def use_per_day(month):
    return USE_MM_PER_DAY[min(max(month, min(USE_MM_PER_DAY)), max(USE_MM_PER_DAY))]


def simulate(rain, start, end, store=RESERVE_MM):
    """Run the daily balance from start to end (inclusive).
    rain: {date: mm or None}; absent or None = missing, counted as 0 mm.
    Returns (store at end of `end`, [missing dates])."""
    missing = []
    d = start
    while d <= end:
        mm = rain.get(d)
        if mm is None:
            missing.append(d)
            mm = 0.0
        eff = EFFECTIVE * mm if mm >= MIN_EVENT_MM else 0.0
        store = max(0.0, min(RESERVE_MM, store + eff) - use_per_day(d.month))
        d += ONE_DAY
    return store, missing


def verdict_for(store):
    return "WATER" if store < WATER_BELOW_MM else "SKIP"


def last_event(rain, start, end):
    """Most recent day in [start, end] with rain >= MIN_EVENT_MM, as (date, mm)."""
    d = end
    while d >= start:
        mm = rain.get(d)
        if mm is not None and mm >= MIN_EVENT_MM:
            return d, mm
        d -= ONE_DAY
    return None


def dry_date(store, after):
    """First day after `after` on which the store (no rain) drops below the threshold."""
    d = after
    while store >= WATER_BELOW_MM:
        d += ONE_DAY
        store -= use_per_day(d.month)
    return d


# ---------------------------------------------------------------------------
# Monday message (Croatian)
# ---------------------------------------------------------------------------
@dataclass
class Report:
    verdict: str
    store: float
    title: str
    body: str
    priority: str
    tags: str


def litres(mm):
    """Rain or soil water in words-friendly litres per m2 (1 mm = 1 L/m2)."""
    if 0 < mm < 1:
        return f"{hr_num(mm)} L/m²"
    return f"{mm:.0f} L/m²"


def gauge(store):
    n = round(store / RESERVE_MM * 6)
    return "▰" * n + "▱" * (6 - n)


def soil_words(store):
    if store < 0.5:
        return "Tlo je suho, voda od kiše je potrošena."
    if store < WATER_BELOW_MM:
        return "Tlo se suši, voda od kiše je pri kraju."
    if store < 0.6 * RESERVE_MM:
        return "Tlo je još vlažno."
    return "Tlo je dobro natopljeno."


def ago_words(days):
    if days == 1:
        return "jučer"
    if days < 14:
        return f"prije {days} {dana(days)}"
    if days < 30:
        return f"prije {days // 7} tjedna"
    return "prije više od mjesec dana"


def rain_words(rain, start, end, today, week_mm, events):
    """One or two sentences about recent rain."""
    if events:
        parts = ", ".join(f"{hr_day(d)} ({litres(rain[d])})" for d in sorted(events))
        return f"Ovaj tjedan padala je kiša: {parts}."
    if week_mm > 0:
        text = f"Ovaj tjedan samo slaba kiša ({litres(week_mm)}), koja ispari."
    else:
        text = "Ovaj tjedan nije bilo kiše."
    ev = last_event(rain, start, end)
    if ev:
        text += f" Zadnja jača kiša bila je {hr_day(ev[0])}, {ago_words((today - ev[0]).days)}."
    else:
        text += f" Od {hr_day(start)} nije bilo jače kiše."
    return text


def weekly_report(today, data_dir, state):
    end = min(today - ONE_DAY, season_end(today.year))  # Sunday = last logged day
    start = season_start(today.year)
    if end < start:
        raise CheckError(f"nema podataka sezone prije {today} (sezona počinje {start})")
    diary = load_diary(diary_path(data_dir, today.year))
    rain = {d: mm for d, (mm, _src) in diary.items()}
    store, missing = simulate(rain, start, end)
    verdict = verdict_for(store)

    week = [end - timedelta(days=i) for i in range(7)]
    week_mm = sum(rain.get(d) or 0.0 for d in week)
    events = [d for d in week if (rain.get(d) or 0.0) >= MIN_EVENT_MM]

    lines = [f"{soil_words(store)} {rain_words(rain, start, end, today, week_mm, events)}"]
    if verdict == "WATER":
        lines.append("Kiša ne nadoknađuje ono što masline troše – zalijevaj.")
    else:
        dry = dry_date(store, end)
        when = f"{WEEKDAY_GEN[dry.weekday()]}, {hr_day(dry)}"
        if dry < today + timedelta(days=7):
            lines.append(f"⏰ Bez nove kiše zalijevanje treba krenuti oko {when} "
                         f"– ne čekaj idući ponedjeljak.")
        else:
            lines.append(f"Bez nove kiše zalijevanje treba krenuti oko {when}")
    lines.append(f"{gauge(store)} voda u tlu: {store:.0f} od {RESERVE_MM:.0f} L/m²")

    recent = [d for d in missing if d in week]
    if recent:
        dates = ", ".join(hr_day(d) for d in sorted(recent))
        lines.append(f"⚠️ Stanica nije javila kišu za {len(recent)} {dana(len(recent))} "
                     f"({dates}), računam kao da nije padala.")
    notes = sorted((d, t) for d, t in state.get("notes", {}).items()
                   if today - timedelta(days=7) < date.fromisoformat(d) <= today)
    if notes:
        lines.append(f"🔎 Dnevnik kiše ne slaže se sa stanicom ({notes[-1][1]}). "
                     f"Provjeri pljusak.com.")

    if verdict == "WATER":
        return Report(verdict, store, TITLE_WATER, "\n".join(lines), "high", "droplet")
    return Report(verdict, store, TITLE_SKIP, "\n".join(lines), "default", "white_check_mark")


# ---------------------------------------------------------------------------
# ntfy (JSON publishing, so titles can contain č, ć, š, ž)
# ---------------------------------------------------------------------------
class Notifier:
    def __init__(self, topic, dry_run):
        self.topic = (topic or "").strip()
        self.dry_run = dry_run

    def send(self, title, body, priority="default", tags=""):
        print(f"ntfy{' (dry run)' if self.dry_run else ''}: [{priority}] {title}\n  "
              + body.replace("\n", "\n  "))
        if self.dry_run:
            return
        if not self.topic:
            raise CheckError("NTFY_TOPIC nije postavljen")
        payload = {"topic": self.topic, "title": title, "message": body,
                   "priority": NTFY_PRIORITY[priority]}
        if tags:
            payload["tags"] = tags.split(",")
        req = urllib.request.Request(
            NTFY_SERVER, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
        http_request(req)

    def fail(self, reason):
        self.send(TITLE_FAILED, f"Provjera maslina nije uspjela: {reason}", "high", "warning")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def write_output(name, value):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def commit_message(added, today):
    if not added:
        return f"state: {today}"
    main = max(added, key=lambda r: r[0])
    msg = f"rain: {main[0]} {fmt_mm(main[1]) if main[1] is not None else '?'} mm"
    others = len(added) - 1
    if others:
        msg += f" (+{others} backfilled)"
    return msg


def run(args, now=None, data_dir=DATA_DIR, fetch=fetch_station_page):
    now = now or zagreb_now()
    today = args.today or now.date()
    notifier = Notifier(os.environ.get("NTFY_TOPIC"), args.dry_run)

    if args.alert:
        notifier.fail(args.alert)
        return 0
    if args.mode == "test-notify":
        notifier.send(TITLE_TEST, BODY_TEST, "default", "seedling")
        return 0

    do_log = args.mode == "log" or (args.mode == "auto" and in_season(today - ONE_DAY))
    do_notify = args.mode == "notify" or (args.mode == "auto" and is_notify_day(today))
    if not (do_log or do_notify):
        print(f"{today}: nothing to do (log season {SEASON_START}-{SEASON_END}, "
              f"Monday messages {NOTIFY_START}-{NOTIFY_END})")
        return 0

    state = load_state(data_dir)
    state_before = json.dumps(state, sort_keys=True)
    errors = []
    added = []

    if do_log:
        try:
            reading = parse_station(fetch())
            print(f"station: {reading}")
            check_fresh(reading, now, today)
            result = log_rain(reading, today, data_dir, args.dry_run)
            added = result.added
            if result.note:
                print(f"sanity: MISMATCH {result.note}")
                state["notes"][today.isoformat()] = result.note
        except CheckError as e:
            errors.append(e)

    # Even if logging failed, still send the Monday verdict (gaps count as missing).
    if do_notify:
        try:
            report = weekly_report(today, data_dir, state)
            notifier.send(report.title, report.body, report.priority, report.tags)
        except CheckError as e:
            errors.append(e)

    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
        if isinstance(e, StaleError):
            if state.get("stale_warned") == today.isoformat():
                print("stale warning already sent today", file=sys.stderr)
                continue
            state["stale_warned"] = today.isoformat()
        try:
            notifier.fail(str(e))
        except CheckError as e2:
            print(f"ERROR: could not send failure message: {e2}", file=sys.stderr)

    cutoff = (today - timedelta(days=30)).isoformat()
    state["notes"] = {d: t for d, t in state["notes"].items() if d >= cutoff}
    if not args.dry_run and json.dumps(state, sort_keys=True) != state_before:
        save_state(data_dir, state)
    if not args.dry_run:
        write_output("commit_message", commit_message(added, today))
    return 1 if errors else 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--mode", choices=["auto", "log", "notify", "test-notify"], default="auto")
    p.add_argument("--dry-run", action="store_true",
                   help="print what would happen; write no files, send nothing")
    p.add_argument("--today", type=date.fromisoformat, metavar="YYYY-MM-DD",
                   help="pretend today is this date (for notify; log needs the real date)")
    p.add_argument("--alert", metavar="REASON",
                   help="only send the FAILED message with REASON (used by the workflow)")
    return p.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # emoji and č/š in logs on Windows consoles
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = parse_args(argv)
    try:
        return run(args)
    except Exception as e:  # last resort: unexpected bug, still tell the phone
        reason = f"{type(e).__name__}: {e}"
        print(f"ERROR: {reason}", file=sys.stderr)
        try:
            Notifier(os.environ.get("NTFY_TOPIC"), args.dry_run).fail(reason)
        except Exception as e2:
            print(f"ERROR: could not send failure message: {e2}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
