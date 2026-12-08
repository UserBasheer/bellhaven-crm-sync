"""Link website locations to CRM accounts and turn every difference into a reviewable proposal.

Nothing in this file writes to the CRM. It only returns a list of proposals; each one carries
the exact API operations to run *if* a human approves it, plus the evidence behind it.

Pipeline for each website location:
  1. Candidate search   - every non-parent, non-superseded CRM account in the same state.
  2. Match rules        - an account is a MATCH when ANY of these holds:
        a. same normalized street + same city           (address is the strongest key)
        b. same city + same zip + near-identical name   (catches bad street data, e.g. a PO Box)
        c. same city + the website's administrator is a contact on the account
     Name-only similarity never creates a match (avoids "Amberly Manor" in Colorado).
  3. Classify
        0 matches  -> CREATE  (new location, show near-misses as evidence)
        2+ matches -> pick a survivor, mark the rest DUPLICATE
        survivor   -> compare fields: parent (with SOP), name, address, care type, status
        no diffs   -> CONFIDENT MATCH (no proposal)
  4. Any account still under the Bellhaven parent that matched no location -> FLAG_UNLISTED
"""
import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher

import config

# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------
STREET_WORDS = {
    "street": "st", "avenue": "ave", "av": "ave", "road": "rd", "boulevard": "blvd",
    "drive": "dr", "lane": "ln", "court": "ct", "place": "pl", "parkway": "pkwy",
    "pk": "pike", "highway": "hwy", "circle": "cir", "terrace": "ter",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}
NAME_WORDS = {"&": "and", "rehab": "rehabilitation", "centre": "center", "ctr": "center"}
NAME_STOPWORDS = {"the", "of", "at"}


def norm_street(s):
    tokens = re.sub(r"[.,#]", " ", (s or "").lower()).split()
    return " ".join(STREET_WORDS.get(t, t) for t in tokens)


def norm_name(s):
    s = (s or "").lower().replace("&", " & ").replace("health care", "healthcare")
    tokens = re.sub(r"[^a-z0-9& ]", " ", s).split()
    tokens = [NAME_WORDS.get(t, t) for t in tokens]
    return " ".join(t for t in tokens if t not in NAME_STOPWORDS)


