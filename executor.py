"""Apply ONE approved proposal to the CRM. Called only from the review app's Approve button.

Safety checks before writing:
  * Staleness: re-read the account and confirm the fields still hold the values the proposal
    was built from ("expect"). If someone changed the CRM since the run, we refuse.
  * Notes are appended to the existing note, never overwrite it.
  * "$new" placeholders are replaced with the id of an account created earlier in the same proposal
    (used by the CHOW flow: create new account -> point old account's chow_current_account at it).
"""


class StaleProposal(Exception):
    pass


def _new_id(created):
    return created.get("account_id") or created.get("data", {}).get("account_id")


def apply(client, proposal):
    log, refs = [], {}
    # 1. verify nothing changed underneath us (all checks before any write)
    for op in proposal["ops"]:
        if op["op"] == "patch" and op.get("expect"):
            current = client.get_account(op["account_id"])
            current = current.get("data", current)
            for field, expected in op["expect"].items():
                if (current.get(field) or "") != (expected or ""):
                    raise StaleProposal(
                        f"{op['account_id']}.{field} is now '{current.get(field)}', proposal expected "
                        f"'{expected}'. Re-run the pipeline to refresh.")

    # 2. execute in order
    for op in proposal["ops"]:
        if op["op"] == "create":
            created = client.create_account(op["fields"])
            refs[op.get("ref", "new")] = _new_id(created)
            log.append(f"created {refs[op.get('ref', 'new')]} ({op['fields']['name']})")
        elif op["op"] == "patch":
            fields = {k: (refs[v[1:]] if isinstance(v, str) and v.startswith("$") else v)
                      for k, v in op["fields"].items()}
            if op.get("note"):
                current = client.get_account(op["account_id"])
                old_note = current.get("data", current).get("note") or ""
                fields["note"] = (old_note + "\n" + op["note"]).strip()
            client.update_account(op["account_id"], fields)
            log.append(f"patched {op['account_id']}: {', '.join(f'{k}={v}' for k, v in fields.items() if k != 'note')}")
    return "; ".join(log)
