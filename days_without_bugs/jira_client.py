"""Jira support for the Days Without Bugs plugin.

Sub-bugs are the sub-tasks of the developer's issues whose issue type is one
of the bug types and whose status is one of the fixed statuses.

Works with Jira Cloud (email + API token, /rest/api/3/search/jql) and
Jira Server / Data Center (personal access token, /rest/api/2/search).
"""

from utils.http_client import get_http_session
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

JIRA_TOKEN_ENV_KEY = "JIRA_TOKEN"
JIRA_EMAIL_ENV_KEY = "JIRA_EMAIL"
PAGE_SIZE = 100
MAX_ISSUES = 2000
PARENT_CHUNK = 50
TIMEOUT = 20


def _split(value, default=""):
    raw = value if value not in (None, "") else default
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _jql_quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _to_ms(value):
    """Jira timestamps look like 2026-12-07T14:03:11.000+0300."""
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return int(datetime.strptime(value, fmt).timestamp() * 1000)
        except ValueError:
            continue
    return None


class JiraClient:
    def __init__(self, base_url, token, email=None, cloud=True):
        self.base_url = base_url.rstrip("/")
        self.cloud = cloud
        self.session = get_http_session()
        self.headers = {"Accept": "application/json"}
        self.auth = None
        if cloud:
            self.auth = (email, token)
        else:
            self.headers["Authorization"] = f"Bearer {token}"

    def _get(self, path, params):
        response = self.session.get(f"{self.base_url}{path}", headers=self.headers, auth=self.auth,
                                    params=params, timeout=TIMEOUT)
        if response.status_code in (401, 403):
            raise RuntimeError("Jira rejected the credentials (check JIRA_TOKEN / JIRA_EMAIL in .env).")
        if response.status_code == 400:
            raise RuntimeError(f"Jira rejected the query: {response.text[:200]}")
        response.raise_for_status()
        return response.json()

    def search(self, jql, fields):
        issues = []
        if self.cloud:
            token = None
            while len(issues) < MAX_ISSUES:
                params = {"jql": jql, "fields": fields, "maxResults": PAGE_SIZE}
                if token:
                    params["nextPageToken"] = token
                page = self._get("/rest/api/3/search/jql", params)
                issues.extend(page.get("issues") or [])
                token = page.get("nextPageToken")
                if page.get("isLast", True) or not token:
                    break
        else:
            start = 0
            while start < MAX_ISSUES:
                page = self._get("/rest/api/2/search", {
                    "jql": jql, "fields": fields, "maxResults": PAGE_SIZE, "startAt": start})
                batch = page.get("issues") or []
                issues.extend(batch)
                start += len(batch)
                if not batch or start >= page.get("total", 0):
                    break
        return issues

    # Tracker interface used by the plugin

    def fixed_states(self, settings):
        return _split(settings.get("fixedStates"), "Fixed")

    def find_fixed_subbugs(self, settings, developer):
        developer_field = (settings.get("developerField") or "Developer").strip()
        extra_jql = (settings.get("extraQuery") or "").strip()
        bug_types = _split(settings.get("bugTypes"), "Bug")
        fixed = self.fixed_states(settings)

        jql = f"{_jql_quote(developer_field)} = {_jql_quote(developer)}"
        if extra_jql:
            jql = f"({jql}) AND ({extra_jql})"
        parents = self.search(jql, "subtasks")
        logger.info(f"Jira: {len(parents)} issues match '{jql}'")

        bug_lower = {t.lower() for t in bug_types}
        fixed_lower = {s.lower() for s in fixed}
        keys = []
        for parent in parents:
            for sub in (parent.get("fields") or {}).get("subtasks") or []:
                f = sub.get("fields") or {}
                kind = ((f.get("issuetype") or {}).get("name") or "").lower()
                status = ((f.get("status") or {}).get("name") or "").lower()
                if (not bug_lower or kind in bug_lower) and status in fixed_lower:
                    keys.append(sub["key"])

        candidates = []
        for i in range(0, len(keys), PARENT_CHUNK):
            chunk = keys[i:i + PARENT_CHUNK]
            for issue in self.search(f"key in ({', '.join(chunk)})", "summary,updated,resolutiondate"):
                f = issue.get("fields") or {}
                candidates.append({
                    "id": issue["key"],
                    "summary": f.get("summary") or "",
                    "updated": _to_ms(f.get("updated")) or 0,
                    "resolved": _to_ms(f.get("resolutiondate")),
                })
        return candidates

    def fixed_time(self, issue_key, settings):
        """Latest time (ms) the status changed to a fixed status, or None."""
        wanted = {s.lower() for s in self.fixed_states(settings)}
        issue = self._get(f"/rest/api/2/issue/{issue_key}", {"expand": "changelog", "fields": "status"})
        latest = None
        for history in (issue.get("changelog") or {}).get("histories") or []:
            for item in history.get("items") or []:
                if (item.get("field") or "").lower() == "status" and (item.get("toString") or "").lower() in wanted:
                    ts = _to_ms(history.get("created"))
                    if ts and (latest is None or ts > latest):
                        latest = ts
        return latest
