"""
18b_remove_old_copies.py - one-time repair of the yearly tables made from the November 10, 2026 downloads (release history-v1): leave out
the OLD COPIES of re-sent Defense actions (what they are, how they are found, and how the rule was checked: old_copies.py and
docs/download-integrity.md) and write the cleaned tables (release history-v2) to a SEPARATE folder. history-v1 is never changed.

What changes, and what does not
  award_year_FY<fy>.parquet    the rows of the contracts that have old copies are recomputed without them, with the code that made the table
                               (18_history_build.py: file_totals, combine_totals). Every other row stays exactly as it was.
  base_actions_FY<fy>.parquet  unchanged, byte for byte: it holds one row per contract, and an old copy is the same contract.
  history_FY<fy>.json          as in history-v1, with the smaller counts and a section "old_copies_removed".
  old_copies_removed.parquet   one row per removed action, so anyone can check that history-v1 minus this list gives history-v2 (--check).
The rule is applied to the Defense files only (it finds no old copies in the civilian files: checked on every year, November 2026). The civilian
files are read too, because some contracts have actions in both.

It needs the raw files of the November 10 download (<DATA>/history/FY<fy>/), so it can only be run where they were kept. Those files
are trusted because every contract that has no old copies comes out of them exactly as in the published, verified table (and their row
count is the table's); if one does not, the script stops and writes nothing. Everyone else can check the result:
  python -I scripts/18b_remove_old_copies.py --check FOLDER_OF_HISTORY_V2 [--v1 FOLDER_OF_HISTORY_V1]
(history-v1 is taken from <DATA>/history/processed when --v1 is not given).

Usage:  python -I scripts/18b_remove_old_copies.py [FY ...] [--out FOLDER]      (default: every year present; FOLDER: <DATA>/history/cleaned)
        python -I scripts/18b_remove_old_copies.py --check FOLDER [--v1 FOLDER]
Input : <DATA>/history/FY<fy>/*.zip and their download records, <DATA>/history/processed/ (the tables of history-v1)
Output: FOLDER/base_actions_FY<fy>.parquet, award_year_FY<fy>.parquet, history_FY<fy>.json, old_copies_removed.parquet,
        resent_awards.parquet (the contracts with clear old/new pairs, used by the rule), cleaning_report.json
"""
import argparse
import glob
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import zipfile

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import old_copies as oc  # noqa: E402
from common import DATA  # noqa: E402

_spec = importlib.util.spec_from_file_location("hist18", os.path.join(HERE, "18_history_build.py"))
H18 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H18)

DEFENSE = "DEFENSE__"
READ_COLS = oc.COLUMNS + ["action_type_code", "award_id_piid"]          # what is read from the raw files, as text
LIST_COLS = ["fy", "contract_award_unique_key", "award_id_piid", "modification_number", "action_date", "action_type_code",
             "federal_action_obligation", "base_and_all_options_value", "base_and_exercised_options_value", "transaction_number",
             "contract_transaction_unique_key"]
ADDITIVE = ["n_tx", "obligation_sum", "value_sum", "exercised_sum", "n_options", "n_scope_changes", "n_terminations"]
MONEY_TOLERANCE = 0.02                  # dollars: how far sums of cents may differ after floating-point addition


def read_text(path, columns=READ_COLS):
    """one raw file's transactions, only the needed columns, as text, one row per transaction key (as the build reads them)"""
    z = zipfile.ZipFile(path)
    frames = [pd.read_csv(z.open(n), dtype=str, keep_default_na=False, usecols=lambda c: c in columns)
              for n in z.namelist() if "Transactions" in n and n.endswith(".csv")]
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)
    return df.drop_duplicates("contract_transaction_unique_key") if len(df) else df


def is_defense(path):
    return os.path.basename(path).startswith(DEFENSE)


def defense_files(src, fy):
    zips, check, _ = H18.files_and_verification(src, fy)
    return [z for z in zips if is_defense(z)], check


def years_with_tables(processed):
    return sorted(int(m.group(1)) for p in glob.glob(os.path.join(processed, "award_year_FY*.parquet"))
                  if (m := re.search(r"award_year_FY(\d{4})\.parquet$", p)))


