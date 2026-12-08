"""Local review app. Run:  python app.py   then open http://127.0.0.1:5000

The ONLY place that writes to the CRM: the Approve button calls executor.apply().
"""
import os

from flask import Flask, flash, redirect, render_template, request, url_for

import config
import executor
import pipeline
import state
from crm_client import CRMClient

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "local-review-app")

TABS = ["pending", "applied", "rejected", "failed", "obsolete"]
REVIEWER = os.environ.get("REVIEWER", "reviewer")


def crm_link(account_id):
    return f"{config.BASE_URL}/crm/{config.CRM_TOKEN}/accounts/{account_id}" if account_id else None


@app.context_processor
def helpers():
    return {"crm_link": crm_link}


@app.route("/")
def index():
    tab = request.args.get("tab", "pending")
    db = state.connect()
    counts = {t: len(state.list_proposals(db, t)) for t in TABS}
    run = state.last_run(db)
    items = state.list_proposals(db, tab) if tab in TABS else []
    return render_template("index.html", tab=tab, tabs=TABS, counts=counts, items=items, run=run)


@app.post("/proposal/<path:key>/approve")
def approve(key):
    db = state.connect()
    p = state.get_proposal(db, key)
    if not p or p["status"] != "pending":
        flash("That proposal is no longer pending.", "warn")
        return redirect(url_for("index"))
    try:
        result = executor.apply(CRMClient(), p["payload"])
        state.decide(db, key, "applied", REVIEWER, result)
        flash(f"Approved and written to CRM: {p['title']}  ({result})", "ok")
    except executor.StaleProposal as e:
        state.decide(db, key, "obsolete", REVIEWER, str(e))
        flash(f"Not applied - CRM changed since this was proposed. {e}", "warn")
    except Exception as e:  # API error: keep a record, the next run re-queues it
        state.decide(db, key, "failed", REVIEWER, str(e))
        flash(f"CRM write failed: {e}", "err")
    return redirect(url_for("index"))


@app.post("/proposal/<path:key>/reject")
def reject(key):
    db = state.connect()
    reason = request.form.get("reason", "").strip() or "rejected by reviewer"
    state.decide(db, key, "rejected", REVIEWER, reason)
    flash(f"Rejected (won't be proposed again): {state.get_proposal(db, key)['title']}", "ok")
    return redirect(url_for("index"))


@app.post("/proposal/<path:key>/reopen")
def reopen(key):
    """Undo a rejection (reviewer changed their mind). Applied items can't be reopened."""
    db = state.connect()
    p = state.get_proposal(db, key)
    if p and p["status"] in ("rejected", "failed", "obsolete"):
        state.decide(db, key, "pending", REVIEWER, f"reopened (was {p['status']}: {p['result']})")
        flash(f"Reopened: {p['title']}", "ok")
    return redirect(url_for("index", tab=p["status"] if p else "pending"))


@app.post("/run")
def run_now():
    pipeline.run()
    flash("Pipeline re-run complete. Already-decided items were skipped.", "ok")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
