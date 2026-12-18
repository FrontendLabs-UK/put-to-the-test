# A search by meaning on a Samsung Galaxy A32

Can a search that goes by meaning run on the phone itself, on a phone that isn't new, without a break? We asked one real Samsung Galaxy A32 5,752 questions in a row and wrote down what happened. This folder holds what the phone said, what we read from it, and the program that draws the chart.

The article: [92 milliseconds. No cloud.](https://frontendlabs.co.uk/research/92-milliseconds-no-cloud) The method, the other systems and the limits: [how we measured](https://frontendlabs.co.uk/research/beyond-the-cloud-how-we-measured).

## Result

One run on 16 December 2026, 14:48 to 14:59 GMT. Samsung Galaxy A32 5G (SM-A326B), Android 13, Logos 0.6.0-alpha.1.

| | |
|---|---|
| Answer time | median 92 ms, 95% within 142 ms, slowest 306 ms |
| The same decision as our reference | 5,752 of 5,752 |
| Ready after the start | 1.3 s |
| Memory of the whole test app | median 292 MB, highest 422 MB |
| Temperature of the battery | 28.7 °C before, 31.3 °C at its warmest, 31.1 °C right after |

## Read this before citing it

- **"The same as our reference" is not "right".** The reference is our own simple version of the search, written in Python. The figure says that the phone does what we designed. It says nothing about how good the answers are.
- **It was one phone and one run,** on the cable, with a full battery and the screen on. Other phones, a hot phone or a whole day of use may look different.
- **Wi-Fi was on.** That the search also works without a network we showed on a virtual phone in airplane mode. The method page lists that run.
- **No real user asked these questions.** AI agents wrote them, or a program cut them out of the text.
- **You cannot repeat this exact run.** The library and its pack are private. The method page gives their checksums, and the article says how to run the same test with an engine of your own.
- **Our measuring cost the phone a little time.** Memory and temperature were read over the cable every five to six seconds, and we didn't subtract that.

## What is here

| File | Contents |
|---|---|
| `a32-result.json` | What the test app wrote about its own run |
| `a32-readings.csv` | All 104 readings of memory and battery temperature from the run |
| `a32-result.png` | The phone's screen at the end of the run, 14:58 GMT |
| `a32-during-the-run.png` | The phone's screen during the run, 14:56 GMT |
| `a32-memory-and-temperature.png` | The chart of the readings |
| `index-builds.csv` | How long it took to build the search index, build by build |
| `make-chart.py` | The program that draws the chart |

To draw the chart again, run `python3 make-chart.py` in this folder. It needs nothing but Python and writes `a32-memory-and-temperature.svg`. The PNG is the same drawing at twice the size.

### a32-readings.csv

| Column | Meaning |
|---|---|
| `time_gmt` | When the reading was taken, on 16 December 2026 |
| `minutes_since_start` | Minutes since the test began |
| `app_memory_mb_pss` | Memory of the whole test app in MB (PSS, from Android's `dumpsys`) |
| `battery_temperature_c` | Temperature of the battery in °C |

The 28.7 °C before the run is not in this file. We read it at 14:48:27 GMT, before the app was installed.

### index-builds.csv

All builds ran on one M4 Mac mini with 32 GB of memory, on its processor (CPU) only. `seconds` covers the whole build from start to finish, not only the embeddings. Compare with care: the first build and the later ones aren't the same job. The column `scope` says what each one covered, and `how_the_time_was_taken` says how we know.

## Further figures

Our articles quote these figures as well. They are counts only: the questions, the messages and the code that they come from belong to the same private project.

| File | Contents |
|---|---|
| `android-7-references.json` | Typed Bible references on a virtual phone with Android 7.0: how many were read wrongly before a fix, why, and what changed |
| `quotations.json` | How often the right verse came first when a program typed in a quotation, in two translations, and what the search ships: the number of its files and their size |
| `release-0.6.json` | How version 0.6.0-alpha.1 was released: the candidates, the testers who could stop it, and two runs that reported success wrongly |
| `refusals.json` | When the search declines to answer: the same 260 messages through four released versions, the other tests, and the rules and their lines |

## Checksums

`SHA256SUMS` holds the SHA-256 checksum of every file here except this README. To check them, run `shasum -a 256 -c SHA256SUMS` in this folder.

## What is not here

- **The library, its pack, the questions and the reference answers.** They belong to a private project.
- **The full screenshots.** We cut off the status bar, because it showed private notifications, and the empty lower part. Nothing else was changed.

## Licence

Code: [MIT](../LICENSE). Data and documents: [CC BY 4.0](../LICENSE-DATA.md), so you may reuse them if you credit Frontend Labs.
