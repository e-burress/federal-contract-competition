"""
old_copies.py - find the OLD COPIES of re-sent Defense contract actions in the November 10, 2026 downloads
(used by 18b_remove_old_copies.py; the story is in docs/download-integrity.md).

What they are
  When a Defense contract action is sent to the federal contract system again under a new transaction number, USAspending should delete
  the old record.  Its daily delete job skipped every record number written as a decimal ("123.0") until a fix went live on November 10,
  2026 at 20:53 UTC (fedspendingtransparency/usaspending-api, pull requests 4859 and 4862).  Until then the old record stayed beside its
  replacement, so one action was counted twice: in USAspending's totals, in its downloads, and in our yearly tables (release history-v1,
  downloaded that morning, before the fix).  Afterwards USAspending deleted the old records.

How to tell an old copy from its replacement
  Candidates are rows of one file that share the award, the modification, the action date, the obligation and both option values
  (as numbers), under different transaction numbers.  Inside such a group:
  1. Number format.  The replacement's option values were printed by a computer program ("0.0", "2.5E7"); the old record's have two decimals
     ("0.00", "25000000.00").  A value that prints the same both ways (non-zero, under 10 million, a non-zero second decimal: 4879667.16) says nothing,
     and only when both option values say nothing is the format no help.
  2. When the format is no help, the contract must show at least one clear old/new pair (clue 1) somewhere in its history: a contract's actions
     were re-sent together.  Then, before April 2022, the old record has a company id (DUNS) and the replacement has none; after April 2022 nobody
     has a DUNS, so identical actions with non-zero dollars are halved (one of each pair is the old copy).  Zero-dollar actions are
     left alone: genuinely separate $0 actions do look identical.
  Old copies are the first min(old rows, new rows) old rows of a group; every replacement stays.  A contract can genuinely have two identical
  actions (one Army contract has two of $107.9 million each in its first record), so identical new-style rows are never removed.

How it was checked (November 28 to December 1, 2026)
  Nine weeks of Defense actions, one in each of nine fiscal years (FY2008 to FY2026), were downloaded again and compared row by row with our
  November 10 files: the rule flagged 414 of the 418 rows that USAspending had deleted and none that it kept (docs/download-integrity.md).

Use it on the November 10, 2026 downloads only.  USAspending's later downloads do not contain old copies, so there is nothing to find.
"""
import re

import pandas as pd

TWO_DECIMALS = re.compile(r"^-?\d+\.\d\d$")
COLUMNS = ["contract_transaction_unique_key", "contract_award_unique_key", "modification_number", "action_date", "federal_action_obligation",
           "base_and_all_options_value", "base_and_exercised_options_value", "recipient_duns"]   # what the rule reads, as text
KEY = ["award", "mod", "date", "dollars", "value", "exercised"]


def _cents(s):
    return pd.to_numeric(s, errors="coerce").fillna(0).round(2)


def says_nothing(v):
    """True where a dollar value prints the same in the old (two-decimal) and the new (computer) format: non-zero, below 10 million, and a
    non-zero second decimal (4879667.16 prints the same both ways; 0.00/0.0, 19500.00/19500.0 and 1.07E8 do not)"""
    a = v.abs()
    return (a > 0) & (a < 1e7) & ((a * 100).round().astype("int64") % 10 != 0)


def _groups(t):
    """the frame the rule works on: group keys, the format of each row, and which groups' values say nothing"""
    k = pd.DataFrame({"award": t["contract_award_unique_key"].values, "mod": t["modification_number"].values, "date": t["action_date"].values,
                      "dollars": _cents(t["federal_action_obligation"]).values, "value": _cents(t["base_and_all_options_value"]).values,
                      "exercised": _cents(t["base_and_exercised_options_value"]).values}, index=t.index)
    plain = t["base_and_all_options_value"].str.match(TWO_DECIMALS) & t["base_and_exercised_options_value"].str.match(TWO_DECIMALS)
    k["plain"], k["duns"] = plain.values, (t["recipient_duns"].fillna("") != "").values
    k["unclear"] = (says_nothing(k["value"]) & says_nothing(k["exercised"])).values
    k["old_fmt"], k["new_fmt"] = k["plain"] & ~k["unclear"], ~k["plain"] & ~k["unclear"]
    return k


def resent_awards(t):
    """the award keys that show a clear old/new pair (by number format) in t: evidence that the contract's actions were re-sent"""
    k = _groups(t)
    g = k.groupby(KEY, sort=False)
    return set(k["award"][g["old_fmt"].transform("any") & g["new_fmt"].transform("any")])


def old_copies(t, resent=frozenset()):
    """boolean Series aligned with the rows of t (a frame with COLUMNS, as text, one row per transaction key): True for the old copies.
    resent: award keys known (from any file of any year) to show clear pairs; the awards that do so in t itself always count. See the top of
    this file for the rule."""
    k = _groups(t)
    g = k.groupby(KEY, sort=False)
    size = g["dollars"].transform("size")
    resent = set(resent) | set(k["award"][g["old_fmt"].transform("any") & g["new_fmt"].transform("any")])
    has_duns = g["duns"].transform("any")
    unclear = k["unclear"] & k["award"].isin(resent)
    k["old"] = (~k["unclear"] & k["plain"]) | (unclear & has_duns & k["duns"])
    k["new"] = (~k["unclear"] & ~k["plain"]) | (unclear & has_duns & ~k["duns"])
    n_new = k.groupby(KEY, sort=False)["new"].transform("sum")
    flagged = pd.Series(False, index=t.index)
    old_rows = k[k["old"] & (size >= 2)]
    flagged.loc[old_rows.index] = old_rows.groupby(KEY, sort=False).cumcount().values < n_new.loc[old_rows.index].values
    same = k[unclear & ~has_duns & (k["dollars"] != 0) & (size >= 2)]
    if len(same):
        flagged.loc[same.index] = same.groupby(KEY, sort=False).cumcount().values < (size.loc[same.index].values // 2)
    return flagged