def scan_resent(years, raw_root, out):
    """the evidence for the rule's second clue: contracts with a clear old/new pair in any Defense file of any of the years.
    Kept in out/resent_awards.parquet (contract key, how many files show a pair) and reused."""
    cache = os.path.join(out, "resent_awards.parquet")
    if os.path.exists(cache):
        return set(pd.read_parquet(cache).contract_award_unique_key)
    counts = {}
    for fy in years:
        files, _ = defense_files(os.path.join(raw_root, f"FY{fy}"), fy)
        for p in files:
            for a in oc.resent_awards(read_text(p, oc.COLUMNS)):
                counts[a] = counts.get(a, 0) + 1
        print(f"  evidence FY{fy}: {len(counts):,} contracts with clear old/new pairs so far", flush=True)
    pd.DataFrame({"contract_award_unique_key": list(counts), "files_with_a_pair": list(counts.values())}).to_parquet(cache, index=False)
    return set(counts)


def removed_rows(t, flags, fy):
    """the list entries (LIST_COLS) of the flagged rows of t"""
    r = t[flags].copy()
    r["fy"] = fy
    r["transaction_number"] = r["contract_transaction_unique_key"].str.rsplit("_", n=1).str[1]
    for c in ("federal_action_obligation", "base_and_all_options_value", "base_and_exercised_options_value"):
        r[c] = pd.to_numeric(r[c], errors="coerce")
    return r[LIST_COLS]


def clean_year(fy, raw_dir, processed, out, resent):
    """make the cleaned tables of one year; returns the per-year report"""
    files, check, _ = H18.files_and_verification(raw_dir, fy)
    if not any(is_defense(z) for z in files):
        sys.exit(f"FY{fy}: no Defense downloads in {raw_dir}")
    with open(os.path.join(processed, f"history_FY{fy}.json"), encoding="utf-8") as f:
        record = json.load(f)
    if record.get("verified") is not True:
        sys.exit(f"FY{fy}: the record of the published table does not say verified; nothing was written")
    parts, removed, n_raw = [], [], 0
    for p in files:
        t = read_text(p)
        n_raw += len(t)
        flags = oc.old_copies(t, resent) if is_defense(p) else pd.Series(False, index=t.index)
        if flags.any():
            removed.append(removed_rows(t, flags, fy))
        tx = H18.prepare(t[~flags].drop(columns=["award_id_piid", "recipient_duns"]).copy())
        parts.append(H18.file_totals(tx))
        print(f"  {os.path.basename(p)}: {len(t):,} transactions, {int(flags.sum()):,} old copies", flush=True)
    if n_raw != record.get("transactions"):
        sys.exit(f"FY{fy}: the raw files hold {n_raw:,} actions but the published table was made from {record.get('transactions')}; nothing was written")
    totals = H18.combine_totals(parts, fy)
    rem = pd.concat(removed, ignore_index=True) if removed else pd.DataFrame(columns=LIST_COLS)
    affected = set(rem.contract_award_unique_key)
    v1 = pd.read_parquet(os.path.join(processed, f"award_year_FY{fy}.parquet"))
    same = check_unaffected(v1, totals, affected, fy)
    v2 = splice(v1, totals, affected)
    report = {"fy": fy, "rows_read": n_raw, "rows_removed": int(len(rem)), "contracts": len(affected),
              "dollars_removed": float(rem.federal_action_obligation.sum()) if len(rem) else 0.0,
              "unaffected_contracts_identical": same, "table_rows": int(len(v2)), "raw_files_have_row_count_records": bool(check["verified"])}
    write_year(fy, v1, v2, rem, processed, out, report)
    return report, rem


