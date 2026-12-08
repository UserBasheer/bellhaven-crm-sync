"""Run:  python -m pytest -q
All tests use synthetic data and a fake CRM client - they never call the real API."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import executor
import matcher
import state

BH = "001BH"


def acct(i, name, street, city="Town", st="OH", z="40000", parent=BH, rev=0, ar=0, **kw):
    a = dict(account_id=i, name=name, parent_id=parent, parent_name="Bellhaven Senior Living (Parent Account)" if parent == BH else ("Other Co" if parent else ""),
             billing_street=street, billing_city=city, billing_state=st, billing_zip=z, care_type="Assisted Living",
             status="Active", phone="", lifetime_revenue=rev, outstanding_ar=ar, chow_current_account="",
             duplicate_of_account="", note="")
    a.update(kw)
    return a


def loc(slug, name, street, city="Town", st="OH", z="40000", admin="", care=("Assisted Living",)):
    return dict(slug=slug, name=name, street=street, city=city, state=st, zip=z, care_offerings=list(care),
                administrator=admin, phone="(000) 000-0000", url=f"http://x/{slug}", found_via="directory")


PARENT = acct(BH, "Bellhaven Senior Living (Parent Account)", "", city="", parent="")
OTHER = acct("001OT", "Other Co (Parent Account)", "", city="", parent="")


def types(props):
    return sorted(p["type"] for p in props)


# ---------------- normalization ----------------
def test_street_normalization():
    assert matcher.norm_street("199 Barks Road West") == matcher.norm_street("199 Barks Rd W")
    assert matcher.norm_street("4850 Northwest Sylvania Avenue") == matcher.norm_street("4850 NW Sylvania Ave")
    assert matcher.norm_street("3313 Wilmington Pk") == matcher.norm_street("3313 Wilmington Pike")


def test_name_normalization_ignores_formatting_only():
    assert matcher.norm_name("Bellhaven Rehab and Nursing of Grove City") == matcher.norm_name("Bellhaven Rehabilitation & Nursing of Grove City")
    assert matcher.norm_name("Bellhaven Health Care Center of Ashland") == matcher.norm_name("Bellhaven Healthcare Centre of Ashland")
    assert matcher.norm_name("Arbors at Bellhaven Dayton") == matcher.norm_name("The Arbors at Bellhaven - Dayton")


# ---------------- matching / classification ----------------
def test_confident_match_has_no_proposal():
    props, conf = matcher.match([loc("a", "Bellhaven of A", "1 Main Street")],
                                [PARENT, acct("1", "Bellhaven of A", "1 Main St")], [])
    assert props == [] and len(conf) == 1


def test_same_name_other_state_is_not_a_match():
    props, _ = matcher.match([loc("am", "Amberly Manor", "4 Darrow Rd")],
                             [PARENT, acct("9", "Amberly Manor", "9 Peak Rd", city="Colorado Springs", st="CO", parent="")], [])
    assert types(props) == ["CREATE"]
    assert any("Colorado Springs" in e for e in props[0]["evidence"])


def test_sop_chow_when_revenue_and_ar():
    props, _ = matcher.match([loc("t", "Bellhaven of T", "45 St Lawrence Dr")],
                             [PARENT, OTHER, acct("2", "Bellhaven of T", "45 St Lawrence Dr", parent="001OT", rev=84000, ar=12400)], [])
    assert types(props) == ["CHOW"]
    ops = props[0]["ops"]
    assert ops[0]["op"] == "create" and ops[0]["fields"]["parent_id"] == BH
    assert ops[1]["fields"] == {"chow_current_account": "$new"}      # old account: ONLY the chow link


def test_sop_direct_reparent_when_ar_zero():
    props, _ = matcher.match([loc("l", "Bellhaven of L", "3 Cole St")],
                             [PARENT, OTHER, acct("3", "Bellhaven of L", "3 Cole St", parent="001OT", rev=47000, ar=0)], [])
    assert types(props) == ["REPARENT"]


def test_duplicates_and_survivor_prefers_admin_contact():
    accounts = [PARENT, acct("A1", "Bellhaven of O", "1120 W Main St"), acct("A2", "Bellhaven of O", "1120 West Main Street")]
    contacts = [{"account_id": "A2", "name": "Gloria Lambert", "is_active": True}]
    props, _ = matcher.match([loc("o", "Bellhaven of O", "1120 W Main St", admin="Gloria Lambert")], accounts, contacts)
    assert types(props) == ["DUPLICATE"]
    assert props[0]["account_id"] == "A1" and props[0]["ops"][0]["fields"]["duplicate_of_account"] == "A2"


def test_unlisted_bellhaven_account_flagged_not_reparented():
    props, _ = matcher.match([], [PARENT, acct("5", "Bellhaven of Gone", "5 Lost Rd", rev=1, ar=1)], [])
    assert types(props) == ["FLAG_UNLISTED"]
    assert props[0]["ops"][0]["fields"] == {"status": "Needs Review"}


def test_superseded_accounts_are_ignored_on_rerun():
    """After a CHOW is applied the old account has chow_current_account set: it must not
    be seen as a duplicate of the new account on the next run."""
    accounts = [PARENT, OTHER,
                acct("old", "Bellhaven of T", "45 St Lawrence Dr", parent="001OT", rev=1, ar=1, chow_current_account="new"),
                acct("new", "Bellhaven of T", "45 St Lawrence Dr")]
    props, conf = matcher.match([loc("t", "Bellhaven of T", "45 St Lawrence Dr")], accounts, [])
    assert props == [] and conf[0]["account_id"] == "new"


# ---------------- state: re-runs are safe ----------------
def test_rerun_does_not_repropose_decided(tmp_path):
    db = state.connect(str(tmp_path / "s.db"))
    props, _ = matcher.match([], [PARENT, acct("5", "Bellhaven of Gone", "5 Lost Rd")], [])
    assert state.save_run(db, props, [], 0, 2) == (1, 0)
    state.decide(db, props[0]["key"], "rejected", "me", "keep it")
    assert state.save_run(db, props, [], 0, 2) == (0, 1)          # skipped, not re-proposed
    assert state.list_proposals(db, "pending") == []


# ---------------- executor ----------------
class FakeCRM:
    def __init__(self, accounts):
        self.a = {x["account_id"]: dict(x) for x in accounts}
        self.n = 0

    def get_account(self, i):
        return dict(self.a[i])

    def update_account(self, i, fields):
        self.a[i].update(fields)
        return self.a[i]

    def create_account(self, fields):
        self.n += 1
        new = dict(fields, account_id=f"NEW{self.n}")
        self.a[new["account_id"]] = new
        return new


def test_executor_chow_creates_then_links():
    old = acct("2", "Bellhaven of T", "45 St Lawrence Dr", parent="001OT", rev=84000, ar=12400)
    crm = FakeCRM([PARENT, OTHER, old])
    props, _ = matcher.match([loc("t", "Bellhaven of T", "45 St Lawrence Dr")], [PARENT, OTHER, old], [])
    executor.apply(crm, props[0])
    assert crm.a["NEW1"]["parent_id"] == BH
    assert crm.a["2"]["chow_current_account"] == "NEW1"
    assert crm.a["2"]["parent_id"] == "001OT"                       # old parent untouched


def test_executor_refuses_stale_proposal():
    a = acct("3", "Bellhaven of L", "3 Cole St", parent="001OT")
    props, _ = matcher.match([loc("l", "Bellhaven of L", "3 Cole St")], [PARENT, OTHER, a], [])
    crm = FakeCRM([PARENT, OTHER, dict(a, parent_id=BH)])           # someone already fixed it by hand
    try:
        executor.apply(crm, props[0])
        assert False, "should have raised"
    except executor.StaleProposal:
        pass


def test_executor_appends_note():
    a = acct("3", "Bellhaven of L", "3 Cole St", parent="001OT", note="existing note")
    props, _ = matcher.match([loc("l", "Bellhaven of L", "3 Cole St")], [PARENT, OTHER, a], [])
    crm = FakeCRM([PARENT, OTHER, a])
    executor.apply(crm, props[0])
    assert crm.a["3"]["note"].startswith("existing note\n[")
