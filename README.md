# Olive watering reminder (Grohote, Šolta)

Once a week this job sends a push notification to your phone that says **ZALIJEVAJ** (water) or **NE ZALIJEVAJ** (skip)
for the olive grove. It runs on GitHub Actions. Nothing is decided by an AI model: it uses a
fixed soil-water balance on rain measured at the
[pljusak.com Grohote polje station](https://pljusak.com/meteo.php?stanica=grohote).

- **Every morning (06:17 local time)**: yesterday's rain is added to `data/rain-YYYY.csv`.
  This covers rain from 1 April to 30 September.
- **Every Monday from 15 May to 30 September**: it calculates how much water is left in the
  soil and sends one ntfy message.
- **Any problem** (the station can't be reached, the page format changed, the station stopped
  updating, the git push failed): you get "Provjera maslina NIJE USPJELA" and GitHub emails you.

## Setup (one time)

1. Create a **private** GitHub repository and push this folder to it. It has to be private:
   GitHub turns off scheduled workflows in public repositories after 60 days without
   activity.
2. Install the **ntfy** app on Android (Google Play or F-Droid). Tap **+** and subscribe to a
   long random topic name, for example `olives-` followed by 20 random letters. Anyone who
   knows the topic name can read and send messages, so treat it like a password.
3. In the repository, go to **Settings → Secrets and variables → Actions → New repository
   secret**. Name: `NTFY_TOPIC`. Value: the topic name from step 2. Never commit the topic
   name to the repository.
4. Go to **Actions → olive → Run workflow**, choose `mode = test-notify`, and run it. Your
   phone should show "Masline: test".
5. That's all. Nothing runs in winter, and it starts by itself on 1 April.
   (The cron job wakes up every day from April to October. Outside the season it exits
   without doing anything.)

## Reading the message

Messages on the phone are in Croatian: a few plain sentences, then a gauge line.

```
✅ Masline: NE ZALIJEVAJ
Tlo je još vlažno. Ovaj tjedan padala je kiša: 16.5. (8 L/m²).
⏰ Bez nove kiše zalijevanje treba krenuti oko petka, 22.5. – ne čekaj idući ponedjeljak.
▰▰▰▱▱▱ voda u tlu: 31 od 60 L/m²

💧 Masline: ZALIJEVAJ
Tlo je suho, voda od kiše je potrošena. Ovaj tjedan samo slaba kiša (5 L/m²), koja ispari. Zadnja jača kiša bila je 3.6., prije više od mjesec dana.
Kiša ne nadoknađuje ono što masline troše – zalijevaj.
▱▱▱▱▱▱ voda u tlu: 0 od 60 L/m²
```

**Units:** 1 mm of rain = 1 litre of water per square metre of ground (L/m²). The code works
in mm and the messages show L/m²; the numbers are the same. "60 L/m²" is how much water the
soil around the roots can store for the trees.
The model's water use (`USE_MM_PER_DAY`, e.g. 3.5 L/m² a day in July) is what the
grove loses over its whole area, bare ground between trees included. It is not an amount
to put through the drippers, so messages don't show it.

The emoji before the title comes from the ntfy tags (💧 ZALIJEVAJ, ✅ NE ZALIJEVAJ, ⚠️
failure). ZALIJEVAJ arrives with high priority, NE ZALIJEVAJ with default priority.

- ⏰ (NE ZALIJEVAJ only): the soil will need water before next Monday's message.
- ⚠️ the station reported no rain value for some days this week. They count as no rain,
  which pushes the verdict toward ZALIJEVAJ.
- 🔎 the days logged this month don't match the station's own month total by more than
  2 L/m². This is worth a look on pljusak.com.

The model counts rain only, not irrigation. Once you start watering it keeps saying
ZALIJEVAJ, meaning "rain alone is not enough, keep watering". It switches to NE ZALIJEVAJ
after enough rain, which is the signal you can pause. See [BACKGROUND.md](BACKGROUND.md) for
the research behind every number.

## How the decision works

The model starts on 1 April with full soil (60 mm). For each day:

```
eff   = 0.8 * rain   if rain >= 5 mm, else 0
store = max(0, min(60, store + eff) - use[month])
```

The Monday verdict uses the store at the end of Sunday.

## Changing parameters

All parameters are named constants at the top of `check.py`:

| Constant | Default | Meaning |
|---|---|---|
| `RESERVE_MM` | 60 | water the soil can hold for the trees |
| `WATER_BELOW_MM` | 20 | WATER when the store is below this |
| `MIN_EVENT_MM` | 5 | daily rain below this is ignored |
| `EFFECTIVE` | 0.8 | share of bigger rain that reaches the roots |
| `USE_MM_PER_DAY` | Apr 2.1 … Jul 3.5 … Sep 2.3 | olive water use per day |
| `NOTIFY_START` / `NOTIFY_END` | 15 May / 30 Sep | Monday message window |
| `STALE_AFTER` | 6 h | station data older than this counts as stale |

If you change the model, update the expected values in `ModelTests.test_2026_regression`.
The tests run before every job, so a wrong expected value stops the job.

## The rain diary

`data/rain-YYYY.csv` has one row per day: `date,rain_mm,source`. `source` is one of these:

- `jucer`: logged the next morning (normal case)
- `prekjucer`: one morning was skipped, so it was filled in from the "day before yesterday" value
- `missing`: no value could be recovered; `rain_mm` is empty

The job never overwrites a row. To correct a day by hand (for example from the station's
history), edit the CSV in GitHub and commit. `data/state.json` stores the sanity-check notes
and the date of the last stale-station warning, so that warning is sent at most once a day.

## Running locally

Requires Python 3.10+ and nothing else.

```sh
python -m unittest discover -s tests -v       # tests
python check.py --mode log --dry-run           # fetch the station now, show what would be logged
python check.py --mode notify --dry-run --today 2026-07-06   # show a Monday message from the diary
NTFY_TOPIC=your-topic python check.py --mode test-notify      # real test push
```

Flags: `--mode auto|log|notify|test-notify`, `--dry-run` (no file writes, no messages),
`--today YYYY-MM-DD` (pretend date). Logging needs station data from today, so `--today`
is mainly useful together with `notify`.

To refresh the parser fixture after a page change:
`curl -A "olive-watering-checker/1.0" -o tests/fixtures/grohote.html "https://pljusak.com/meteo.php?stanica=grohote"`
and update the expected values in `ParserTests.test_fixture_values`.
