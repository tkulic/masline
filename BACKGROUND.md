# Background: why this olive-watering checker works the way it does

Written 30 November 2026. This document records the research and reasoning behind
`check.py`, so the design choices and the numbers in it can be revisited later.

## 1. The problem

The olive grove is in Grohote, on the island of Šolta (central Dalmatia, Croatia). It has
drip irrigation, but no easy way to know when rain has been too little and the
irrigation should be turned on. A full weather station felt too expensive for this
one question. The goal was the simplest reliable answer to *"should I water this week?"*.

## 2. Data source: which rain numbers to trust

### Options looked at

| Source | What it is | Distance | History | Used? |
|---|---|---|---|---|
| Neverin, "Šolta-Grohote" | Private station, 112 m | In Grohote | Public: current month/year + last 30 days. Older data only for the station owner | No (data loads by script, private API) |
| Weather Underground, IOLTA1 | Same physical station | In Grohote | Daily table back to about mid-2022, with some gaps | No (API keys only for station owners) |
| **Pljusak, "Šolta, Grohote polje"** | **Same physical station** (Pljusak lists IOLTA1 as its source) | **In Grohote** | Today, yesterday, day before, month-to-date | **Yes** |
| Pljusak, "Šolta, uvala Tatinja" | Different private station, south coast, 15 m | ~3 km | Same as above | No (backup option) |
| DHMZ Split-Marjan | Official national station | ~13 km, across the channel | Decades | No (too far) |
| Open-Meteo | Weather-model estimate for the exact coordinates | n/a | From 1940, free API | No (tested, see below) |

**Neverin, Weather Underground and Pljusak "Grohote polje" show the same station.** In
November 2026 the three gave month totals of 133.3, 133.6 and 133.0 mm, and the daily values
matched within a few tenths of a mm. For comparison, Tatinja recorded 115.9 mm and
Split-Marjan about 115 mm in the same month, so rain on Šolta can differ noticeably from Split.

**Why Pljusak:** it is the only source showing that station's numbers as plain HTML,
readable without a login or API key. It only shows the last 3 days and the month-to-date total,
which is why the checker keeps its own daily rain diary (section 5).

**Is there an official API for the station?**
- Weather Underground has a history API, but free keys are only issued to people who own a
  station that uploads data.
- Neverin sells a commercial Business API that includes station data, priced on request.
- Pljusak: no public API found.

### Why not model data (Open-Meteo)

Open-Meteo is free and would need no diary, so it was tested properly. The same soil-water
model (section 4) was run on May–September 2023–2026, once with station rain and once with
Open-Meteo rain, and each Monday's WATER/SKIP was compared:

| Rain source | Same verdict as the station |
|---|---|
| Open-Meteo historical data (ERA5) | 70 of 80 Mondays |
| Open-Meteo high-resolution historical forecasts | 66 of 80 Mondays |

The worst part is the *direction* of the errors: most of them were "SKIP" when the station
showed dry soil. Examples:
- June 2024: station 20.4 mm, models 72–81 mm. The models would have said SKIP for the first
  two weeks of June, right at the start of the season.
- May 2026: station 25.9 mm, models 69–82 mm.

Model monthly totals can be close (November 2026: model 133.3 mm vs station 133.3 mm), but
individual days are often wrong (16 Nov 2026: model 14.7 mm, station 2.0 mm). Summer
thunderstorms on an island are exactly what models handle worst.

## 3. What the station history shows (2023–2026)

Daily rain from the Grohote station (Weather Underground IOLTA1), combined with olive water use
(section 4) and a starting soil reserve of 60 mm on 1 May:

| Year | Soil reserve ran out | Rain Jun–Aug | Olive use Jun–Aug | Shortfall May–Oct |
|---|---|---|---|---|
| 2023 | 22 June | 149 mm | 285 mm | ~200 mm |
| 2024 | 4 June | 91 mm | 292 mm | ~240 mm |
| 2025 | 11 June | 92 mm (some days missing) | 299 mm | ~270 mm |
| 2026 | 27 May | 57 mm | 309 mm | ~360 mm |

