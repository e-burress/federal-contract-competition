# Download integrity: cut-off files from USAspending

## What went wrong

On November 10, 2026, USAspending's download service (`POST /api/v2/download/transactions/`) returned cut-off files.
The status said "finished". The ZIP opened fine. But it held far fewer rows than the window has.

One example, checked by hand the same day: civilian agencies, October 1 to December 31, 2007.

- USAspending's own count for that request (`POST /api/v2/search/spending_by_transaction_count/`, same filters) is 276,880 transactions.
- The download service answered at once with a file made earlier that day. Its status said `total_rows: 130000`.
- The CSV inside held exactly 130,000 rows. So the status agreed with the file, and both were wrong.
- The rows that were there covered all 92 days of the quarter, so the dates did not give it away.
- Nothing in the status response marked the file as cut off. `status` was "finished" and `message` was empty.
- The same request on two computers, hours apart, got the same file back. The service seems to keep a file for an identical request.
- A different request worked. October 2007 alone was made fresh in about three minutes. It held 111,883 rows, the exact count.
- Two other windows were complete: April to June 2008 (328,683 rows) and October to December 2013 (112,916 rows) matched their counts exactly.
  April to June 2014 was cut off: 110,000 rows in the file, 149,021 in the count.
  July to September 2014 was cut off too: 190,000 rows against 192,333. That is only 1.2 percent short.

Round numbers (110,000, 120,000, 130,000) were a hint. They are not a test: a cut-off file need not have a round number.

The yearly tables built from these files were 3.6 to 31 percent short (fiscal years 2008 to 2016 on one computer, and
2008, 2009, 2014, 2015 and 2016 in the public release `history-v1`). The comparison with USAspending's yearly totals
(`scripts/28_reconcile.py`) caught it afterwards. Nothing caught it at download time.

## What was affected and what was not

All times are November 10, 2026, in UTC.

- **Results in the repository: not affected.** The long-history results published before the problem (commits up to
  `0c1bd91`, 11:20) were computed from yearly tables downloaded the night before. The totals check ran on those tables
  at 10:25 and they matched USAspending's counts to the transaction (see `results/reconciliation.csv` at that commit).
  The cut-off files arrived later, in a second download made to add columns. The analyses were rerun on the cut-off
  tables, the totals check flagged the difference, and those results were thrown away. They were never committed.
  The results in the repository were next replaced at 18:41 (commit `bfbbfe0`), from tables that all match.
- **The forecast model: not affected.** Its training table was built at about 11:25 from tables that matched.
- **The daily dashboard: not affected.** That morning's live table was downloaded again with the check and matched
  the count.
- **The public data release `history-v1`: affected for about four to six hours.** The tables of fiscal years 2008,
  2009, 2014, 2015 and 2016 were replaced by cut-off versions between 12:47 and 14:26, and by verified versions by
  18:45. A warning stood in the release notes from about 15:50. Anyone who downloaded those five years in that window
  should download them again.

## How the project protects itself now

Every script that uses the download service goes through one function, `fetch_verified` in
`scripts/01_download_usaspending.py`. After a file arrives it:

1. counts the CSV data rows inside the ZIP;
2. asks USAspending's count service for the same filters and dates;
3. accepts the file only if the two agree within a small tolerance: at most 5 rows, or 0.05 percent of the count,
   whichever is larger. USAspending adds and corrects records every day, so a few rows of difference are normal.
   Complete files matched to the exact row. Cut-off files were short by 1.2 to 53 percent (2,333 to 146,880 rows).

If the numbers do not match, the file is deleted and never used. The window is asked for again as smaller windows
(a quarter becomes its months, a month becomes two halves). These are new requests, so the service makes new files.
Each piece is checked the same way. After two rounds of splitting the window is reported as failed.

The pieces of a window never overlap, so no row is counted twice. Each window keeps a record, `manifest_<window>.json`,
with the expected rows, the received rows and `verified: true` or `false`.

If the count service cannot be reached, the file is not verified. What happens next depends on the script:

| Script | If a file is cut off | If the count service is down |
|---|---|---|
| `17_history_download.py` (long history) | split and retry; fail if still wrong | fail; run again later |
| `12_resolve_threshold.py` (the sealed F2 score) | split and retry; stop and score nothing if still wrong | stop and score nothing |
| `13_track_threshold.py` (F2 tracking) | as 12 | as 12 |
| `09_resolve_forecast.py` (forecast scoring rules) | split and retry; stop and score nothing if still wrong | stop and score nothing |
| `32_score_daily.py --defense` | split and retry; stop and write nothing if still wrong | stop and write nothing |
| `15_civilian_fytd.py` (daily live table) | split and retry; stop and write nothing if still wrong | write the table, marked `"verified": false` |
| `01`, `01b`, `01c` (snapshot downloads) | split and retry; report failed windows | report failed windows; the file is kept and checked on the next run |

