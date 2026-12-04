"""Offline tests for scripts/old_copies.py (the rule that finds the old copies of re-sent Defense actions) and for
scripts/18b_remove_old_copies.py (the repair made with it). Small made-up files; no network."""
import contextlib
import csv
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from decimal import Decimal

import pandas as pd

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)
import old_copies as oc  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = load("remove_old_copies_18b", "18b_remove_old_copies.py")


def row(award, mod, txn, dollars, old=True, value=None, duns="123456789", date="2019-01-10", atype="B", exercised=None):
    """one transaction row; old=True prints the option values with two decimals (the old record), old=False the computer way"""
    value = dollars if value is None else value
    exercised = value if exercised is None else exercised

    def fmt(v):
        if old:
            return f"{float(v):.2f}"
        if abs(float(v)) >= 1e7:                              # Java's Double.toString switches to 1.05271602229E9 at ten million
            m, e = f"{Decimal(repr(float(v))).normalize():E}".split("E")
            return (m if "." in m else m + ".0") + "E" + str(int(e))
        return repr(float(v))                                 # below that it prints like Python: 0.0, 4879667.16, 19500.0
    return dict(contract_transaction_unique_key=f"9700_-NONE-_{award}_{mod}_-NONE-_{txn}", contract_award_unique_key=f"CONT_AWD_{award}_9700_-NONE-_-NONE-",
                award_id_piid=award, modification_number=mod, action_date=date, action_type_code=atype, federal_action_obligation=f"{float(dollars):.2f}",
                base_and_all_options_value=fmt(value), base_and_exercised_options_value=fmt(exercised), recipient_duns=duns if duns else "")


def frame(*rows):
    return pd.DataFrame(list(rows)).astype(str)


def flagged(t, resent=frozenset()):
    f = oc.old_copies(t, resent)
    return sorted(t.contract_transaction_unique_key[f].str.rsplit("_", n=1).str[1])


