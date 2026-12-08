"""Thin wrapper around the CRM sandbox REST API."""
import requests

import config


class CRMClient:
    def __init__(self, token=None, api=None):
        self.api = api or config.CRM_API
        token = token or config.CRM_TOKEN
        if not token:
            raise SystemExit("CRM_TOKEN is not set. Run: export CRM_TOKEN=<your token>")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}"})

    def _get(self, path, **params):
        r = self.s.get(f"{self.api}{path}", params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    # ---- reads -------------------------------------------------------------
    def list_all(self, path):
        """Page through a list endpoint and return every row."""
        rows, page = [], 1
        while True:
            data = self._get(path, page=page, page_size=50)
            rows += data["data"]
            if len(rows) >= data["total"] or not data["data"]:
                return rows
            page += 1

    def all_accounts(self):
        return self.list_all("/accounts")

    def all_contacts(self):
        return self.list_all("/contacts")

    def get_account(self, account_id):
        return self._get(f"/accounts/{account_id}")

    # ---- writes (only ever called by executor.py after human approval) ------
    def update_account(self, account_id, fields):
        r = self.s.patch(f"{self.api}/accounts/{account_id}", json=fields, timeout=30)
        if not r.ok:
            raise RuntimeError(f"PATCH {account_id} failed {r.status_code}: {r.text}")
        return r.json()

    def create_account(self, fields):
        r = self.s.post(f"{self.api}/accounts", json=fields, timeout=30)
        if not r.ok:
            raise RuntimeError(f"POST account failed {r.status_code}: {r.text}")
        return r.json()
