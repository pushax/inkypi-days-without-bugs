"""Days Without Bugs: an InkyPi plugin backed by YouTrack or Jira.

Finds the issues of one developer in YouTrack, looks at their sub-bugs
(issues linked as subtasks, by default), and shows how many days have passed
since the latest of those sub-bugs reached the "Fixed" state.

Tokens are read from the InkyPi .env file:
    YOUTRACK_TOKEN=perm:...
    JIRA_TOKEN=...            (Jira Cloud API token or Server/Data Center PAT)
    JIRA_EMAIL=me@example.com (Jira Cloud only)
"""

from plugins.base_plugin.base_plugin import BasePlugin
from utils.http_client import get_http_session
from .jira_client import JiraClient, JIRA_TOKEN_ENV_KEY, JIRA_EMAIL_ENV_KEY
from datetime import datetime, timezone
import logging
import pytz

logger = logging.getLogger(__name__)

TOKEN_ENV_KEY = "YOUTRACK_TOKEN"
PAGE_SIZE = 200
MAX_ISSUES = 2000
TIMEOUT = 20

LINKED_ISSUE_FIELDS = (
    "idReadable,summary,resolved,updated,"
    "customFields(name,value(name,login))"
)
ISSUE_FIELDS = (
    "idReadable,summary,"
    f"links(direction,linkType(name),issues({LINKED_ISSUE_FIELDS}))"
)

TEXTS = {
    "ru": {
        "no_bugs": "Исправленных багов ещё не было",
        "last_bug": "Последний: {id} · {date}",
        "record": "Рекорд: {days}",
        "months": ["янв", "фев", "мар", "апр", "мая", "июн",
                   "июл", "авг", "сен", "окт", "ноя", "дек"],
    },
    "el": {
        "no_bugs": "Δεν υπάρχουν ακόμα διορθωμένα σφάλματα",
        "last_bug": "Τελευταίο: {id} · {date}",
        "record": "Ρεκόρ: {days}",
        "months": ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μαΐ", "Ιουν",
                   "Ιουλ", "Αυγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"],
    },
    "en": {
        "no_bugs": "No fixed bugs yet",
        "last_bug": "Last: {id} · {date}",
        "record": "Record: {days}",
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    },
}


def _split(value, default=""):
    raw = value if value not in (None, "") else default
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _days_label(n, lang):
    if lang == "en":
        return "day without bugs" if n == 1 else "days without bugs"
    if lang == "el":
        return "ημέρα χωρίς σφάλματα" if n == 1 else "ημέρες χωρίς σφάλματα"
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        word = "день"
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = "дня"
    else:
        word = "дней"
    return f"{word} без багов"