def check_unaffected(v1, totals, affected, fy):
    """every contract WITHOUT old copies must come out exactly as in the history-v1 table (all columns); stops the script if not"""
    d = totals[~totals.contract_award_unique_key.isin(affected)].set_index("contract_award_unique_key").sort_index()
    o = v1[~v1.contract_award_unique_key.isin(affected)].set_index("contract_award_unique_key").sort_index()
    if len(d) != len(o) or (d.index != o.index).any():
        sys.exit(f"FY{fy}: the raw files do not give the same contracts as the table ({len(d):,} and {len(o):,}); nothing was written")
    cols = [c for c in v1.columns if c != "contract_award_unique_key"]
    for c in cols:
        a, b = d[c], o[c]
        ok = ((a == b) | (a.isna() & b.isna())) if c != "fy" else (a.astype(int) == b.astype(int))
        if not bool(ok.all()):
            sys.exit(f"FY{fy}: {int((~ok).sum()):,} unaffected contracts differ in column {c}; nothing was written")
    return int(len(d))


def splice(v1, totals, affected):
    """v1 with the rows of the affected contracts replaced by their recomputed values, in the same order and with the same column types"""
    v2 = v1.copy()
    mask = v2.contract_award_unique_key.isin(affected)
    if not mask.any():
        return v2
    new = totals[totals.contract_award_unique_key.isin(affected)].set_index("contract_award_unique_key")
    pos = v2.index[mask]
    keys = v2.loc[pos, "contract_award_unique_key"]
    missing = set(affected) - set(keys)
    if missing or len(new) != len(pos):
        sys.exit(f"{len(missing)} affected contracts are not in the history-v1 table; nothing was written")
    new = new.loc[keys.values]
    for c in v2.columns:
        if c == "contract_award_unique_key":
            continue
        values = new[c].values
        v2.loc[pos, c] = pd.Series(values, index=pos).astype(v2[c].dtype) if c != "last_action_date" else pd.Series(pd.DatetimeIndex(values), index=pos).astype(v2[c].dtype)
    return v2


