# Writeup (draft: edit into your own words before pasting into the form)

## Matching approach
I treated the **address as the primary key**, not the name, because names are what change in an
acquisition. Before writing any matching code I explored the raw data and built a hand-checked answer key
from it. Then I wrote rules that reproduce that key on their own:

- **Normalize first.** Street suffixes and directions (Road→rd, West→w, Northwest→nw, Pk→pike), plus
  formatting-only name differences (& vs and, Rehab vs Rehabilitation, Centre vs Center, of/at/the).
  That way "Bellhaven Rehab and Nursing of Grove City" counts as a confident match rather than a rename.
- **Three ways to match:** same street + city; same city + zip + near-identical name (handles the
  Ashtabula PO Box); or the website's Administrator is a CRM contact on the account. The administrator was
  the most useful hidden signal. Name alone never matches, which correctly rejected *Amberly Manor
  (Colorado Springs)* and *Union Square Senior Living* (different street and administrator).
- **Scraping:** the directory lists 34 communities but the homepage says 35. The newly acquired *Bellhaven
  Meadows of Findlay* is only linked from a homepage banner, so the scraper crawls both.

**Result on my CRM copy:** 35 locations. 16 confident matches. 27 proposals: 4 re-parents (Lima,
Zanesville, Kettering, Findlay), 2 CHOW (Marietta, Tiffin), 5 renames, 2 address fixes (Ashtabula PO Box,
Portsmouth transposed zip), 7 duplicates across 5 facilities (Owosso, Monroe, Kettering, Port Clinton,
Erie), 4 new accounts (Batavia, Carlisle, Union Square, Amberly Manor), and 3 accounts flagged as no
longer on the website (Alliance, Coldwater, Sandusky).

**Choices I made:**
- **SOP:** CHOW only when revenue > 0 **and** AR > 0. Lima ($47k revenue, $0 AR) and Findlay are
  re-parented directly. For CHOW, the old account is left exactly as it was except for `chow_current_account`.
- **Duplicates:** a survivor is chosen by a fixed ranking (already under Bellhaven › website administrator is
  a contact › more contacts › revenue history › …). Losers get `duplicate_of_account` + Inactive and an audit note.
- **Accounts gone from the website:** set to `Needs Review` with a note, and the parent is left unchanged.
  The website tells us Bellhaven no longer lists them, but not who owns them now, so a human should
  decide. Sandusky also has open AR, which would trigger the SOP on any move.
- **Audit trail:** every write appends a dated note to the account. Every decision (who, when, reason,
  API result) is kept in SQLite.

## How I used AI tools
I used Claude as a pair programmer. It explored the site and API with me, proposed the architecture, and
wrote the first draft of the code. I directed it and checked its work:
- We built the answer key from the raw data **before** any matching code, then ran the matcher read-only
  and confirmed its 27 proposals matched the key one for one.
- 13 unit tests with a fake CRM cover the SOP branches, duplicate survivor choice, look-alike rejection,
  re-run idempotency, the staleness check and note appending.
- Checking the UI with screenshots caught a real bug (a template variable collision), which was fixed.
- I reviewed every proposal myself in the app before approving. *(Add anything you changed or overrode.)*

## What I'd build next
- Move contacts from duplicate losers to the survivor (the contacts API supports it). Today they stay on the inactive account.
- Phone and administrator sync as low-priority proposals, and the multi-offering care types the CRM's single field can't hold.
- Daily scheduling across *all* parent companies: a scraper adapter per operator plus a shared matcher.
- Shared Postgres instead of SQLite, sign-in for reviewers, bulk-approve for high-confidence items, and alerts when the website changes.
- A "website changed" diff: when a location disappears, check the acquirer's site to propose the new parent instead of only flagging.

## Time spent
*(fill in honestly)*