The live table is the one exception because it is refreshed every day and is clearly marked: the dashboard shows a
"Not verified" note. `15_civilian_fytd.py` also leaves `download_check.json` next to the live files once every window is
downloaded. `32_score_daily.py` scores the daily forecasts from those files only when that record exists and says
`verified: true`; otherwise it stops and writes nothing. A cut-off that was detected is never tolerated anywhere.

Two gates sit on top:

- `18_history_build.py` follows the records from each quarter and month down to the files it uses. It writes
  `verified: true` into `history_FY<year>.json` only when every window of both sectors is there and every file matched.
  Files that no record points to are ignored. The robot that publishes the yearly tables
  (`.github/workflows/history.yml`) refuses to upload a year that is not verified.
- The weekly analysis robot (`.github/workflows/history-analysis.yml`) runs two checks first and commits nothing if
  either fails:
  - `python run.py get-history --require-verified` fails, listing the years, when any yearly table is marked not
    verified or carries no verification record. (Run by hand without the switch, `get-history` only prints messages.)
  - `28_reconcile.py --strict` compares each year with USAspending's like-for-like total today. A settled year (one
    that ended more than 15 months before the check, `SETTLED_MONTHS`) fails if the two differ by more than 0.5 percent,
    unless the year has old copies removed and USAspending's total lies between our cleaned total and our total with the copies
    (see *Old copies of Defense actions* below).
    A more recent year keeps growing at USAspending after our download by itself (Defense data come 90 days late,
    and agencies report late and correct for months), so it fails only if our count is above USAspending's by more
    than 0.5 percent. A lower count is reported as expected growth. Recent years are protected by the verification
    made at download time instead. If USAspending cannot be reached, the check fails and nothing is committed that
    week.
  - Until the yearly tables built before November 2026 (no record) and the cut-off years in the public release are
    rebuilt by `.github/workflows/history.yml`, the weekly robot fails on purpose.

## What a user should do

- `python run.py get-history` now says which yearly tables are verified. Tables built before November 2026 carry no
  verification. Some of them are too low. Run `python run.py reconcile` to compare each year with USAspending's totals.
- To rebuild a year from scratch on your own computer:

  ```
  python -I scripts/17_history_download.py 2014 all --force
  python -I scripts/18_history_build.py 2014 --require-verified
  python -I scripts/28_reconcile.py 2014
  ```

  Without `--force`, files you already have are checked against the count and only the bad ones are downloaded again.
  Fiscal year 2014 took 21 minutes to download this way (two of its quarters came back cut off and were fetched again
  month by month) and half a minute to build. Afterwards it matched USAspending's total to the transaction.
- If a script says NOT VERIFIED or REJECTED, nothing unchecked was used. Run the same command again later.
- Never publish a year whose `history_FY<year>.json` does not say `"verified": true`.


## Old copies of Defense actions (November 2026)

This is a second problem, unrelated to the cut-off files above. It concerns the Defense part of the long history only. Civilian
tables, the daily table, the snapshot and the sealed forecasts are not affected.

### What happened

A Defense contract action can be reported again under a new transaction number. The old record should then disappear. USAspending runs a daily
job for this: it reads the list of records deleted upstream and removes them. The job looked at each record number with Python's
`isnumeric()`, and a number written with a decimal point ("123.0") is not numeric to that test. Such record numbers were skipped. So the
old record stayed next to its replacement, and one action was counted twice: in USAspending's totals, in its downloads, and in our tables.