class Rule(unittest.TestCase):
    def test_values_that_say_nothing(self):
        v = pd.Series([0.0, 4879667.16, 19500.0, 1356341.8, 12000000.16, 0.05, -4879667.16, 374.29])
        self.assertEqual(oc.says_nothing(v).tolist(), [False, True, False, False, False, True, True, True])

    def test_two_records_re_sent_the_old_ones_go(self):
        # the pattern of one Army contract: two actions in one modification, each re-sent under another number
        t = frame(row("A1", "0", 1, 1052716022.29, old=True), row("A1", "0", 2, 755424119.0, old=True),
                  row("A1", "0", 16, 1052716022.29, old=False, duns=""), row("A1", "0", 14, 755424119.0, old=False, duns=""))
        self.assertEqual(flagged(t), ["1", "2"])

    def test_zero_dollar_pair_by_format(self):
        t = frame(row("A1", "P00001", 1, 0, old=True), row("A1", "P00001", 16, 0, old=False, duns=""))
        self.assertEqual(flagged(t), ["1"])
        both_old = frame(row("A1", "P00002", 1, 0, old=True, duns="123"), row("A1", "P00002", 6, 0, old=True, duns=""))
        self.assertEqual(flagged(both_old), [])                  # two genuine $0 actions, one without a company id

    def test_genuine_identical_actions_stay(self):
        # after the old copies are removed, the contract keeps its two genuine $107.9 million actions
        t = frame(row("W52", "0", 1, 107888708.0), row("W52", "0", 2, 107888708.0),
                  row("W52", "0", 14, 107888708.0, old=False, duns=""), row("W52", "0", 16, 107888708.0, old=False, duns=""))
        self.assertEqual(flagged(t), ["1", "2"])
        only_new = frame(row("W52", "0", 14, 107888708.0, old=False, duns=""), row("W52", "0", 16, 107888708.0, old=False, duns=""))
        self.assertEqual(flagged(only_new), [])

    def test_company_id_clue_needs_the_contract_to_be_re_sent(self):
        pair = (row("B2", "P00007", 6, 19168.84, old=True, duns="013731815"), row("B2", "P00007", 15, 19168.84, old=False, duns=""))
        t = frame(*pair)
        self.assertTrue((t.base_and_all_options_value == "19168.84").all())        # this value prints the same both ways
        self.assertEqual(flagged(t), [])                                            # no evidence that the contract was re-sent
        self.assertEqual(flagged(t, {"CONT_AWD_B2_9700_-NONE-_-NONE-"}), ["6"])     # evidence from another file or year
        more = frame(*pair, row("B2", "P00008", 1, 0, old=True), row("B2", "P00008", 16, 0, old=False, duns=""))
        self.assertEqual(flagged(more), ["1", "6"])                                 # evidence in the same file
        self.assertEqual(flagged(frame(row("B2", "P00007", 6, 19168.84), row("B2", "P00007", 15, 19168.84)),
                                 {"CONT_AWD_B2_9700_-NONE-_-NONE-"}), [])            # both have a company id: no pair

    def test_after_the_company_id_disappeared(self):
        evidence = {"CONT_AWD_C3_9700_-NONE-_-NONE-"}
        pair = frame(row("C3", "P00001", 1, 11335.81, old=True, duns="", date="2023-04-19"), row("C3", "P00001", 0, 11335.81, old=False, duns="", date="2023-04-19"))
        self.assertEqual(flagged(pair), [])                                         # nothing to go on
        self.assertEqual(len(flagged(pair, evidence)), 1)                           # one of the two identical actions
        zero = frame(row("C3", "P00002", 1, 0.0, old=True, value=11335.81, duns="", date="2023-04-19"),
                     row("C3", "P00002", 0, 0.0, old=False, value=11335.81, duns="", date="2023-04-19"))
        self.assertEqual(flagged(zero, evidence), [])                               # zero dollars: left alone

    def test_different_dollars_or_values_are_never_a_pair(self):
        t = frame(row("D4", "0", 1, 100.0, old=True), row("D4", "0", 16, 200.0, old=False, duns=""),
                  row("D4", "P1", 1, 100.0, old=True, value=100.0), row("D4", "P1", 16, 100.0, old=False, value=250.0, duns=""),
                  row("D4", "P2", 1, 100.0, old=True, date="2019-01-10"), row("D4", "P2", 16, 100.0, old=False, date="2019-01-11", duns=""))
        self.assertEqual(flagged(t), [])

    def test_lone_rows_and_more_old_than_new(self):
        t = frame(row("E5", "0", 1, 100.0, old=True), row("E5", "0", 2, 100.0, old=True), row("E5", "0", 3, 100.0, old=True),
                  row("E5", "0", 16, 100.0, old=False, duns=""))
        self.assertEqual(len(flagged(t)), 1)                     # one old copy per replacement, never more
        self.assertEqual(flagged(frame(row("F6", "0", 1, 100.0, old=True))), [])

    def test_evidence_function(self):
        t = frame(row("G7", "0", 1, 0, old=True), row("G7", "0", 16, 0, old=False, duns=""), row("H8", "0", 1, 0, old=True))
        self.assertEqual(oc.resent_awards(t), {"CONT_AWD_G7_9700_-NONE-_-NONE-"})


