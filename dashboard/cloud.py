"""Cloud mode: on Streamlit Community Cloud the dashboard reads the agent's state from the
`data` branch and sends Release / Reject to the review.yml workflow. Both go through the
GitHub API with fine-grained tokens from Streamlit secrets.

Cloud mode is on when GH_DATA_TOKEN is set. Locally it is off and the dashboard reads data/.
"""

import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import streamlit as st

REPO = "Rollins-College-DTAC/sardinia-fare-watch"
API = f"https://api.github.com/repos/{REPO}"
FILES = ["analytics.sqlite", "raw.json", "generator_log.csv"]


def secret(name: str) -> str | None:
    try:
        return st.secrets[name]
    except Exception:  # no secrets.toml, or the name isn't in it
        return os.environ.get(name)


def enabled() -> bool:
    return bool(secret("GH_DATA_TOKEN"))


def headers(token: str, accept: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}


@st.cache_data(ttl=30, show_spinner=False)
def _download(name: str) -> bytes:
    """One file from the data branch. The contents API is not cached like raw.githubusercontent.com."""
    req = urllib.request.Request(f"{API}/contents/{name}?ref=data",
                                 headers=headers(secret("GH_DATA_TOKEN"), "application/vnd.github.raw+json"))
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def data_dir() -> Path:
    """Download the state files (at most every 30 s) and return the folder they are in."""
    folder = Path(tempfile.gettempdir()) / "fare-watch-data"
    folder.mkdir(exist_ok=True)
    for name in FILES:
        try:
            content = _download(name)
        except (urllib.error.URLError, TimeoutError):
            continue  # keep the last good copy; the page says how old the data is
        path = folder / name
        if not path.exists() or path.read_bytes() != content:
            tmp = folder / f".{name}.tmp"
            tmp.write_bytes(content)
            os.replace(tmp, path)  # atomic: a reader never sees half a file
    return folder


def dispatch_review(file_name: str, decision: str, reviewer: str) -> tuple[bool, str]:
    """Start review.yml. Returns (ok, message). The workflow validates the inputs again."""
    token = secret("GH_REVIEW_TOKEN")
    if not token:
        return False, "GH_REVIEW_TOKEN is not set in Streamlit secrets, so decisions can't be sent."
    body = json.dumps({"ref": "main", "inputs": {"file_name": file_name, "decision": decision,
                                                 "reviewer": reviewer}}).encode()
    req = urllib.request.Request(f"{API}/actions/workflows/review.yml/dispatches", data=body, method="POST",
                                 headers={**headers(token, "application/vnd.github+json"),
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return True, ("Decision sent to GitHub Actions (review.yml). It shows here in about a minute, "
                          "once the workflow has applied it to the data branch.")
    except urllib.error.HTTPError as e:
        return False, f"GitHub refused the request (HTTP {e.code}). Check GH_REVIEW_TOKEN's Actions permission."
    except (urllib.error.URLError, TimeoutError):
        return False, "Could not reach GitHub. Try again in a moment."