def name_sim(a, b):
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def norm_person(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


# ---------------------------------------------------------------------------
# Proposal helpers
# ---------------------------------------------------------------------------
def make_key(kind, subject, fingerprint):
    """Stable id for a proposal. Same finding on a later run -> same key -> not re-proposed."""
    raw = json.dumps([kind, subject, fingerprint], sort_keys=True)
    return f"{kind}:{subject}:{hashlib.sha1(raw.encode()).hexdigest()[:10]}"


def proposal(kind, title, subject, ops, evidence, diff, location=None, account=None,
             confidence="high", fingerprint=None):
    return {
        "key": make_key(kind, subject, fingerprint if fingerprint is not None else diff),
        "type": kind,
        "title": title,
        "confidence": confidence,
        "account_id": account["account_id"] if account else None,
        "account_name": account["name"] if account else None,
        "location": location,
        "diff": diff,          # [{field, before, after}] shown in the review UI
        "evidence": evidence,  # human readable bullet points
        "ops": ops,            # API calls executor.py runs on approval
    }


def audit_note(text):
    return f"[{date.today().isoformat()} Bellhaven sync] {text}"


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def match(locations, accounts, contacts):
    by_id = {a["account_id"]: a for a in accounts}
    parent = next(a for a in accounts if a["name"] == config.BELLHAVEN_PARENT_NAME)
    BH = parent["account_id"]

    contacts_by_acct = defaultdict(list)
    for c in contacts:
        if c.get("is_active", True):
            contacts_by_acct[c["account_id"]].append(c)

    def is_parent_account(a):
        return "(Parent Account)" in a["name"] or not a["billing_city"]

    def superseded(a):
        # Already resolved in an earlier run (or by hand): a duplicate loser or a CHOW'd account.
        return bool(a["duplicate_of_account"] or a["chow_current_account"])

    facilities = [a for a in accounts if not is_parent_account(a) and not superseded(a)]

    proposals, confident, matched_ids = [], [], set()

    for loc in locations:
        evidence_base = [f"Website: {loc['name']}, {loc['street']}, {loc['city']}, {loc['state']} "
                         f"{loc['zip']} ({', '.join(loc['care_offerings'])}) - found via {loc['found_via']}"]
        loc_street, admin = norm_street(loc["street"]), norm_person(loc["administrator"])

        matches, near = [], []
        for a in facilities:
            if a["billing_state"] != loc["state"]:
                if name_sim(a["name"], loc["name"]) >= 0.9:
                    near.append((a, f"same name but in {a['billing_city']}, {a['billing_state']}"))
                continue
            same_city = a["billing_city"].lower() == loc["city"].lower()
            same_street = norm_street(a["billing_street"]) == loc_street
            same_zip = a["billing_zip"] == loc["zip"]
            sim = name_sim(a["name"], loc["name"])
            admin_hit = admin and any(norm_person(c["name"]) == admin for c in contacts_by_acct[a["account_id"]])

            reasons = []
            if same_street and same_city:
                reasons.append("same street address")
            if same_city and same_zip and sim >= 0.9:
                reasons.append(f"same name ({sim:.0%}) + city + zip")
            if same_city and admin_hit:
                reasons.append(f"website administrator {loc['administrator']} is a contact on this account")
            if reasons:
                if a["phone"] == loc["phone"]:
                    reasons.append("same phone")
                matches.append((a, reasons, admin_hit))
            elif same_city and (same_zip or sim >= 0.6):
                contact_names = ", ".join(c["name"] for c in contacts_by_acct[a["account_id"]]) or "none"
                near.append((a, f"same city/zip but different street ({a['billing_street']}); "
                                f"contacts: {contact_names}; administrator on website: {loc['administrator']}"))

        # ---------------- no CRM account -> create ----------------
        if not matches:
            ev = evidence_base + ["No CRM account at this address, or with this name in this city."]
            ev += [f"Rejected look-alike: {a['name']} ({a['account_id']}) - {why}" for a, why in near]
            fields = new_account_fields(loc, BH, "Created from Bellhaven website listing.")
            proposals.append(proposal(
                "CREATE", f"Create account: {loc['name']}", loc["slug"],
                [{"op": "create", "fields": fields}], ev,
                [{"field": k, "before": "", "after": v} for k, v in fields.items() if k != "note"],
                location=loc, confidence="high" if not near else "medium",
                fingerprint={"slug": loc["slug"], "street": loc["street"], "zip": loc["zip"]}))
            continue

        # ---------------- pick survivor, mark duplicates ----------------
        def rank(m):
            a, _, admin_hit = m
            return (a["parent_id"] == BH, admin_hit, len(contacts_by_acct[a["account_id"]]),
                    a["lifetime_revenue"] > 0, a["status"] == "Active",
                    a["billing_street"] == loc["street"], name_sim(a["name"], loc["name"]),
                    [-ord(ch) for ch in a["account_id"]])
        matches.sort(key=rank, reverse=True)
        survivor, surv_reasons, _ = matches[0]
        matched_ids.update(a["account_id"] for a, _, _ in matches)

        for dup, dup_reasons, _ in matches[1:]:
            ev = evidence_base + [
                f"{len(matches)} CRM accounts describe this one facility: " +
                "; ".join(f"{a['name']} ({a['account_id']}, parent: {a['parent_name'] or 'none'})" for a, _, _ in matches),
                f"This account matched because: {', '.join(dup_reasons)}",
                f"Survivor {survivor['name']} ({survivor['account_id']}) chosen because it ranks higher on: "
                "Bellhaven parent > administrator contact > # contacts > revenue history > exact address.",
                f"Loser billing: lifetime_revenue={dup['lifetime_revenue']}, outstanding_ar={dup['outstanding_ar']}; "
                f"contacts: {', '.join(c['name'] for c in contacts_by_acct[dup['account_id']]) or 'none'}",
            ]
            fields = {"duplicate_of_account": survivor["account_id"], "status": "Inactive"}
            proposals.append(proposal(
                "DUPLICATE", f"Mark duplicate: {dup['name']} -> {survivor['name']}", dup["account_id"],
                [{"op": "patch", "account_id": dup["account_id"], "fields": fields,
                  "expect": {"duplicate_of_account": "", "status": dup["status"]},
                  "note": audit_note(f"Duplicate of {survivor['account_id']} ({survivor['name']}); same facility at {loc['street']}, {loc['city']}.")}],
                ev, diff_rows(dup, fields), location=loc, account=dup))

        # ---------------- compare survivor to website ----------------
        a = survivor
        ev = evidence_base + [f"Matched {a['name']} ({a['account_id']}) because: {', '.join(surv_reasons)}"]
        found_issue = False

        # 1. parent / SOP
        if a["parent_id"] != BH:
            found_issue = True
            billing = f"lifetime_revenue={a['lifetime_revenue']}, outstanding_ar={a['outstanding_ar']}"
            if a["lifetime_revenue"] > 0 and a["outstanding_ar"] > 0:
                # SOP: keep old account untouched, create new one, link via chow_current_account
                fields = new_account_fields(loc, BH, f"Change of ownership: replaces {a['account_id']} ({a['name']}, previously under {a['parent_name'] or 'no parent'}).")
                proposals.append(proposal(
                    "CHOW", f"Change of ownership (SOP): {a['name']} -> new account under Bellhaven", a["account_id"],
                    [{"op": "create", "fields": fields, "ref": "new"},
                     {"op": "patch", "account_id": a["account_id"], "fields": {"chow_current_account": "$new"},
                      "expect": {"chow_current_account": "", "parent_id": a["parent_id"]}}],
                    ev + [f"Current parent: {a['parent_name'] or 'none'}; website lists it as a Bellhaven community.",
                          f"SOP check: {billing} -> revenue history AND AR > 0, so the old account is left "
                          "exactly as is; a new account is created under Bellhaven and the old one points to it via chow_current_account."],
                    [{"field": "NEW ACCOUNT", "before": "", "after": f"{fields['name']} under Bellhaven"},
                     {"field": f"{a['account_id']}.chow_current_account", "before": "", "after": "<new account id>"}],
                    location=loc, account=a, fingerprint={"parent": a["parent_id"], "to": BH}))
                continue  # old account stays exactly as it is - no rename/address edits
            fields = {"parent_id": BH}
            proposals.append(proposal(
                "REPARENT", f"Re-parent to Bellhaven: {a['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": fields,
                  "expect": {"parent_id": a["parent_id"]},
                  "note": audit_note(f"Re-parented from {a['parent_name'] or 'no parent'} to Bellhaven per website.")}],
                ev + [f"Current parent: {a['parent_name'] or 'none'}; website lists it as a Bellhaven community.",
                      f"SOP check: {billing} -> not (revenue AND AR > 0), so re-parent the existing account directly."],
                [{"field": "parent", "before": a["parent_name"] or "(none)", "after": config.BELLHAVEN_PARENT_NAME}],
                location=loc, account=a))

        # 2. name
        if norm_name(a["name"]) != norm_name(loc["name"]):
            found_issue = True
            fields = {"name": loc["name"]}
            proposals.append(proposal(
                "RENAME", f"Rename: {a['name']} -> {loc['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": fields, "expect": {"name": a["name"]},
                  "note": audit_note(f"Renamed from '{a['name']}' to match website.")}],
                ev + [f"Name similarity after normalizing: {name_sim(a['name'], loc['name']):.0%} - "
                      "a real name change, not just formatting (formatting-only differences are ignored)."],
                diff_rows(a, fields), location=loc, account=a))

        # 3. address
        addr = {}
        if norm_street(a["billing_street"]) != loc_street:
            addr["billing_street"] = loc["street"]
        if a["billing_city"].lower() != loc["city"].lower():
            addr["billing_city"] = loc["city"]
        if a["billing_zip"] != loc["zip"]:
            addr["billing_zip"] = loc["zip"]
        if addr:
            found_issue = True
            proposals.append(proposal(
                "ADDRESS", f"Fix address: {a['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": addr,
                  "expect": {k: a[k] for k in addr},
                  "note": audit_note("Address corrected to match website.")}],
                ev + ["Street comparison ignores abbreviations (Road/Rd, West/W) - only real differences are proposed."],
                diff_rows(a, addr), location=loc, account=a))

        # 4. care type
        allowed = [config.CARE_MAP.get(o, o) for o in loc["care_offerings"]]
        if allowed and a["care_type"] not in allowed:
            found_issue = True
            fields = {"care_type": allowed[0]}
            proposals.append(proposal(
                "CARE_TYPE", f"Fix care type: {a['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": fields, "expect": {"care_type": a["care_type"]}}],
                ev + [f"Website offerings map to {allowed}; CRM has '{a['care_type'] or '(blank)'}'."],
                diff_rows(a, fields), location=loc, account=a, confidence="medium"))

        # 5. status
        if a["status"] == "Inactive":
            found_issue = True
            fields = {"status": "Active"}
            proposals.append(proposal(
                "REACTIVATE", f"Reactivate: {a['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": fields, "expect": {"status": "Inactive"}}],
                ev + ["Website currently lists this community, but the CRM account is Inactive."],
                diff_rows(a, fields), location=loc, account=a, confidence="medium"))

        if not found_issue and len(matches) == 1:
            confident.append({"location": loc, "account_id": a["account_id"], "account_name": a["name"],
                              "reasons": surv_reasons})

    # ---------------- Bellhaven accounts no longer on the website ----------------
    for a in facilities:
        if a["parent_id"] == BH and a["account_id"] not in matched_ids and a["status"] != "Needs Review":
            fields = {"status": "Needs Review"}
            proposals.append(proposal(
                "FLAG_UNLISTED", f"No longer on website: {a['name']}", a["account_id"],
                [{"op": "patch", "account_id": a["account_id"], "fields": fields, "expect": {"status": a["status"]},
                  "note": audit_note("Not listed on the Bellhaven website (directory or homepage). Possibly sold or closed - "
                                     "parent left unchanged until the new owner is confirmed.")}],
                [f"CRM account {a['name']} ({a['account_id']}), {a['billing_street']}, {a['billing_city']} {a['billing_state']}, is under Bellhaven.",
                 f"Not found among the {len(locations)} communities on the website by address, name, or administrator.",
                 f"Billing: lifetime_revenue={a['lifetime_revenue']}, outstanding_ar={a['outstanding_ar']}.",
                 "We don't know the new owner, so we flag for a human instead of guessing a new parent."],
                diff_rows(a, fields), account=a, confidence="medium"))

    return proposals, confident


def new_account_fields(loc, parent_id, note):
    return {
        "name": loc["name"],
        "parent_id": parent_id,
        "billing_street": loc["street"],
        "billing_city": loc["city"],
        "billing_state": loc["state"],
        "billing_zip": loc["zip"],
        "care_type": config.CARE_MAP.get(loc["care_offerings"][0], loc["care_offerings"][0]) if loc["care_offerings"] else "",
        "phone": loc["phone"],
        "status": "Active",
        "note": audit_note(note),
    }


def diff_rows(account, fields):
    return [{"field": k, "before": account.get(k, ""), "after": v} for k, v in fields.items()]