Monthly station rain, May–October (mm; * = incomplete month):

| | May | Jun | Jul | Aug | Sep | Oct |
|---|---|---|---|---|---|---|
| 2023 | 101.4 | 40.3 | 22.4 | 86.1 | 36.3 | – |
| 2024 | 28.7 | 20.4 | 12.4 | 58.4 | 171.7* | 49.5 |
| 2025 | 72.8 | 6.9 | 68.8* | 16.1 | 26.1* | 45.5* |
| 2026 | 25.9 | 47.8 | 9.1 | 0.2 | 26.2 | 111.5 |

**Conclusion:** rain alone never covered the trees' needs in summer. Every year the soil ran
dry between late May and late June, and July–August were short by 60–105 mm a month. So the
checker isn't really answering *whether* to water in summer. It answers **when to start,
when a big rain lets you skip a week, and when to stop**.

## 4. The model and where each number comes from

### Olive water use

Water use = crop coefficient (Kc) × reference evapotranspiration (ET0).

- **ET0**: monthly means of daily FAO Penman-Monteith ET0 for Grohote (43.388 N, 16.297 E),
  from Open-Meteo's ERA5 archive, averaged over 2023–2026. (A model estimate is fine here:
  evaporation varies smoothly in space, unlike rain.)

  | Month | Apr | May | Jun | Jul | Aug | Sep | Oct |
  |---|---|---|---|---|---|---|---|
  | ET0 mm/day | 3.75 | 4.5 | 5.75 | 6.3 | 5.5 | 4.1 | 2.75 |

- **Kc = 0.55.** Published values for mature olives vary with tree spacing and how much of
  the ground the canopy covers. The FAO's crop page gives 0.4–0.6 for olives, its stage table
  0.65–0.70, and UC Davis uses 0.75 for fully irrigated orchards. Studies on low-density
  orchards have measured values as low as about 0.37. 0.55 is a middle value for traditional,
  widely spaced trees with mild deficit irrigation.

- Result (`USE_MM_PER_DAY`): Apr 2.1, May 2.5, Jun 3.2, Jul 3.5, Aug 3.0, Sep 2.3 mm/day.

### Soil reserve: 60 mm

The amount of water the root zone can hold for the trees. On deep soil it can be much larger
(the FAO assumes 1.7 m roots), but Šolta soils are shallow and stony over limestone.
**60 mm is an assumption, not a measurement**, and is the parameter most worth adjusting if
observations disagree. If the trees show stress before the checker says WATER, lower it; if
the soil stays moist well after WATER messages start, raise it.

### Effective rain: ignore under 5 mm, count 80% above

Small showers wet the surface and evaporate. Part of a large storm runs off or drains below
the roots. Both values are common rules of thumb, not measured for this grove.

### Decision threshold: WATER below 20 mm

In July, 20 mm is about 6 days of use. A weekly check that warns below 20 mm will always catch
the soil before it runs empty, with a few days' margin.

### Season

| Period | Why |
|---|---|
| Nov – Mar | Not relevant: winter rain refills the soil, evaporation is 1–2 mm/day |
| From 1 Apr | Diary starts, soil assumed full after winter. Starting in April (not May) lets a dry spring show up, as in April 2026 |
| Late May – June | Most important. Flowering and fruit set are sensitive to water stress (FAO: flower and fruit drop) |
| July | Pit (stone) hardening, the stage most tolerant of water deficit (Goldhamer 1999). OK to water less if water is limited |
| Aug – Sep | Water matters again: FAO says adequate water is needed from stone hardening until the yield is formed |
| From Oct | Stop. For oil olives, advice is to let the fruit ripen with less soil moisture, and autumn rain usually arrives |

Monday messages run from 15 May to 30 September.

### Why weekly

In midsummer the trees use about 25 mm a week, and a full soil reserve lasts 2–3 weeks.
Checking weekly leaves a margin, and matches how drip irrigation is usually scheduled.
Checking more often would mostly repeat the same message.

### How the rule evolved

