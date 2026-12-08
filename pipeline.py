"""Daily job: scrape -> read CRM -> match -> store proposals for review.

This NEVER writes to the CRM. Writes only happen when a reviewer clicks Approve in app.py.

Usage:
    python pipeline.py              # run and save proposals to state.db
    python pipeline.py --dry-run    # print proposals, don't touch state.db
"""
import argparse
from collections import Counter

import matcher
import scraper
import state
from crm_client import CRMClient


def run(dry_run=False):
    print("1/4 Scraping website ...")
    locations = scraper.scrape()
    print(f"    {len(locations)} locations "
          f"({Counter(l['found_via'] for l in locations)})")

    print("2/4 Reading CRM ...")
    client = CRMClient()
    accounts, contacts = client.all_accounts(), client.all_contacts()
    print(f"    {len(accounts)} accounts, {len(contacts)} contacts")

    print("3/4 Matching ...")
    proposals, confident = matcher.match(locations, accounts, contacts)
    print(f"    {len(confident)} confident matches, {len(proposals)} proposals: "
          f"{dict(Counter(p['type'] for p in proposals))}")

    if dry_run:
        for p in proposals:
            print(f"  [{p['type']:13}] {p['title']}")
        return

    print("4/4 Saving to review queue ...")
    db = state.connect()
    new, skipped = state.save_run(db, proposals, confident, len(locations), len(accounts))
    pending = len(state.list_proposals(db, "pending"))
    print(f"    {new} new, {skipped} already decided (skipped), {pending} pending review")
    print("Done. Start the review app with:  python app.py")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    run(**vars(ap.parse_args()))
