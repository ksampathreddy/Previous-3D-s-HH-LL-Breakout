"""
Central QuestDB connection config — resolved from environment variables so the
same code runs locally and on a PaaS host pointing at hosted QuestDB.

Env vars:
  QUESTDB_URL       Base REST URL (default http://localhost:9000)
  QUESTDB_USER      Basic-auth username (set for QuestDB Cloud / secured nodes)
  QUESTDB_PASSWORD  Basic-auth password
  QUESTDB_TIMEOUT   Per-request timeout seconds (default 60)
"""
import io
import os
import urllib.parse

import requests
import pandas as pd

QUESTDB_URL = os.environ.get("QUESTDB_URL", "http://localhost:9000").rstrip("/")
QUESTDB_USER = os.environ.get("QUESTDB_USER") or None
QUESTDB_PASSWORD = os.environ.get("QUESTDB_PASSWORD") or ""
QUESTDB_TIMEOUT = float(os.environ.get("QUESTDB_TIMEOUT", "60"))


def auth():
    """HTTP basic-auth tuple for requests, or None when no user is configured."""
    return (QUESTDB_USER, QUESTDB_PASSWORD) if QUESTDB_USER else None


def exp_csv(query):
    """Run a query against the /exp (CSV export) endpoint and return a DataFrame.

    Auth-aware replacement for `pd.read_csv(url)` so it works against secured /
    QuestDB Cloud instances, not just an open localhost node.
    """
    url = f"{QUESTDB_URL}/exp?query={urllib.parse.quote(query)}"
    r = requests.get(url, auth=auth(), timeout=QUESTDB_TIMEOUT)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text))