1. First version, stateless: compare rain in the last 3 days and month-to-date rain with
   expected use. Backtested against the soil model, it agreed on 78 of 86 Mondays. Its weakness:
   a big rain 4–7 days before Monday, or in the last days of the previous month, was not
   seen properly. Example: 60 mm on a Wednesday was diluted into the month total, and the rule
   said WATER although about a week of water was still in the soil.
2. Final version: keep a **daily rain diary** and run the soil-water balance itself. This is
   the same model used for the history analysis, so it has no blind spot for when rain fell.

### Important: the model ignores irrigation

The model counts only rain. Once you start watering, it keeps saying WATER, and that is
intended: the message means **"rain alone is not enough, keep watering"**, not "the soil is dry
right now". It stops saying WATER after enough rain, which is the signal you can pause.

## 5. Implementation choices

- **Deterministic script, not an AI agent.** The same data always gives the same answer, and
  every number is a named constant at the top of `check.py`.
- **GitHub Actions in a private repo.** Free: GitHub's free plan includes a monthly allowance
  (stated as $12/month since 28 Oct 2026, roughly 2,000 Linux minutes). This job uses about
  31 minutes a month in season and nothing in winter. In *public* repositories, scheduled
  workflows are disabled after 60 days without activity, which would break the job over winter.
  The repo is private for that reason.
- **Rain diary as CSV in the repo**, one file per season (`data/rain-YYYY.csv`, about 4 KB per
  year). One small commit per day in season. Files from older seasons are history only and can
  be deleted at any time.
- **ntfy for notifications**: free, no account, Android app. The topic name is kept as a secret
  because ntfy topics have no password.
- **Fail loudly**: if the page can't be read, the station stops updating, or the push fails, you
  get a "FAILED" message instead of a wrong verdict.

## 6. Known limitations

- The station is private and its upkeep is unknown (clogged rain gauge, siting, outages).
  For the first season, a cheap manual rain gauge in the grove is a good way to check it
  against what actually falls on the trees.
- The station is not exactly at the grove. Over a few km, summer storms can differ.
- Pljusak may change its page layout. The parser is strict and reports a failure instead of guessing.
- Soil reserve, Kc and the effective-rain rules are estimates (see section 4). Tune them from
  observation.
- Missing diary days count as 0 mm, which errs toward WATER.

## 7. References

- FAO, Crop information – Olive (crop coefficients, root depth, depletion fraction, sensitive
  stages): https://www.fao.org/land-water/databases-and-software/crop-information/olive/
- UC Davis, Irrigation management of olives under drought conditions (Kc 0.75, regulated
  deficit irrigation): https://ucmanagedrought.ucdavis.edu/Agriculture/Crop_Irrigation_Strategies/Olives
- Frontiers in Plant Science (2017), citing Goldhamer 1999
  (pit hardening least sensitive to deficit): https://www.frontiersin.org/articles/10.3389/fpls.2017.01280/full
- Deficit irrigation of 'Koroneiki' olives, Cyprus (Kc ~0.37 in a low-density orchard):
  https://agris.fao.org/search/es/records/65dec15b0f3e94b9e5d10367
- Seljak.me, irrigation of olives (stop before harvest for oil olives): https://seljak.me/savjetuje/?p=16912
- Station pages: https://pljusak.com/meteo.php?stanica=grohote ·
  https://www.neverin.hr/en/station/solta-grohote/ ·
  https://www.wunderground.com/dashboard/pws/IOLTA1
- DHMZ Split-Marjan long-term monthly means: https://meteo.hr/klima.php?section=klima_podaci&param=k1&Grad=split_marjan
- Open-Meteo (ERA5 archive and historical forecast API): https://open-meteo.com/
- Weather Underground API keys for station owners only:
  https://github.com/cytech/Home-Assistant-wundergroundpws/blob/master/README.md
- Neverin Business API: https://business.neverin.hr/en/
- GitHub: scheduled workflows in public repos disabled after 60 days of inactivity:
  https://docs.github.com/en/enterprise-server@3.7/actions/learn-github-actions/usage-limits-billing-and-administration
- GitHub Actions allowance in dollars since 28 Oct 2026: https://dev.to/kalemi/is-github-actions-free-9g0
- ntfy: https://ntfy.sh/