USAspending fixed the job in production on November 10, 2026 at 20:53 UTC
([their change 4859](https://github.com/fedspendingtransparency/usaspending-api/pull/4859) and
[4862](https://github.com/fedspendingtransparency/usaspending-api/pull/4862)). Our yearly tables were downloaded that morning and matched
USAspending's totals at 18:06 UTC, before the fix ([the record of that check](../results/reconciliation_2026-11-10.csv)).
So the tables of release `history-v1` hold the old copies. In the following days USAspending deleted them, its totals fell below ours, and the
weekly check (`28_reconcile.py --strict`) failed on November 15, 22 and 29. The cause was found on November 28.

### How an old copy is recognised

`scripts/old_copies.py` holds the rule. The candidates are actions of the same contract, modification, date, dollars and option values that have
different transaction numbers. The replacement's dollar values were printed by a computer program ("0.0"); the old record's have two
decimals ("0.00"). When the values print the same both ways, the old one is known only if the same contract shows a clear pair elsewhere in
its history (a contract's actions were re-sent together); then the company id decides before April 2022, and after that the number of identical
actions does. Contracts can have genuinely identical actions. So a removed action always leaves its replacement, and the rule never goes by
equality alone.

### How the rule was checked

On November 28 and December 1, 2026 we downloaded nine weeks of Defense actions again, one from each of nine years, and compared each with our
November 10 file row by row. A row counts as deleted when it is no longer in today's download.

| Week | Our rows | Deleted by USAspending since November 10 | Removed by the rule | Their dollars |
|---|---|---|---|---|
| September 22–28, 2008 | 27,480 | 13 | 13 | $2.12 billion |
| December 20–26, 2010 | 9,094 | 15 | 15 | $261.3 million |
| December 23–29, 2013 | 5,791 | 15 | 15 | $1.51 billion |
| December 14–20, 2015 | 16,047 | 56 | 56 | $1.74 billion |
| December 25–31, 2018 | 7,281 | 24 | 24 | $171.4 million |
| July 19–25, 2021 | 12,186 | 49 | 49 | $4.94 billion |
| April 17–23, 2023 | 12,161 | 57 | 57 | $2.30 billion |
| June 24–30, 2024 | 13,537 | 115 | 113 | $3.10 billion |
| April 6–12, 2026 | 10,296 | 74 | 72 | $4.87 billion |
| **All nine** | 113,873 | **418** | **414** | **$21.0 billion** |

- Every deleted row has a replacement (same contract, modification, date and dollars) that is still there. Nothing else disappeared.
- The rule removed **414** of the 418 deleted rows and **none** that USAspending kept. The 4 it missed ($2.4 million of $21.0 billion) are
  kept in our tables: the rule leaves a row in when it is not sure.
- Our November 10 rows without the removed ones equal today's download exactly in seven of the nine weeks (rows and dollars). In the other two (June 2024, April 2026) they
  differ by the two missed rows in each, and by actions reported since: 1 in the first and 17 in the second.

### What changed: release history-v2

| | history-v1 | history-v2 |
|---|---|---|
| Downloaded | November 10, 2026 | the same files |
| Old copies left out | none | 42,170 actions of 2,275 contracts, $244.4 billion, FY2008–FY2026 |
| `base_actions` (one row per contract) | | identical, byte for byte |
| `award_year` (totals by contract and year) | 17,918,661 rows | 7,959 rows recomputed (the affected contracts); the other 17,910,702 are identical |

- The actions removed are listed, with their dollars, in `old_copies_removed.parquet` in the release. Each year's `history_FY<year>.json` says how many
  (`old_copies_removed`).
- The removed actions are 1.3 to 10.4 percent of a year's Defense dollars (least in FY2009, most in FY2021). 49 percent of the dollars sit in 20 contracts.
- `history-v1` stays published unchanged, as the record of what USAspending delivered on November 10.
- Findings that use one row per contract (single-offer shares, dollar limits, the 2018 change, the market and supplier tables, the forecast model) use
  `base_actions`, so their inputs are unchanged. The finding on what happens after award (24_outcomes.py) uses `award_year`.

### What is not settled

USAspending's cleanup is not finished. Its database, which its downloads come from, is clean. Its search index still counts part of the old
copies (checked December 1, 2026; for the week of July 19–25, 2021 its search total is $11.85 billion and its download $6.91 billion).
Its search totals are what our check compares with, so a clean table sits below them. Until they agree, a settled year also passes the strict check
when USAspending's total lies between our cleaned total and our total with the copies: the only difference is copies that its search still
counts. A total below our cleaned one, or above our total with the copies, still fails. Because the two sources disagree, a fresh
download of an old Defense month is now rejected by the row-count check above (it can be up to 0.4 percent short of the count), so the
tables cannot be rebuilt from scratch today.

### Check it yourself

Every step but the removal itself can be checked by anyone: download the two releases (`history-v1` and `history-v2`) into two folders and run

```
python -I scripts/18b_remove_old_copies.py --check history-v2 --v1 history-v1
```

It verifies that history-v2 equals history-v1 minus the removed actions, contract by contract, and that nothing else changed. The removal itself
needs the raw downloads of November 10, which were kept where the tables were built.