def _plural(n, forms):
    """Picks one of 1, 2 or 3 '|'-separated forms (Russian rules for 3)."""
    parts = [p.strip() for p in forms.split("|")]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0] if abs(n) == 1 else parts[1]
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return parts[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return parts[1]
    return parts[2]


def _fmt(template, **values):
    """str.format that leaves unknown {placeholders} as they are."""
    class Safe(dict):
        def __missing__(self, key):
            return "{" + key + "}"
    try:
        return template.format_map(Safe(values))
    except (ValueError, IndexError):
        return template


def _days_word(n, lang):
    if lang == "en":
        return f"{n} day" if n == 1 else f"{n} days"
    if lang == "el":
        return f"{n} ημέρα" if n == 1 else f"{n} ημέρες"
    return f"{n} " + _days_label(n, "ru").split(" ")[0]


def _query_term(field, value):
    """Builds a YouTrack search term such as `{Developer}: john.doe`."""
    if " " in value or "," in value:
        value = "{" + value + "}"
    return "{" + field + "}: " + value


def _field_value_names(issue, field_name):
    """Returns the value names of a custom field (enum, state, user...)."""
    wanted = field_name.lower()
    for field in issue.get("customFields") or []:
        if (field.get("name") or "").lower() != wanted:
            continue
        value = field.get("value")
        values = value if isinstance(value, list) else [value]
        names = []
        for v in values:
            if isinstance(v, dict):
                names.extend(x for x in (v.get("name"), v.get("login")) if x)
        return names
    return []


class YouTrackClient:
    def __init__(self, base_url, token):
        self.base_url = base_url.rstrip("/")
        if not self.base_url.endswith("/api"):
            self.base_url += "/api"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        self.session = get_http_session()

    def _get(self, path, params):
        url = f"{self.base_url}{path}"
        response = self.session.get(url, headers=self.headers, params=params, timeout=TIMEOUT)
        if response.status_code in (401, 403):
            raise RuntimeError("YouTrack rejected the token (check YOUTRACK_TOKEN in .env).")
        if response.status_code == 400:
            raise RuntimeError(f"YouTrack rejected the query: {response.text[:200]}")
        response.raise_for_status()
        return response.json()

    def search_issues(self, query, fields):
        issues, skip = [], 0
        while skip < MAX_ISSUES:
            page = self._get("/issues", {
                "query": query,
                "fields": fields,
                "$top": PAGE_SIZE,
                "$skip": skip,
            })
            issues.extend(page)
            if len(page) < PAGE_SIZE:
                break
            skip += PAGE_SIZE
        return issues

    def state_set_time(self, issue_id, state_field, states):
        """Latest time (ms) the state field was set to one of `states`, or None."""
        activities = self._get(f"/issues/{issue_id}/activities", {
            "categories": "CustomFieldCategory",
            "fields": "timestamp,field(name),added(name)",
            "$top": 1000,
        })
        wanted_field = state_field.lower()
        wanted_states = {s.lower() for s in states}
        latest = None
        for activity in activities:
            field = (activity.get("field") or {}).get("name") or ""
            if field.lower() != wanted_field:
                continue
            added = activity.get("added")
            added = added if isinstance(added, list) else [added]
            if any(isinstance(a, dict) and (a.get("name") or "").lower() in wanted_states for a in added):
                ts = activity.get("timestamp")
                if ts and (latest is None or ts > latest):
                    latest = ts
        return latest

    def find_fixed_subbugs(self, settings, developer):
        """Fixed sub-bugs of the developer's issues, as tracker-neutral dicts."""
        developer_field = (settings.get("developerField") or "Developer").strip()
        extra_query = (settings.get("extraQuery") or "").strip()
        link_types = {t.lower() for t in _split(settings.get("linkTypes"), "Subtask")}
        type_field = (settings.get("typeField") or "Type").strip()
        bug_types = {t.lower() for t in _split(settings.get("bugTypes"), "Bug")}
        state_field = (settings.get("stateField") or "State").strip()
        fixed_states = _split(settings.get("fixedStates"), "Fixed")
        fixed_lower = {s.lower() for s in fixed_states}

        query = _query_term(developer_field, developer)
        if extra_query:
            query = f"{query} {extra_query}"

        parents = self.search_issues(query, ISSUE_FIELDS)
        logger.info(f"YouTrack: {len(parents)} issues match '{query}'")

        candidates = {}
        for parent in parents:
            for link in parent.get("links") or []:
                link_name = ((link.get("linkType") or {}).get("name") or "").lower()
                if link_name not in link_types:
                    continue
                # For subtasks, only the "parent for" side lists the children.
                if link_name == "subtask" and link.get("direction") == "INWARD":
                    continue
                for child in link.get("issues") or []:
                    if bug_types and not bug_types.intersection(
                            n.lower() for n in _field_value_names(child, type_field)):
                        continue
                    if not fixed_lower.intersection(
                            n.lower() for n in _field_value_names(child, state_field)):
                        continue
                    candidates[child["idReadable"]] = {
                        "id": child["idReadable"],
                        "summary": child.get("summary") or "",
                        "updated": child.get("updated") or 0,
                        "resolved": child.get("resolved"),
                    }

        return list(candidates.values())

    def fixed_states(self, settings):
        return _split(settings.get("fixedStates"), "Fixed")

    def fixed_time(self, issue_id, settings):
        state_field = (settings.get("stateField") or "State").strip()
        return self.state_set_time(issue_id, state_field, self.fixed_states(settings))


class DaysWithoutBugs(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['api_key'] = {
            "required": True,
            "service": "YouTrack / Jira",
            "expected_key": f"{TOKEN_ENV_KEY} or {JIRA_TOKEN_ENV_KEY}",
        }
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        developer = (settings.get("developer") or "").strip()
        if not developer:
            raise RuntimeError("Developer login is required.")
        tracker = settings.get("tracker") or "youtrack"
        client = self.make_client(tracker, settings, device_config)
        tracker_name = "Jira" if tracker == "jira" else "YouTrack"

        lang = settings.get("language") or "en"
        texts = TEXTS.get(lang, TEXTS["en"])

        tz = pytz.timezone(device_config.get_config("timezone", default="America/New_York"))
        today = datetime.now(tz).date()

        try:
            last_fix = self.find_last_fix(client, settings, developer)
        except RuntimeError:
            raise
        except Exception as e:
            logger.error(f"{tracker_name} request failed: {e}")
            raise RuntimeError(f"{tracker_name} request failed: {e}")

        title = (settings.get("title") or "").strip()

        if last_fix:
            fixed_at = datetime.fromtimestamp(last_fix["timestamp"] / 1000, tz=timezone.utc).astimezone(tz)
            day_count = max((today - fixed_at.date()).days, 0)
            date_str = f"{fixed_at.day} {texts['months'][fixed_at.month - 1]} {fixed_at.year}"
            last_bug = _fmt(settings.get("lastBugText") or texts["last_bug"],
                            id=last_fix["id"], date=date_str, summary=last_fix.get("summary", ""))
        else:
            day_count = None
            last_bug = settings.get("noBugsText") or texts["no_bugs"]

        # First check with an empty start value: remember the date of the
        # latest fixed sub-bug as the start ("no bugs since"), so the form
        # shows it and it can be adjusted by hand later.
        if not settings.get("startDate") and last_fix:
            settings["startDate"] = fixed_at.date().isoformat()
            settings["startDateAuto"] = "true"
            logger.info(f"Start date auto-filled from {last_fix['id']}: {settings['startDate']}")

        # Starting point ("no bugs since"): counts from that date until the
        # tracker shows a newer fixed sub-bug.
        try:
            start_date = datetime.strptime(settings.get("startDate") or "", "%Y-%m-%d").date()
        except ValueError:
            start_date = None
        # A sub-bug fixed after the start date resets the counter: move the
        # start date to that fix, so the form shows the same number as the
        # screen (kept on scheduled refreshes).
        if start_date and last_fix and fixed_at.date() > start_date:
            start_date = fixed_at.date()
            settings["startDate"] = start_date.isoformat()
            settings["startDateAuto"] = "true"
            logger.info(f"Start date moved to {settings['startDate']} by {last_fix['id']}")
        if start_date and start_date <= today:
            start_days = (today - start_date).days
            if day_count is None or start_days < day_count:
                day_count = start_days

        record_text = None
        if settings.get("showRecord") == "true" and day_count is not None:
            try:
                record = max(int(settings.get("bestStreak") or 0), day_count)
            except ValueError:
                record = day_count
            settings["bestStreak"] = record  # kept across refreshes
            record_text = _fmt(settings.get("recordText") or texts["record"],
                               days=_days_word(record, lang), n=record)

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        minimal = settings.get("displayMode") == "minimal"
        template_params = {
            "minimal": minimal,
            "lang": lang,
            "zero_red": day_count == 0 and settings.get("zeroColor", "red") == "red",
            "title": title,
            "subtitle": settings.get("subtitle") or "",
            "day_count": day_count if day_count is not None else "—",
            "label": _plural(day_count or 0, settings["labelText"]) if settings.get("labelText")
                     else _days_label(day_count or 0, lang),
            "last_bug": last_bug if settings.get("showLastBug", "true") == "true" or day_count is None else "",
            "record": record_text,
            "plugin_settings": settings,
        }
        return self.render_image(dimensions, "days_without_bugs.html", "days_without_bugs.css", template_params)

    def make_client(self, tracker, settings, device_config):
        if tracker == "jira":
            base_url = (settings.get("jiraUrl") or "").strip()
            if not base_url:
                raise RuntimeError("Jira URL is required.")
            token = device_config.load_env_key(JIRA_TOKEN_ENV_KEY)
            if not token:
                raise RuntimeError(f"Jira token is missing: set {JIRA_TOKEN_ENV_KEY} in .env.")
            cloud = (settings.get("jiraDeployment") or "cloud") == "cloud"
            email = device_config.load_env_key(JIRA_EMAIL_ENV_KEY)
            if cloud and not email:
                raise RuntimeError(f"Jira Cloud needs {JIRA_EMAIL_ENV_KEY} in .env.")
            return JiraClient(base_url, token, email=email if cloud else None, cloud=cloud)

        base_url = (settings.get("youtrackUrl") or "").strip()
        if not base_url:
            raise RuntimeError("YouTrack URL is required.")
        token = device_config.load_env_key(TOKEN_ENV_KEY)
        if not token:
            raise RuntimeError(f"YouTrack token is missing: set {TOKEN_ENV_KEY} in .env.")
        return YouTrackClient(base_url, token)

    def find_last_fix(self, client, settings, developer):
        """Returns {"id", "timestamp", "summary"} of the most recently fixed sub-bug, or None."""
        candidates = client.find_fixed_subbugs(settings, developer)
        logger.info(f"{len(candidates)} fixed sub-bugs found")
        if not candidates:
            return None

        # The moment a bug became Fixed is never later than its last update,
        # so walk bugs by `updated` and stop once no later fix is possible.
        best = None
        ordered = sorted(candidates, key=lambda i: i.get("updated") or 0, reverse=True)
        for issue in ordered:
            updated = issue.get("updated") or 0
            if best and updated <= best["timestamp"]:
                break
            ts = None
            try:
                ts = client.fixed_time(issue["id"], settings)
            except Exception as e:
                logger.warning(f"Could not read history of {issue['id']}: {e}")
            ts = ts or issue.get("resolved") or updated
            if ts and (best is None or ts > best["timestamp"]):
                best = {"id": issue["id"], "timestamp": ts,
                        "summary": issue.get("summary") or ""}
        return best
