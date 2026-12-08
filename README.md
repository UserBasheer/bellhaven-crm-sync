# Bellhaven → CRM parent-link sync

Keeps CRM parent-company links accurate for **Bellhaven Senior Living**. It scrapes the public website,
matches each community to the CRM, and puts every proposed fix in a review queue. **A change reaches
the CRM only when a human approves it.**

```
 website ──► scraper.py ──► matcher.py ──► state.db (review queue) ──► app.py ──► executor.py ──► CRM API
 (35 sites)                (rules + SOP)    (decisions remembered)      (human)    (approve only)
            CRM API (read) ─┘
```

| File | What it does |
|---|---|
| `scraper.py` | Crawls the paginated directory **and** the home page. The directory lists 34 communities, but the homepage links a 35th new acquisition. Parses name, address, care offerings, administrator, phone. |
| `crm_client.py` | Small REST client: pages through `/accounts` and `/contacts`, and does PATCH/POST. |
| `matcher.py` | Matching rules, classification and the CHOW SOP. Returns proposals with evidence and the exact API operations. **Never writes.** |
| `state.py` | SQLite queue. Stable proposal keys make re-runs safe: decided items are never re-proposed. |
| `pipeline.py` | The daily job: scrape → read CRM → match → save proposals. |
| `app.py` + `templates/` | Local Flask review app: diff, evidence, Approve / Reject (with reason) / Reopen, links to the CRM browser and the website. |
| `executor.py` | Applies one approved proposal. It runs a staleness check first, appends notes, and handles CHOW's create-then-link. |
| `.github/workflows/daily-sync.yml`, `cron.txt` | Daily schedule (either one). |
| `tests/` | 13 unit tests on synthetic data with a fake CRM (no network). |

## Run it: one command

```bash
git clone https://github.com/UserBasheer/bellhaven-crm-sync.git && cd bellhaven-crm-sync
./run.sh          # Mac/Linux      (Windows: run.bat)
```
On the first run it creates a virtual environment, installs dependencies and asks once for your CRM token
(saved to a git-ignored `.env`). Then it refreshes the review queue and opens the app at http://127.0.0.1:5000.
After that, `./run.sh` starts everything, and `./run.sh --no-sync` skips the pipeline and just opens the app.

### Manual steps (same thing, one at a time)

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export CRM_TOKEN=<your token>                            # Windows PowerShell: $env:CRM_TOKEN="<token>"
python -m pytest -q                                      # 13 passed
python pipeline.py --dry-run                             # preview, writes nothing anywhere
python pipeline.py                                       # fill the review queue (state.db)
python app.py                                            # open http://127.0.0.1:5000
```

## Matching rules (matcher.py)

A CRM account **matches** a website location if **any** of these is true:
1. same normalized street + same city (`199 Barks Road West` = `199 Barks Rd W`)
2. same city + same zip + near-identical normalized name (catches a PO Box in the street field)
3. same city + the website's **administrator** is a contact on the account

Name similarity alone **never** creates a match. That blocks false positives like *Amberly Manor* in
Colorado Springs and *Union Square Senior Living* at a different street with a different administrator.
These show up as "rejected look-alikes" in the evidence.

| Outcome | When | API effect on approval |
|---|---|---|
| Confident match | 1 account, nothing differs | none |
| `REPARENT` | wrong/missing parent, SOP allows | `parent_id` → Bellhaven |
| `CHOW` | wrong parent **and** `lifetime_revenue > 0` **and** `outstanding_ar > 0` | create a new account under Bellhaven; old account gets **only** `chow_current_account` |
| `RENAME` | name differs beyond formatting (`&`/and, Rehab/Rehabilitation, Centre/Center, of/at/the are ignored) | `name` |
| `ADDRESS` | street/city/zip differ after normalization | address fields |
| `DUPLICATE` | 2+ accounts match one location | loser: `duplicate_of_account` = survivor, `status` = Inactive |
| `CREATE` | no account matches | new account under Bellhaven |
| `FLAG_UNLISTED` | under Bellhaven in CRM, not on website | `status` = Needs Review + note; parent left alone because the new owner is unknown |
| `CARE_TYPE`, `REACTIVATE` | care type not among website offerings / account Inactive | field update |

**Survivor ranking for duplicates:** already under Bellhaven › administrator is a contact › more contacts ›
revenue history › Active › exact street string › name similarity › lowest id.

## Safety
* The pipeline is read-only. Only the Approve button writes.
* **Staleness check:** before writing, the executor re-reads the account. If a field no longer holds the
  value the proposal was built from, it refuses and marks the proposal obsolete.
* Notes are **appended**, with a dated `[Bellhaven sync]` audit line, never overwritten.
* **Idempotent:** proposal key = hash(type, subject, proposed change). Approved/rejected keys are skipped
  on later runs. Accounts already resolved (`duplicate_of_account` or `chow_current_account` set) are excluded from matching.