def write_year(fy, v1, v2, rem, processed, out, report):
    os.makedirs(out, exist_ok=True)
    for name in (f"base_actions_FY{fy}.parquet",):
        shutil.copyfile(os.path.join(processed, name), os.path.join(out, name))
    v2.to_parquet(os.path.join(out, f"award_year_FY{fy}.parquet"), index=False, compression="zstd")
    with open(os.path.join(processed, f"history_FY{fy}.json"), encoding="utf-8") as f:
        counts = json.load(f)
    before_tx, before_dollars = int(v1.n_tx.sum()), float(v1.obligation_sum.sum())
    if counts.get("transactions") != before_tx:
        sys.exit(f"FY{fy}: the table ({before_tx:,}) and history_FY{fy}.json ({counts.get('transactions')}) disagree; nothing was written")
    counts["transactions"] = int(v2.n_tx.sum())
    counts["old_copies_removed"] = {"rows": int(len(rem)), "dollars": round(report["dollars_removed"], 2), "contracts": report["contracts"],
                                    "transactions_before": before_tx, "dollars_before": round(before_dollars, 2),
                                    "made_by": "18b_remove_old_copies.py", "explained_in": "docs/download-integrity.md"}
    H18.write_json(counts, os.path.join(out, f"history_FY{fy}.json"))
    report["transactions_before"], report["transactions_after"] = before_tx, counts["transactions"]
    report["dollars_before"], report["dollars_after"] = before_dollars, float(v2.obligation_sum.sum())
    d = report["dollars_before"] - report["dollars_after"] - report["dollars_removed"]
    if abs(d) > MONEY_TOLERANCE * max(1, report["contracts"]):
        sys.exit(f"FY{fy}: dollars do not add up (off by {d:.2f}); the table was written but must not be used")
    if before_tx - counts["transactions"] != report["rows_removed"]:
        sys.exit(f"FY{fy}: transactions do not add up; the table was written but must not be used")


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_against_v1(folder, v1_folder):
    """that history-v1 minus the published list of removed actions is history-v2, year by year and contract by contract
    (the additive columns), and that base_actions is unchanged; returns the problems found (empty when all is well)"""
    problems = []
    listing = pd.read_parquet(os.path.join(folder, "old_copies_removed.parquet"))
    for fy in years_with_tables(v1_folder):
        a1 = pd.read_parquet(os.path.join(v1_folder, f"award_year_FY{fy}.parquet"))
        a2 = pd.read_parquet(os.path.join(folder, f"award_year_FY{fy}.parquet"))
        if list(a1.columns) != list(a2.columns) or len(a1) != len(a2) or (a1.contract_award_unique_key != a2.contract_award_unique_key).any():
            problems.append(f"FY{fy}: the two tables do not hold the same contracts in the same order")
            continue
        r = listing[listing.fy == fy]
        agg = r.assign(n_tx=1, obligation_sum=r.federal_action_obligation.fillna(0), value_sum=r.base_and_all_options_value.fillna(0),
                       exercised_sum=r.base_and_exercised_options_value.fillna(0), n_options=r.action_type_code.isin(H18.OPTION).astype(int),
                       n_scope_changes=r.action_type_code.isin(H18.SCOPE).astype(int),
                       n_terminations=r.action_type_code.isin(H18.TERMINATION).astype(int)).groupby("contract_award_unique_key")[ADDITIVE].sum()
        exp = a1.set_index("contract_award_unique_key")[ADDITIVE].astype(float)
        exp.loc[agg.index, ADDITIVE] = exp.loc[agg.index, ADDITIVE] - agg.astype(float)
        got = a2.set_index("contract_award_unique_key")[ADDITIVE].astype(float)
        off = ((exp - got).abs() > MONEY_TOLERANCE).any(axis=1)
        if off.any():
            problems.append(f"FY{fy}: {int(off.sum()):,} contracts do not equal history-v1 minus the removed actions")
        unaffected = ~a1.contract_award_unique_key.isin(set(agg.index))
        u1, u2 = a1[unaffected].reset_index(drop=True), a2[unaffected].reset_index(drop=True)
        if not u1.equals(u2):
            problems.append(f"FY{fy}: a contract without removed actions changed")
        b1, b2 = (os.path.join(d, f"base_actions_FY{fy}.parquet") for d in (v1_folder, folder))
        if file_hash(b1) != file_hash(b2):
            problems.append(f"FY{fy}: base_actions differs from history-v1")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("years", nargs="*", type=int)
    ap.add_argument("--out", default=None)
    ap.add_argument("--check", metavar="FOLDER", default=None)
    ap.add_argument("--v1", metavar="FOLDER", default=None)
    ap.add_argument("--raw", metavar="FOLDER", default=None, help="folder that holds FY<year> raw downloads (default <DATA>/history)")
    args = ap.parse_args(argv)
    processed = args.v1 or os.path.join(DATA, "history", "processed")
    if args.check:
        problems = check_against_v1(args.check, processed)
        for p in problems:
            print("PROBLEM:", p)
        print("history-v2 equals history-v1 minus the removed actions, for every year." if not problems else f"{len(problems)} problems found.")
        return 1 if problems else 0
    raw = args.raw or os.path.join(DATA, "history")
    out = args.out or os.path.join(DATA, "history", "cleaned")
    if os.path.abspath(out) == os.path.abspath(processed):
        sys.exit("--out must not be the folder of history-v1 (history-v1 is never changed)")
    os.makedirs(out, exist_ok=True)
    years = args.years or years_with_tables(processed)
    every_year = years_with_tables(processed)
    print(f"evidence (contracts with clear old/new pairs) from {len(every_year)} years", flush=True)
    resent = scan_resent(every_year, raw, out)
    print(f"  {len(resent):,} contracts", flush=True)
    listing, reports = [], []
    for fy in years:
        print(f"FY{fy}", flush=True)
        rep, rem = clean_year(fy, os.path.join(raw, f"FY{fy}"), processed, out, resent)
        reports.append(rep)
        listing.append(rem)
        print(f"  removed {rep['rows_removed']:,} actions of {rep['contracts']:,} contracts (${rep['dollars_removed'] / 1e9:.3f} bn); "
              f"all {rep['unaffected_contracts_identical']:,} other contracts of the year came out identical", flush=True)
    if not args.years:
        pd.concat(listing, ignore_index=True).to_parquet(os.path.join(out, "old_copies_removed.parquet"), index=False)
        H18.write_json({"years": reports}, os.path.join(out, "cleaning_report.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