class Repair(unittest.TestCase):
    """18b on a small made-up year: the affected contract is recomputed, everything else is exactly as before, the list adds up"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="fcc_test_18b_")
        cls.src = os.path.join(cls.tmp, "raw", "history", "FY2019")
        cls.processed = os.path.join(cls.tmp, "raw", "history", "processed")
        cls.out = os.path.join(cls.tmp, "cleaned")
        os.makedirs(cls.src)
        os.makedirs(cls.processed)
        B = R.H18
        more = ["parent_award_id_piid", "award_type_code", "award_or_idv_flag", "awarding_agency_name", "awarding_sub_agency_name", "awarding_office_code",
                "solicitation_identifier", "product_or_service_code", "naics_code", "extent_competed_code", "solicitation_procedures_code",
                "type_of_set_aside_code", "number_of_offers_received", "type_of_contract_pricing_code", "recipient_uei"]
        cols = list(dict.fromkeys(list(row("x", "0", 1, 1).keys()) + more + list(B.BASE_COLS) + list(B.VENDOR_COLS)))

        def base(d, i):
            d.update(award_type_code="D", award_or_idv_flag="AWARD", awarding_agency_name="Department of Defense", extent_competed_code="A",
                     number_of_offers_received=str(i), recipient_uei="UEI" + d["award_id_piid"])
            return d

        def write(name, rows):
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({c: r.get(c, "") for c in cols})
            with zipfile.ZipFile(os.path.join(cls.src, name), "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("Contracts_PrimeTransactions_1.csv", buf.getvalue())
        oct_rows = [base(row("ARMY1", "0", 1, 1000000.0, old=True, date="2018-10-05", atype=""), 2),
                    base(row("ARMY1", "0", 16, 1000000.0, old=False, duns="", date="2018-10-05", atype=""), 2),
                    base(row("ARMY1", "P00001", 1, 500.0, old=True, date="2018-10-20", atype="G"), 2),
                    base(row("ARMY1", "P00001", 16, 500.0, old=False, duns="", date="2018-10-20", atype="G"), 2),
                    base(row("NAVY1", "0", 1, 400.0, old=True, date="2018-10-09", atype=""), 1),
                    base(row("NAVY1", "P00001", 1, 40.0, old=True, date="2018-10-21", atype="C"), 1)]
        nov_rows = [base(row("ARMY1", "P00002", 1, 25.0, old=True, date="2018-11-02", atype="B"), 2),
                    base(row("ARMY1", "P00002", 16, 25.0, old=False, duns="", date="2018-11-02", atype="B"), 2),
                    base(row("NAVY2", "0", 1, 77.0, old=True, date="2018-11-07", atype=""), 3)]
        write("DEFENSE__FY2019M01.zip", oct_rows)
        write("DEFENSE__FY2019M02.zip", nov_rows)
        cls.files = {}
        for label, name in (("FY2019M01", "DEFENSE__FY2019M01.zip"), ("FY2019M02", "DEFENSE__FY2019M02.zip")):
            n = {"FY2019M01": 6, "FY2019M02": 3}[label]
            with open(os.path.join(cls.src, f"manifest_{label}.json"), "w") as f:
                json.dump({"window": label, "path": name, "verified": True, "done": True, "received_rows": n, "expected_rows": n}, f)
        # the tables of history-v1 are made by the build from the same files; the verification record is made up
        old_data, old_argv = B.DATA, sys.argv
        B.DATA = os.path.join(cls.tmp, "raw")
        cls.verification = B.H17.civ.dl.verification
        try:
            sys.argv = ["18_history_build.py", "2019"]
            with contextlib.redirect_stdout(io.StringIO()):
                B.main()
        finally:
            B.DATA, sys.argv = old_data, old_argv
        for name in os.listdir(cls.processed):                                      # the published record says verified
            if name.startswith("history_FY"):
                with open(os.path.join(cls.processed, name), encoding="utf-8") as f:
                    d = json.load(f)
                d["verified"] = True
                with open(os.path.join(cls.processed, name), "w", encoding="utf-8") as f:
                    json.dump(d, f)
        cls.real_check = R.H18.files_and_verification
        R.H18.files_and_verification = lambda src, fy: (sorted(os.path.join(src, n) for n in os.listdir(src) if n.endswith(".zip")),
                                                        {"verified": True, "problems": []}, [])

    @classmethod
    def tearDownClass(cls):
        R.H18.files_and_verification = cls.real_check
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(self.out, ignore_errors=True)
        with contextlib.redirect_stdout(io.StringIO()):
            code = R.main(["--raw", os.path.join(self.tmp, "raw", "history"), "--v1", self.processed, "--out", self.out])
        self.assertEqual(code, 0)
        self.v1 = pd.read_parquet(os.path.join(self.processed, "award_year_FY2019.parquet")).set_index("contract_award_unique_key")
        self.v2 = pd.read_parquet(os.path.join(self.out, "award_year_FY2019.parquet")).set_index("contract_award_unique_key")

    def test_the_affected_contract_is_recomputed(self):
        a = self.v2.loc["CONT_AWD_ARMY1_9700_-NONE-_-NONE-"]
        b = self.v1.loc["CONT_AWD_ARMY1_9700_-NONE-_-NONE-"]
        self.assertEqual((b.n_tx, a.n_tx), (6, 3))
        self.assertEqual((b.obligation_sum, a.obligation_sum), (2001050.0, 1000525.0))
        self.assertEqual((b.n_options, a.n_options), (2, 1))
        self.assertEqual((b.n_scope_changes, a.n_scope_changes), (2, 1))
        self.assertEqual((b.value_sum, a.value_sum), (2001050.0, 1000525.0))
        self.assertEqual((b.value_max, a.value_max, b.value_last, a.value_last), (1000000.0, 1000000.0, 25.0, 25.0))
        self.assertEqual(str(a.last_action_date.date()), "2018-11-02")

    def test_everything_else_is_exactly_as_before(self):
        for k in ("CONT_AWD_NAVY1_9700_-NONE-_-NONE-", "CONT_AWD_NAVY2_9700_-NONE-_-NONE-"):
            pd.testing.assert_series_equal(self.v1.loc[k], self.v2.loc[k])
        self.assertEqual(list(self.v1.index), list(self.v2.index))                 # same order
        self.assertEqual([str(t) for t in self.v1.dtypes], [str(t) for t in self.v2.dtypes])

    def test_base_actions_are_unchanged(self):
        with open(os.path.join(self.processed, "base_actions_FY2019.parquet"), "rb") as f, open(os.path.join(self.out, "base_actions_FY2019.parquet"), "rb") as g:
            self.assertEqual(f.read(), g.read())

    def test_json_and_list(self):
        with open(os.path.join(self.out, "history_FY2019.json"), encoding="utf-8") as f:
            j = json.load(f)
        o = j["old_copies_removed"]
        self.assertEqual((o["rows"], o["contracts"], o["transactions_before"], j["transactions"]), (3, 1, 9, 6))
        self.assertEqual(o["dollars"], 1000525.0)
        self.assertEqual(o["dollars_before"] - o["dollars"], 1000525.0 + 400.0 + 40.0 + 77.0)
        lst = pd.read_parquet(os.path.join(self.out, "old_copies_removed.parquet"))
        self.assertEqual(sorted(lst.transaction_number.unique()), ["1"])
        self.assertEqual(len(lst), 3)
        self.assertTrue((lst.fy == 2019).all())

    def test_check_passes_and_finds_tampering(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.main(["--check", self.out, "--v1", self.processed]), 0)
        self.assertEqual(R.check_against_v1(self.out, self.processed), [])
        p = os.path.join(self.out, "award_year_FY2019.parquet")
        t = pd.read_parquet(p)
        t.loc[t.contract_award_unique_key.str.contains("NAVY1"), "obligation_sum"] += 10
        t.to_parquet(p, index=False)
        self.assertTrue(R.check_against_v1(self.out, self.processed))

    def test_an_unverified_record_stops_everything(self):
        p = os.path.join(self.processed, "history_FY2019.json")
        with open(p, encoding="utf-8") as f:
            good = f.read()
        with open(p, "w", encoding="utf-8") as f:
            json.dump(dict(json.loads(good), verified=False), f)
        try:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                R.main(["--raw", os.path.join(self.tmp, "raw", "history"), "--v1", self.processed, "--out", os.path.join(self.tmp, "cleaned2")])
        finally:
            with open(p, "w", encoding="utf-8") as f:
                f.write(good)

    def test_refuses_to_overwrite_history_v1(self):
        with self.assertRaises(SystemExit):
            R.main(["--raw", os.path.join(self.tmp, "raw", "history"), "--v1", self.processed, "--out", self.processed])

    def test_an_unaffected_contract_that_differs_stops_everything(self):
        p = os.path.join(self.processed, "award_year_FY2019.parquet")
        good = pd.read_parquet(p)
        bad = good.copy()
        bad.loc[bad.contract_award_unique_key.str.contains("NAVY1"), "n_tx"] += 1
        bad.to_parquet(p, index=False)
        shutil.rmtree(self.out, ignore_errors=True)
        try:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                R.main(["--raw", os.path.join(self.tmp, "raw", "history"), "--v1", self.processed, "--out", self.out])
        finally:
            good.to_parquet(p, index=False)
        self.assertFalse(os.path.exists(os.path.join(self.out, "award_year_FY2019.parquet")))


if __name__ == "__main__":
    unittest.main()
