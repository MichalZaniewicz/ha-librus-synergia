"""Data update coordinator for the Librus Synergia (unofficial) integration.

Single coordinator, not split by cadence: unlike ha-suunto (live heart rate
vs. sleep/workouts genuinely differ in volatility), Librus data - grades,
attendance, timetable, announcements - all change at "a few times a day at
most" cadence, so one coordinator covers everything. The one exception (the
daily lucky number) is special-cased inline rather than given its own
coordinator, for the same reason ha-suunto special-cases its one-off VO2max
deep-scan inside its normal coordinator instead of adding new machinery for a
single edge case.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from librus_synergia import (
    LibrusApiClient,
    LibrusAuthError,
    LibrusError,
    LibrusMessageSendError,
    LibrusSessionData,
    LibrusSessionExpiredError,
)
from librus_synergia.const import EXTRA_ACTIVITY_ENDPOINTS, MESSAGE_RECIPIENT_GROUPS
from librus_synergia.parsers import mark_class_tutor, message_recipient_groups
from librus_synergia.changes import Changes, ChangeTracker, SeenIds
from librus_synergia.exceptions import LibrusUnexpectedResponseError
from librus_synergia.changes import absences as tracked_absences
from librus_synergia.changes import timetable_changes as tracked_timetable_changes
from librus_synergia.models import (
    AttendanceData,
    AttendanceTypeData,
    BehaviourGradeData,
    ClassData,
    ExtraActivityData,
    FreeDayData,
    GradeCategoryData,
    GradeData,
    GradingSystemData,
    LessonData,
    LibrusData,
    LuckyNumberData,
    MessageData,
    MessageRecipientData,
    JustificationData,
    NoteData,
    PointGradeData,
    SentMessageData,
    SchoolData,
)

# Parsers live in the `librus-synergia` library. `merge_timetables`,
# `decode_message_content`, `resolve_sender_name` and `parse_grade_value`
# are re-exported from here for calendar.py/services.py/sensor.py.
from librus_synergia.parsers import (  # noqa: F401
    collect_lid_user_identifiers,
    decode_message_content,
    extract_student_identifier,
    extract_token_user_identifier,
    merge_timetables,
    parse_attendance_types,
    parse_attendances,
    parse_behaviour_grades,
    parse_class,
    parse_comment_text_map,
    parse_descriptive_grades,
    parse_auth_subjects,
    parse_descriptive_skills,
    parse_grading_system,
    parse_partial_grades,
    parse_free_day_types,
    parse_free_days,
    parse_grade_categories,
    parse_grade_value,
    parse_grades,
    parse_homework_assignments,
    parse_homeworks,
    parse_id_name_map,
    parse_kindergarten_activity_types,
    parse_kindergarten_classrooms,
    parse_kindergarten_group,
    parse_kindergarten_teachers,
    parse_lesson_subjects,
    parse_lucky_number,
    parse_me,
    parse_message,
    parse_message_list,
    parse_messages,
    parse_notes,
    parse_parent_teacher_conferences,
    parse_justifications,
    parse_realizations,
    parse_extra_activities,
    parse_library_lendings,
    parse_message_recipients,
    validate_message,
    parse_plan_changes,
    parse_school_files,
    parse_school_trips,
    parse_text_grade_categories,
    parse_timetable_entries,
    plan_differences,
    parse_text_grades,
    parse_user_class_register_number,
    parse_point_grade_categories,
    parse_point_grades,
    parse_school,
    parse_school_notices,
    parse_student_number,
    point_grades_enabled,
    resolve_sender_name,
)

from .absence_days import is_late_type_name
from .const import (
    MESSAGE_SEND_LIMIT_PER_HOUR,
    AVERAGE_MODE_ARITHMETIC,
    CONF_ANNOUNCEMENTS_ENABLED,
    CONF_AVERAGE_MODE,
    CONF_BEHAVIOUR_GRADES_ENABLED,
    CONF_COOKIES,
    CONF_DESCRIPTIVE_GRADES_ENABLED,
    CONF_FREE_DAYS_ENABLED,
    CONF_GRADE_THRESHOLDS,
    CONF_MESSAGES_COUNT,
    CONF_EXTRA_ACTIVITIES,
    CONF_MESSAGES_ENABLED,
    CONF_POINT_GRADE_THRESHOLDS,
    CONF_POINT_GRADE_THRESHOLDS_BY_SUBJECT,
    CONF_SUBJECT_NAMES,
    CONF_GRADE_CATEGORY_NAMES,
    CONF_QUIET_HOURS_ENABLED,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_START,
    CONF_SESSION_LOGGED_IN_AT,
    CONF_STUDENT_NUMBER,
    CONF_SMART_POLLING,
    CORE_ENDPOINT_LABELS,
    DEFAULT_ANNOUNCEMENTS_ENABLED,
    DEFAULT_AVERAGE_MODE,
    DEFAULT_BEHAVIOUR_GRADES_ENABLED,
    DEFAULT_DESCRIPTIVE_GRADES_ENABLED,
    DEFAULT_FREE_DAYS_ENABLED,
    DEFAULT_MESSAGES_COUNT,
    DEFAULT_EXTRA_ACTIVITIES,
    DEFAULT_MESSAGES_ENABLED,
    EXTRA_ACTIVITY_KINDS,
    DEFAULT_QUIET_HOURS_ENABLED,
    DEFAULT_QUIET_HOURS_END,
    DEFAULT_QUIET_HOURS_START,
    DEFAULT_SMART_POLLING,
    DOMAIN,
    MAX_MESSAGES_COUNT,
    MIN_MESSAGES_COUNT,
    EVENT_ACHIEVEMENT_UNLOCKED,
    EVENT_AGENDA_CHANGED,
    EVENT_FORECAST_CHANGED,
    EVENT_GRADE_CHANGED,
    EVENT_JUSTIFICATION_STATUS,
    EVENT_LIBRARY_CHANGED,
    EVENT_NEW_SCHOOL_DOCUMENT,
    EVENT_NEW_SCHOOL_TRIP,
    EVENT_NEW_ABSENCE,
    EVENT_NEW_ANNOUNCEMENT,
    EVENT_NEW_LATE,
    EVENT_NEW_GRADE,
    EVENT_NEW_HOMEWORK,
    EVENT_NEW_HOMEWORK_ASSIGNMENT,
    EVENT_MESSAGE_READ,
    EVENT_NEW_MESSAGE,
    EVENT_NEW_NOTE,
    EVENT_TIMETABLE_CHANGED,
    ISSUE_OPTIONAL_ENDPOINT_DEGRADED,
    ISSUE_SCHOOL_YEAR_ROLLOVER,
    CONF_SUBJECT_COLORS,
    LAST_GOOD_DATA_MAX_AGE,
    LUCKY_NUMBER_PUBLISH_HOUR,
    OPTIONAL_ENDPOINT_LABELS,
    OUTAGE_BACKOFF_MAX,
    REFERENCE_DATA_ENDPOINT_LABELS,
    SMART_POLLING_DAY_OFF,
    SMART_POLLING_NIGHT,
    SMART_POLLING_NIGHT_END,
    SMART_POLLING_NIGHT_START,
    HELD_EVENTS_DELAY,
    STATE_SAVE_DELAY,
    STATE_SAVE_MAX_INTERVAL,
    STATE_STORE_VERSION,
    STATUS_DEGRADED,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_STALE,
)
from .achievements import Badge, compute_badges, key_title
from .subject_colors import parse_subject_colors
from .subject_names import (
    category_key,
    parse_category_names,
    parse_subject_names,
    rename_subjects,
)
from .forecast import (
    PointThresholds,
    PointThresholdsArg,
    SubjectForecast,
    average_sums,
    forecast_basis,
    parse_point_thresholds,
    parse_point_thresholds_by_subject,
    parse_thresholds,
    point_grade_value,
    subject_forecasts,
)
from .proposals import compare as compare_proposal
from .proposals import proposal_for

if TYPE_CHECKING:
    from .ai_summary import LibrusWeeklySummary

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")

# Label for degraded-endpoint tracking of the informacja web page (listed
# in const.MISC_DEGRADABLE_ENDPOINT_LABELS too).
STUDENT_INFO_LABEL = "Informacja"

# Kindergarten discovery (see `_async_maybe_discover_kindergarten`): how
# long to wait before trying again after finding nothing, and how many
# candidate LIDs to probe per attempt.
_KINDERGARTEN_DISCOVERY_RETRY = timedelta(hours=24)
_ARCHIVE_REFRESH_INTERVAL = timedelta(hours=24)
# Wiadomości mailbox for past school years.
ARCHIVE_MAILBOX = "archive/inbox"
_KINDERGARTEN_MAX_CANDIDATES = 6

# The order of `_async_fetch_core_payloads`' result: Me, tier 1, tier 2.
_CORE_PAYLOAD_LABELS = ("Me", *CORE_ENDPOINT_LABELS, *OPTIONAL_ENDPOINT_LABELS)
# Optional endpoints parsed in _build_data from their raw payloads.
_EXTRA_LABELS = (
    "BaseTextGrades",
    "Realizations",
    "SchoolTrips",
    "SchoolFiles",
    "EbiblioLendings",
    "Calendars/Substitutions",
    "TimetableEntries",
    "DescriptiveGrades/Comments",
    "DescriptiveGrades/Skills",
    "PartialGrades",
    "Auth/Subjects",
    *EXTRA_ACTIVITY_ENDPOINTS.values(),
)
# Read receipts: the newest sent messages from the last this-many days.
_READ_RECEIPT_DAYS = 30
def _redact_message_error(err: Exception) -> str:
    """An error for the recipient summary: its type and HTTP status only
    (a message could echo names)."""
    status = getattr(err, "status_code", None)
    return f"{type(err).__name__}" + (f" (HTTP {status})" if status else "")


# How long the message recipient list is kept (see async_message_recipients).
_MESSAGE_RECIPIENTS_TTL = timedelta(hours=1)
_READ_RECEIPT_MESSAGES = 5
# Lesson topics, trips and school documents change a few times a day.
_MESSAGES_QUICK_RECHECKS = 3
# Reference endpoints for a school setting that may be closed to an account
# (403/404): the default is used instead of a degraded-endpoint issue.
# Lookups a school or account may not be allowed to read: a 401/403/404 is
# an empty answer (the default grade scale, unnamed class free days), not a
# degraded endpoint.
_SCHOOL_SETTING_LABELS = frozenset({"GradingSystem", "ClassFreeDays/Types"})
# Optional modules a school may not have at all (no e-library, no access
# to the year's plan changes): a refusal (401/403/404) is an empty answer,
# asked again on the endpoint's own schedule - not a degraded endpoint.
# The lists of activities outside the timetable (issue #23) are optional
# modules too.
_OPTIONAL_MODULE_LABELS = frozenset(
    {"EbiblioLendings", "Calendars/Substitutions", *EXTRA_ACTIVITY_ENDPOINTS.values()}
)


def _is_module_refusal(err: BaseException) -> bool:
    """A 403/404, or a 401 "Insufficient scopes" - the account can't read
    the module. A plain 401 is a dead session, not a refusal."""
    status = getattr(err, "status_code", None)
    if status == 401:
        return not isinstance(err, LibrusSessionExpiredError)
    return status in (403, 404)
# A badge earned longer ago than this is recorded without an event - a week,
# so HA being off for a few days doesn't swallow one.
_ACHIEVEMENT_NEWS_DAYS = timedelta(days=7)
_HOURLY = timedelta(hours=1)
# The standing weekly plan changes a few times a year.
_DAILY = timedelta(days=1)
# Modules that change a few times a month at most: school-library loans,
# the whole year's plan changes (refetched at once when a polled timetable
# week changes - the fresh changes are in those weeks anyway), and the
# activities outside the timetable while the last answer had none.
_SLOW_REFRESH = timedelta(hours=6)
# A mailbox Librus answered 404 for (the account doesn't have it) is asked
# again after this long, not every cycle.
_MISSING_MAILBOX_RECHECK = timedelta(hours=24)
# A message list is reused while its mailbox's unread count stays the same,
# for at most this long (a message that arrived and was read in between
# leaves the count unchanged).
_MESSAGE_LIST_MAX_AGE = timedelta(hours=1)
# At most this many reference-data requests in flight at once - also the
# limit for the independent requests that follow the core fetch (see
# `_async_fetch_live`), which share the same semaphore.
_REFERENCE_CONCURRENCY = 6
# Timetable weeks fetched on demand (a calendar month view, Assist) - see
# `async_get_timetable_week`. A week within _WEEK_CACHE_NEAR of today is
# trusted for _WEEK_CACHE_NEAR_TTL (a substitution there still matters),
# further ones for _WEEK_CACHE_FAR_TTL; nothing older than _WEEK_CACHE_KEEP
# is kept. At most _WEEK_FETCH_CONCURRENCY weeks are fetched at once.
_WEEK_CACHE_NEAR = timedelta(weeks=3)
# How far ahead `count_lessons` (action and Assist tool) fetches real weeks:
# where a substitution or a cancelled lesson can still be known. Beyond that
# the standing plan counts just as well, and an automation counting "lessons
# until the end of the semester" every hour used to fetch up to 12 weeks.
COUNT_FETCH_WEEKS = 3
_WEEK_CACHE_NEAR_TTL = timedelta(hours=2)
_WEEK_CACHE_FAR_TTL = timedelta(hours=24)
_WEEK_CACHE_KEEP = timedelta(weeks=8)
_WEEK_FETCH_CONCURRENCY = 2
# BaseTextGrades, BehaviourGrades/Points and DescriptiveGrades: most accounts
# never have any, and the ones that do get a few a month - asked hourly
# while the last answer was empty (or, for the behaviour grade, always).
_SPARSE_REFRESH = timedelta(hours=1)
# The payloads part of the saved state (every last good response, the big
# part) is written at most this often - and on unload, and when Home
# Assistant stops (the store's final write); the small tracked state (seen
# ids, ...) right after a change. See `_maybe_schedule_save`.
_PAYLOADS_SAVE_INTERVAL = timedelta(hours=6)
# On-demand timetable weeks (async_get_timetable_week): a failed fetch is not
# retried for this long (the last copy or no lessons meanwhile), a week
# further than ON_DEMAND_WEEKS from the current one is never fetched, and a
# rejected session isn't logged in again for an on-demand week within
# _ON_DEMAND_RELOGIN_GAP of the last forced login. Short on purpose: Librus
# drops a session after about 10 minutes without a request (its oauth_token
# cookie comes with Max-Age=600), so a rejection several minutes after a good
# login is ordinary and a new login fixes it. Found live 2026-11-14: at 10
# minutes the guard turned a dashboard's month view into "Failed to fetch the
# timetable ... HTTP 401" for weeks that a login would have fetched fine.
_WEEK_FAILURE_BACKOFF = timedelta(minutes=15)
ON_DEMAND_WEEKS = 12
_ON_DEMAND_RELOGIN_GAP = timedelta(minutes=2)
# A kindergarten child's LID whose timetable Librus has refused (403) or
# failed to give for _KINDERGARTEN_REFUSED_RESET, or that has had no lesson
# in either polled week for _KINDERGARTEN_EMPTY_RESET, is dropped and the
# ordinary Timetables asked again (a child who moved on to school, a LID that
# stopped working). The empty window is long because a school break (winter,
# Easter) is not a reason: dropped after a day, the LID was found again -
# the same one, the past 30 days had lessons - every day of a break.
_KINDERGARTEN_REFUSED_RESET = timedelta(hours=24)
_KINDERGARTEN_EMPTY_RESET = timedelta(days=21)
# Read receipts: at most this many sent messages asked for at once.
_READ_RECEIPT_CONCURRENCY = 3

# Kindergarten entry summary for diagnostics (issue #14, which it solved:
# `planned`/`cancelled`/`substitution`/`substituted`, see librus-synergia's
# kindergarten notes). Kept to catch types not seen yet - entries by type,
# field names and value shapes, never names or ids. A string is shown as is
# only when it looks like an enum (starts lowercase, letters only); a LID is
# "lid", or "ref:<type>" when it is another entry's own `identifier` (how a
# substitution would point at the block it replaces).
_KG_ENUM_RE = re.compile(r"^[a-z][A-Za-z_]{0,31}$")
_KG_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_KG_TIME_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
_KG_EXAMPLE_KEYS = ("date", "startTime", "endTime")
_KG_MAX_EXAMPLES = 3


def _kindergarten_value_shape(value: Any, own_ids: dict[str, str], own: str | None) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        if value in own_ids and value != own:
            return f"ref:{own_ids[value]}"
        if value.startswith("LID-") or value == own:
            return "lid"
        if _KG_DATE_RE.match(value):
            return "date"
        if _KG_TIME_RE.match(value):
            return "time"
        if _KG_ENUM_RE.match(value):
            return f"'{value}'"
        return "text"
    if isinstance(value, list):
        inner = sorted({_kindergarten_value_shape(item, own_ids, own) for item in value})
        return f"list[{', '.join(inner)}]"
    if isinstance(value, dict):
        return f"object{{{', '.join(sorted(str(key) for key in value))}}}"
    return type(value).__name__


def summarize_kindergarten_entries(entries: Any) -> dict[str, Any]:
    """Per entry `type`: how many, every field's value shapes, and a few
    examples (date and times only) - see `_KG_ENUM_RE`."""
    if not isinstance(entries, list):
        return {}
    items = [entry for entry in entries if isinstance(entry, dict)]
    own_ids = {
        entry["identifier"]: str(entry.get("type") or "planned")
        for entry in items
        if isinstance(entry.get("identifier"), str)
    }
    summary: dict[str, Any] = {}
    for entry in items:
        kind = str(entry.get("type") or "planned")
        bucket = summary.setdefault(kind, {"count": 0, "fields": {}, "examples": []})
        bucket["count"] += 1
        own = entry.get("identifier") if isinstance(entry.get("identifier"), str) else None
        for key, value in entry.items():
            shapes = bucket["fields"].setdefault(str(key), [])
            shape = _kindergarten_value_shape(value, own_ids, own)
            if shape not in shapes:
                shapes.append(shape)
        if len(bucket["examples"]) < _KG_MAX_EXAMPLES:
            bucket["examples"].append(
                {key: entry.get(key) for key in _KG_EXAMPLE_KEYS if isinstance(entry.get(key), str)}
            )
    return summary


def _receipt_interval(message: MessageData, now: datetime) -> timedelta:
    """How often a sent message's read receipts are asked again: hourly for
    two days (most people read within that), every 6 hours up to a week,
    then daily until READ_RECEIPT_DAYS. A message that waited for a reader
    for a month used to be asked 24 times a day."""
    sent = dt_util.parse_datetime((message.send_date or "").replace(" ", "T"))
    if sent is None:
        return _HOURLY
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=dt_util.get_default_time_zone())
    age = now - sent
    if age < timedelta(days=2):
        return _HOURLY
    if age < timedelta(days=7):
        return _SLOW_REFRESH
    return _DAILY


def _week_start(day: date) -> date:
    """The Monday of `day`'s ISO week."""
    return day - timedelta(days=day.weekday())


_USERS_SOURCE_RE = re.compile(r"^Users/(\d+)$")


def _kindergarten_source_label(source: str | None, me_payload: Any) -> str | None:
    """A kindergarten discovery source without the account's numeric id:
    "Users/<id>" (saved by older versions) becomes "Users/UserId" or
    "Users/Id" - the `Me.Account` field it came from - and "Users/Id"
    when `/Me` no longer tells (the id is redacted everywhere else in
    diagnostics; this one was exported as is)."""
    if source is None or (match := _USERS_SOURCE_RE.match(source)) is None:
        return source
    me = me_payload.get("Me") if isinstance(me_payload, dict) else None
    account = me.get("Account") if isinstance(me, dict) else None
    number = int(match.group(1))
    if isinstance(account, dict) and account.get("UserId") == number:
        return "Users/UserId"
    return "Users/Id"


def on_demand_week_starts(first: date, last: date) -> list[date]:
    """The Mondays of the weeks from `first` to `last` (any days in them)
    that an on-demand timetable request may cover - at most ON_DEMAND_WEEKS
    weeks either side of the current one. A dashboard asking for a whole
    year (or a far-off date) gets no lessons there instead of dozens of
    requests to Librus."""
    this_week = _week_start(dt_util.now().date())
    limit = timedelta(weeks=ON_DEMAND_WEEKS)
    week = max(_week_start(first), this_week - limit)
    end = min(_week_start(last), this_week + limit)
    weeks: list[date] = []
    while week <= end:
        weeks.append(week)
        week += timedelta(days=7)
    return weeks


def _school_year(day: date) -> int:
    """The calendar year a school year starts in (September)."""
    return day.year if day.month >= 9 else day.year - 1


def _same_signature(new: tuple[Any, ...], old: tuple[Any, ...]) -> bool:
    """Two `_build_signature` results: the lookups the very same objects,
    everything else equal."""
    (new_identity, new_values), (old_identity, old_values) = new, old
    return (
        len(new_identity) == len(old_identity)
        and all(a is b for a, b in zip(new_identity, old_identity))
        and new_values == old_values
    )


def _has_lessons(payload: Any) -> bool:
    """Whether one week's raw timetable payload (either API) holds a lesson."""
    try:
        return any(merge_timetables(payload).values())
    except Exception:  # noqa: BLE001 - a garbled payload just has no lessons
        return False


# Positions in `_async_fetch_core_payloads`' result.
_TIMETABLE_THIS_WEEK = _CORE_PAYLOAD_LABELS.index("Timetable (this week)")
_TIMETABLE_NEXT_WEEK = _CORE_PAYLOAD_LABELS.index("Timetable (next week)")
# Both weeks live in `_timetable_cache` (keyed by the week's Monday, so the
# copy can't belong to the wrong week after Sunday); they aren't kept among
# the last good responses too.
_TIMETABLE_WEEK_LABELS = frozenset({"Timetable (this week)", "Timetable (next week)"})
# The comment lookups and the raw payload whose `Comments` ids they resolve.
_COMMENT_SOURCES = {
    "Grades/Comments": "Grades",
    "BehaviourGrades/Points/Comments": "BehaviourGrades/Points",
}


def _as_id(value: Any) -> Any:
    """An id from a raw payload as the lookups key it: int when it is one."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _referenced_ids(payload: Any, list_key: str, field: str) -> set[Any]:
    """Ids of `field` (`{"Id": ...}`) across the items of a raw list payload,
    e.g. every grade's category id."""
    items = payload.get(list_key) if isinstance(payload, dict) else None
    ids: set[Any] = set()
    for item in items if isinstance(items, list) else []:
        ref = item.get(field) if isinstance(item, dict) else None
        if isinstance(ref, dict) and ref.get("Id") is not None:
            ids.add(_as_id(ref["Id"]))
    return ids


def _referenced_comment_ids(payload: Any, list_key: str = "Grades") -> set[Any]:
    """Comment ids the items of a raw grades payload point at - bare ids or
    `{"Id": ...}` objects (CONFIRMED live 2026-10-09: objects)."""
    items = payload.get(list_key) if isinstance(payload, dict) else None
    ids: set[Any] = set()
    for item in items if isinstance(items, list) else []:
        comments = item.get("Comments") if isinstance(item, dict) else None
        for entry in comments if isinstance(comments, list) else []:
            comment_id = entry.get("Id") if isinstance(entry, dict) else entry
            if comment_id is not None:
                ids.add(_as_id(comment_id))
    return ids


def _comment_ids(payload: Any) -> set[Any]:
    """Every comment id a `{"Comments": [{"Id", "Text"}]}` payload holds
    (with or without text - an empty one is still known)."""
    items = payload.get("Comments") if isinstance(payload, dict) else None
    return {
        _as_id(item["Id"])
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and item.get("Id") is not None
    }


def school_file_url(path: str | None) -> str | None:
    """Absolute Synergia URL of a school document's download path."""
    if not path:
        return None
    return path if path.startswith("http") else f"https://synergia.librus.pl{path}"


# The reference responses that must all be saved for the lookups to be
# rebuilt from them after a restart (async_restore_state). The grade scale
# may be closed to an account - then the default one is used anyway.
_RESTORABLE_REFERENCE_LABELS = tuple(
    label for label in REFERENCE_DATA_ENDPOINT_LABELS if label not in _SCHOOL_SETTING_LABELS
)
# Labels of the two point-grade requests (const.MISC_DEGRADABLE_ENDPOINT_LABELS).
_POINT_GRADE_LABELS = ("PointGrades", "PointGrades/Categories")
# Teachers' comments on point grades (const.MISC_DEGRADABLE_ENDPOINT_LABELS),
# asked like the other comment lookups.
_POINT_GRADE_COMMENTS_LABEL = "PointGrades/Comments"
# `_async_get_messages`' result when nothing was fetched.
_NO_MESSAGES: tuple[Any, ...] = (0, {}, [], [], [], [], [], [])

# Mailboxes `mark_message_read` takes -> the LibrusData list holding them,
# and their place in the messages tuple above (count, counts, inbox,
# substitutions, alerts, justifications, outbox, archive). Sent messages
# are left out: there's nothing of ours to mark read there.
_MARKABLE_MAILBOXES: dict[str, str] = {
    "inbox": "messages",
    "substitutions": "substitution_messages",
    "alerts": "alert_messages",
    "justifications": "justification_messages",
    ARCHIVE_MAILBOX: "archived_messages",
}
# Mailboxes besides the inbox whose new messages fire EVENT_NEW_MESSAGE (the
# inbox goes through the library's ChangeTracker). Not the outbox (our own
# messages) or the archive (already read).
_EVENT_MAILBOXES = ("substitutions", "alerts", "justifications")
_MESSAGE_TUPLE_POSITIONS: dict[str, int] = {
    "inbox": 2,
    "substitutions": 3,
    "alerts": 4,
    "justifications": 5,
    ARCHIVE_MAILBOX: 7,
}


# Agenda fields whose change fires EVENT_AGENDA_CHANGED (names resolved
# alongside, but compared by id so a renamed category isn't a change).
_AGENDA_COMPARED = ("date", "time_from", "content", "category_id", "subject_id")


# What first_seen() tracks, and how long an item Librus no longer lists is
# remembered.
_FIRST_SEEN_KINDS = ("agenda", "plan_changes")
_FIRST_SEEN_KEPT = timedelta(days=60)


# The grades whose edits and deletions fire EVENT_GRADE_CHANGED: "grades" are
# the ordinary ones (/Grades), the rest the kinds in `_known_items`.
_GRADE_SOURCES = (
    "grades",
    "text_grades",
    "descriptive_grades",
    "point_grades",
    "behaviour_grades",
)
# Grade fields whose change is an edit worth an event: the grade itself and
# what decides how it counts. A renamed category or a new comment isn't.
_GRADE_COMPARED = ("value", "points", "max_points", "weight", "counts_to_average")
# Fields that come from the grade's category: empty before means the category
# wasn't known yet, so getting a value is a lookup, not an edit.
_GRADE_LOOKUP_FIELDS = ("max_points", "weight", "counts_to_average")
# More edits and deletions than this in one kind in one sync are the school
# changing something wholesale (a category's weight, a new school year), not
# a teacher correcting a grade: recorded quietly.
_GRADE_CHANGE_BURST = 5
# Marks a saved grade missing from the last sync: removed once it is missing
# from the next one too (see _fire_grade_change_events).
_GRADE_MISSING = "missing"
_GRADE_KIND_FLAGS = {
    "semester": "is_semester",
    "final": "is_final",
    "semester_proposition": "is_semester_proposition",
    "final_proposition": "is_final_proposition",
}


def _agenda_fields(item: Any, data: LibrusData) -> dict[str, Any]:
    """One Agenda entry as a JSON-able dict (saved, and the event payload)."""
    return {
        "date": item.date,
        "time_from": item.time_from,
        "content": (item.content or "")[:500],
        "category_id": item.category_id,
        "category": data.homework_categories.get(item.category_id)
        if item.category_id is not None
        else None,
        "subject_id": item.subject_id,
        "subject": data.subjects.get(item.subject_id) if item.subject_id is not None else None,
    }


def lesson_change(day: date, lesson: LessonData, data: LibrusData) -> dict[str, Any]:
    """What a substituted lesson changes compared with the plan (Librus
    flags room changes and moved lessons as substitutions too, with the
    original in `lesson.original`). `kind` is `canceled`, `substitution`
    (another teacher or subject), `room_change`, `moved` or None for an
    ordinary lesson; the rest are resolved names (None when unknown)."""
    original = lesson.original

    def name(lookup: dict[Any, str], key: Any) -> str | None:
        return lookup.get(key) if key is not None else None

    result: dict[str, Any] = {
        "kind": None,
        "room_changed": lesson.room_changed,
        "classroom": name(data.classrooms, lesson.classroom_id),
        "original_classroom": name(data.classrooms, original.classroom_id) if original else None,
        "original_subject": name(data.subjects, original.subject_id) if original else None,
        "original_teacher": name(data.teachers, original.teacher_id) if original else None,
        "original_date": original.date if original else None,
        "original_lesson_no": original.lesson_no if original else None,
    }
    if lesson.is_canceled:
        result["kind"] = "canceled"
    elif lesson.is_substitution:
        result["kind"] = "substitution"
        if original is not None:
            same_lesson = (original.subject_id in (None, lesson.subject_id)) and (
                original.teacher_id in (None, lesson.teacher_id)
            )
            moved = (original.date is not None and original.date[:10] != day.isoformat()) or (
                original.lesson_no is not None and original.lesson_no != lesson.lesson_no
            )
            if same_lesson and moved:
                result["kind"] = "moved"
            elif same_lesson and lesson.room_changed:
                result["kind"] = "room_change"
    return result


def free_day_lesson_range(item: FreeDayData) -> tuple[int | None, int | None]:
    """The first and last freed lesson of a free day that frees only some
    lessons (one end alone stands for both); (None, None) for a whole day."""
    first = item.lesson_no_from if item.lesson_no_from is not None else item.lesson_no_to
    last = item.lesson_no_to if item.lesson_no_to is not None else item.lesson_no_from
    return first, last


def free_day_lessons(item: FreeDayData) -> str | None:
    """ "3-5" (or "3") for a free day that frees only some lessons
    (`LessonNoFrom` / `LessonNoTo`), None for a whole day off."""
    if item.whole_day:
        return None
    first, last = free_day_lesson_range(item)
    return str(first) if first == last else f"{first}-{last}"


def state_store_key(entry_id: str) -> str:
    """Storage key of one entry's saved coordinator state (the tracked
    part - see `LibrusDataUpdateCoordinator._maybe_schedule_save`)."""
    return f"{DOMAIN}.{entry_id}.state"


def payload_store_key(entry_id: str) -> str:
    """Storage key of one entry's saved responses (the big part)."""
    return f"{DOMAIN}.{entry_id}.payloads"


def _cookie_identity(cookies: Any) -> frozenset[tuple[Any, ...]]:
    """What decides whether the config entry's copy of the session cookies
    needs rewriting: each cookie's name, domain and path - and the value of
    the long-lived DeviceCookie, whose loss would bring back the captcha.
    The short-lived token values change with every refresh and live in the
    coordinator's saved state instead."""
    if not isinstance(cookies, list):
        return frozenset()
    return frozenset(
        (
            cookie.get("name"),
            cookie.get("domain"),
            cookie.get("path", "/"),
            cookie.get("value") if cookie.get("name") == "DeviceCookie" else None,
        )
        for cookie in cookies
        if isinstance(cookie, dict)
    )


_MESSAGE_FIELDS = frozenset(field.name for field in dataclasses.fields(MessageData))


def _messages_from_saved(items: list[Any]) -> list[MessageData]:
    """Message previews saved by `_throttles_to_save`; one that no longer
    fits the library's MessageData is dropped (refetched anyway)."""
    messages = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            messages.append(MessageData(**{k: v for k, v in item.items() if k in _MESSAGE_FIELDS}))
        except TypeError:
            continue
    return messages


def _restore_id(key: str) -> int | str:
    """JSON object keys are strings - subject ids are ints."""
    try:
        return int(key)
    except ValueError:
        return key


def optional_endpoint_issue_id(entry_id: str, label: str) -> str:
    """Stable repair-issue id for one entry's one supplementary-endpoint
    degradation. Public (not underscore-prefixed) - `__init__.py::
    async_remove_entry` needs to compute the same ids to clear them when a
    config entry is deleted for good, without needing a live coordinator."""
    return f"{ISSUE_OPTIONAL_ENDPOINT_DEGRADED}_{entry_id}_{label.lower().replace('/', '_')}"


def unmatched_setting_issue_id(entry_id: str, kind: str) -> str:
    """Repair-issue id for one entry's lines under Configure that match
    nothing (`const.UNMATCHED_SETTING_ISSUES`) - public for the same reason
    as `optional_endpoint_issue_id`."""
    return f"{kind}_{entry_id}"


def school_year_issue_id(entry_id: str) -> str:
    """Stable repair-issue id for one entry's school-year-rollover check -
    see `optional_endpoint_issue_id`'s docstring for why this is public."""
    return f"{ISSUE_SCHOOL_YEAR_ROLLOVER}_{entry_id}"


# "Dobra" ocena, for the good-grade-streak sensor/achievements below - 4
# ("dobry") and up. Not user-configurable (unlike e.g. the Low Grade Alert
# blueprint's own threshold input) - keeping this one fixed avoids a
# second, subtly different "what counts as good" knob to document.
_GOOD_GRADE_STREAK_THRESHOLD = 4.0


def good_grade_streak(
    grades: list[GradeData],
    grading: GradingSystemData | None = None,
    point_grades: list[PointGradeData] | None = None,
    point_thresholds: PointThresholdsArg = None,
) -> int:
    """Consecutive most-recent NUMERIC grades >= _GOOD_GRADE_STREAK_THRESHOLD,
    counting back from the newest until the first one below it. Semester/
    final grades (proposed OR actual) excluded (not day-to-day grades,
    same as the average calculation). A non-numeric mark (bz/np/...) is
    SKIPPED, not counted as breaking the streak - it isn't really a "bad
    grade", just an administrative mark, and penalizing it would feel
    unfair for what this is meant to be: a small, motivating "passa" a
    student can watch grow. `grading` is the school's grade scale (what
    "+"/"-" add) - the same one every average here uses; without it the
    streak used the default +0.5/-0.25 whatever the school's scale says.
    Point grades count too when `point_thresholds` gives their subject a
    scale: each one as the grade its percentage makes on it (the forecast's
    thresholds); without one they're skipped like a non-numeric mark."""
    dated: list[tuple[str, float | None]] = [
        (grade.add_date, parse_grade_value(grade.value, grading))
        for grade in grades
        if grade.add_date
        and not grade.is_semester_proposition
        and not grade.is_final_proposition
        and not grade.is_semester
        and not grade.is_final
    ]
    if point_thresholds:
        dated += [
            (grade.add_date, point_grade_value(grade, point_thresholds))
            for grade in point_grades or []
            if grade.add_date
        ]
    dated.sort(key=lambda item: item[0], reverse=True)
    streak = 0
    for _added, value in dated:
        if value is None:
            continue
        if value < _GOOD_GRADE_STREAK_THRESHOLD:
            break
        streak += 1
    return streak


def _days_since(dates: list[str], school_class: ClassData | None, today: date) -> int | None:
    """Shared by days_since_last_absence/days_since_last_negative_note
    below - falls back to days since the school year started
    (`ClassData.begin_school_year`) when `dates` is empty, so a student
    with a genuinely perfect record shows a real, growing streak instead
    of `unknown`. `None` only when there's truly nothing to anchor to."""
    reference = max(dates) if dates else (school_class.begin_school_year if school_class else None)
    if not reference:
        return None
    try:
        reference_date = date.fromisoformat(reference[:10])
    except ValueError:
        return None
    return max(0, (today - reference_date).days)


def days_since_last_absence(
    attendances: list[AttendanceData],
    attendance_types: dict[int, AttendanceTypeData],
    school_class: ClassData | None,
    today: date,
) -> int | None:
    dates = [
        a.date
        for a in attendances
        if a.date and (t := attendance_types.get(a.type_id)) is not None and not t.is_presence_kind
    ]
    return _days_since(dates, school_class, today)


def days_since_last_negative_note(
    notes: list[NoteData], school_class: ClassData | None, today: date
) -> int | None:
    dates = [n.date for n in notes if n.date and n.sentiment == "negative"]
    return _days_since(dates, school_class, today)


def teacher_subject_ids(timetable: dict[date, list[LessonData]]) -> dict[Any, set[Any]]:
    """teacher id -> every subject id that teacher has in the cached
    (current + next week) timetable, counting every teacher of a split
    lesson."""
    result: dict[Any, set[Any]] = {}
    for lessons in timetable.values():
        for lesson in lessons:
            if lesson.subject_id is None:
                continue
            teacher_ids = lesson.teacher_ids or (
                (lesson.teacher_id,) if lesson.teacher_id is not None else ()
            )
            for teacher_id in teacher_ids:
                result.setdefault(teacher_id, set()).add(lesson.subject_id)
    return result


def infer_subject_id(teacher_id: Any, by_teacher: dict[Any, set[Any]]) -> Any:
    """The subject a homework assignment belongs to, inferred from its
    teacher - `HomeWorkAssignments` has NO Subject field (CONFIRMED live,
    2026-10-03). Only when that teacher teaches exactly one subject in the
    timetable; a teacher with two subjects (e.g. Informatyka + WF) gives
    `None` rather than a guess."""
    subjects = by_teacher.get(teacher_id) if teacher_id is not None else None
    return next(iter(subjects)) if subjects and len(subjects) == 1 else None


def grade_improvements(grades: list[GradeData]) -> tuple[dict[int, str], set[int]]:
    """Corrections ("poprawy"): `{grade_id: value of the grade it improves}`
    for every correction, and the ids of grades that were improved later.
    The link is `Grades[].Improvement.Id` (`GradeData.improves_id`); the
    earlier grade stays in the list and keeps counting the way Librus
    reports it - this only labels the pair."""
    by_id = {g.id: g for g in grades}
    improves: dict[int, str] = {}
    improved: set[int] = set()
    for grade in grades:
        old_id = grade.improves_id
        if old_id is None:
            continue
        improved.add(old_id)
        old = by_id.get(old_id)
        if old is not None:
            improves[grade.id] = old.value
    return improves, improved


def _grade_event_details(
    grade: GradeData,
    categories: dict[int, GradeCategoryData],
    improves: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Extra `librus_synergia_new_grade` fields (issue #12) - all from data
    already fetched this cycle, no extra Librus request. `kind` says whether
    this is an ordinary grade or a semester/final one (or its proposition),
    so a notification can say "Propozycja oceny semestralnej" instead of
    presenting it like any other grade."""
    category = categories.get(grade.category_id) if grade.category_id is not None else None
    if grade.is_final:
        kind = "final"
    elif grade.is_final_proposition:
        kind = "final_proposition"
    elif grade.is_semester:
        kind = "semester"
    elif grade.is_semester_proposition:
        kind = "semester_proposition"
    else:
        kind = "normal"
    return {
        "category": category.name if category else None,
        "weight": category.weight if category else None,
        "counts_to_average": category.count_to_average if category else None,
        "comments": list(grade.comments),
        "date": grade.add_date,
        "semester": grade.semester,
        "kind": kind,
        # The value of the earlier grade this one corrects, None otherwise.
        "improves": (improves or {}).get(grade.id),
    }


def _grade_fields(
    grade: GradeData, data: LibrusData, improves: dict[int, str] | None = None
) -> dict[str, Any]:
    """An ordinary grade as a JSON-able dict: saved, compared and carried by
    EVENT_GRADE_CHANGED (EVENT_NEW_GRADE's fields without the averages, plus
    `category_id` to put the grade back for the average before)."""
    return {
        "subject_id": grade.subject_id,
        "subject": data.subjects.get(grade.subject_id, str(grade.subject_id))
        if grade.subject_id is not None
        else None,
        "value": grade.value,
        "teacher": _teacher_name(data, grade.teacher_id),
        "category_id": grade.category_id,
        **_grade_event_details(grade, data.grade_categories, improves),
    }


def _grade_from_fields(grade_id: Any, fields: dict[str, Any]) -> GradeData:
    """A saved ordinary grade (_grade_fields) back as GradeData - what the
    subject average needs, for the average before an edit or a deletion."""
    flag = _GRADE_KIND_FLAGS.get(fields.get("kind") or "")
    return GradeData(
        id=grade_id,
        value=str(fields.get("value") or ""),
        category_id=fields.get("category_id"),
        subject_id=fields.get("subject_id"),
        semester=fields.get("semester"),
        add_date=fields.get("date"),
        is_semester_proposition=flag == "is_semester_proposition",
        is_final_proposition=flag == "is_final_proposition",
        is_semester=flag == "is_semester",
        is_final=flag == "is_final",
    )


def calculate_average(
    grades: list[GradeData],
    categories: dict[int, GradeCategoryData],
    *,
    subject_id: int | None = None,
    semester: int | None = None,
    weighted: bool = True,
    grading: GradingSystemData | None = None,
) -> float | None:
    """Grade average, excluding semester/final entries (proposed OR
    actual - see GradeData.is_semester/is_final's own docstring for why
    the actual ones matter too, not just the propositions) and
    categories marked as not counting toward the average. Weighted by the
    grade category's weight unless `weighted=False` (plain arithmetic
    mean of the same counted grades). `semester` restricts to grades from
    that semester when given."""
    running, weight_total = average_sums(
        grades,
        categories,
        subject_id=subject_id,
        semester=semester,
        weighted=weighted,
        grading=grading,
    )
    if weight_total <= 0:
        return None
    return round(running / weight_total, 2)


def _teacher_name(data: LibrusData, teacher_id: Any) -> str | None:
    return data.teachers.get(teacher_id) if teacher_id is not None else None


# "Ocena zachowania miesiąc za IX/26." - the month a monthly behaviour grade
# is for (seen live 2026-10-05: a September grade added on 5 October).
_BEHAVIOUR_MONTH_RE = re.compile(r"\bza\s+([IVX]{1,4})\s*/\s*(\d{2}|\d{4})\b", re.IGNORECASE)
_ROMAN_MONTHS = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6,
    "VII": 7, "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12,
}


def behaviour_month(grade: BehaviourGradeData) -> str | None:
    """"YYYY-MM" the grade is for: from a "za IX/26" comment or text, else
    the month it was added in."""
    for text in (*grade.comments, grade.text):
        match = _BEHAVIOUR_MONTH_RE.search(text or "")
        if match and match.group(1).upper() in _ROMAN_MONTHS:
            year = int(match.group(2))
            if year < 100:
                year += 2000
            return f"{year:04d}-{_ROMAN_MONTHS[match.group(1).upper()]:02d}"
    if grade.add_date and len(grade.add_date) >= 7:
        return grade.add_date[:7]
    return None


class LibrusDataUpdateCoordinator(DataUpdateCoordinator[LibrusData]):
    """Fetches everything Librus Synergia exposes for one student."""

    # Set by async_setup_entry while the weekly AI summary is configured.
    weekly_summary: LibrusWeeklySummary | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: LibrusApiClient,
        scan_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"Librus Synergia ({client.username})",
            update_interval=scan_interval,
            config_entry=entry,
        )
        self._client = client

        # Subjects/teachers/classrooms are near-static reference data -
        # refetched at most once a day rather than every cycle.
        self._reference_data_fetched_at: datetime | None = None
        # Smart polling (see _smart_polling_skip): when the last real fetch
        # happened, and a one-shot override for a manual refresh.
        self._last_fetch_at: datetime | None = None
        self._force_next_fetch = False
        self._cached_subjects: dict[int | str, str] = {}
        # Subject names under Configure (see _display_subjects).
        # The subjects dict and option text the parse below was made from -
        # the dict itself, not its id(): a freed dict's id can come back for
        # a new one, and the old parse (with its unmatched lines) stayed.
        self._subject_names_for: tuple[dict[int | str, str], str | None] | None = None
        self._subject_names_parsed: tuple[dict[int | str, str], list[str]] = ({}, [])
        self._display_subjects_for: dict[int | str, str] | None = None
        self._display_subjects_cache: dict[int | str, str] = {}
        # Grade category names lines that didn't work (_rename_grade_categories).
        self.grade_category_names_unmatched: list[str] = []
        # Lines under Configure that matched nothing, per repair issue
        # (_check_unmatched_settings) - what the registry was last told.
        self._unmatched_reported: dict[str, tuple[str, ...]] = {}
        # Grade categories the Names step offers (_rename_grade_categories).
        self.grade_category_choices: list[str] = []
        self._cached_teachers: dict[int | str, str] = {}
        self._cached_classrooms: dict[int | str, str] = {}
        self._cached_lesson_subjects: dict[int, int] = {}
        # Class register number ("nr w dzienniku") from the student's own
        # Users record (informacja web page as a fallback), refreshed with the
        # rest of the reference data. The Configure-dialog value wins.
        self.student_number_from_librus: int | None = None
        # Kindergarten (przedszkole) accounts - issue #5 / PR #8. Their
        # standard `Timetables` 403s; the real timetable lives in a separate
        # `/gateway/ms/kindergartens/...` API keyed by the CHILD's LID
        # (`LID-AUTH-USER-...`), which has to be discovered - see
        # `_async_maybe_discover_kindergarten`. `None` = not a kindergarten
        # account (or not discovered yet).
        self._kindergarten_lid: str | None = None
        self._kindergarten_group_id: str | None = None
        self._kindergarten_source: str | None = None
        self._kindergarten_next_discovery: datetime | None = None
        # When the LID was found (its school year is checked - a new school
        # year looks again), since when its timetable has been empty, since
        # when it has been refused (or failing) and when the discovery last
        # found the same LID again after dropping it (the empty window counts
        # from then) - see `_kindergarten_lid_stale`.
        self._kindergarten_found_on: date | None = None
        self._kindergarten_empty_since: datetime | None = None
        self._kindergarten_refused_since: datetime | None = None
        self._kindergarten_confirmed_at: datetime | None = None
        # How each polled kindergarten week went this cycle (True: answered,
        # False: refused or failed) - set by `_fetch_timetable_or_unpublished`,
        # read and cleared by `_kindergarten_lid_stale`.
        self._kindergarten_week_ok: dict[date, bool] = {}
        # The polled kindergarten weeks' entries by type, for diagnostics
        # (`summarize_kindergarten_entries`). In memory only.
        self._kindergarten_entry_summary: dict[str, dict[str, Any]] = {}
        # The LID `_forget_kindergarten` just dropped, with its empty clock and
        # the reference-data time - so the discovery finding the same LID
        # again doesn't count as a new one (no INFO log, no reference refresh,
        # the empty clock keeps running). In memory only.
        self._kindergarten_dropped: dict[str, Any] | None = None
        # Set by `_fetch_timetable_or_unpublished` on a confirmed 403 - the
        # ONLY trigger for kindergarten discovery, so an ordinary account
        # (whose Timetables works) never makes a single extra request.
        self._timetable_forbidden = False
        self._cached_school: SchoolData | None = None
        self._cached_class: ClassData | None = None
        self._cached_homework_categories: dict[int, str] = {}
        self._cached_free_days: list[FreeDayData] = []
        self._cached_note_categories: dict[int, str] = {}
        self._cached_behaviour_grade_categories: dict[int, str] = {}
        # Grade categories and attendance types - reference data too (see
        # REFERENCE_DATA_ENDPOINT_LABELS). An id that isn't in them is asked
        # for again in the same cycle (_async_resolve_missing_lookups): when
        # that was last done and which ids Librus itself didn't know then.
        self._cached_grade_categories: dict[int, GradeCategoryData] = {}
        self._cached_attendance_types: dict[int, AttendanceTypeData] = {}
        self._lookup_refetched_at: dict[str, datetime] = {}
        self._unresolved_lookup_ids: dict[str, set[Any]] = {}

        # The lucky number is normally published once a day (see
        # _async_get_lucky_number for when it is asked for).
        self._cached_lucky_number: LuckyNumberData | None = None
        self._lucky_number_fetched_at: datetime | None = None

        # Wiadomości (messages) needs a one-time-per-login bootstrap (a
        # separate session cookie on wiadomosci.librus.pl) - not every cycle,
        # and not every school has this module enabled, so failure here is
        # non-fatal (see _async_get_messages).
        self._messages_bootstrapped = False
        self._messages_available = False
        # A "no access" bootstrap answer is checked again: right after a
        # restart it can come from a session another request was just
        # replacing, not from a school without Wiadomości. The first few
        # answers are rechecked every cycle, then once an hour.
        self._messages_denials = 0
        self._messages_recheck_at: datetime | None = None
        # Forced relogins one at a time (see _async_relogin).
        self._login_lock = asyncio.Lock()
        self._login_count = 0
        # Mailboxes Librus answered 404 for - this account doesn't have
        # them (the Messages card hides their chips). Asked again once a
        # day (_MISSING_MAILBOX_RECHECK), from when each was last probed.
        self.missing_mailboxes: set[str] = set()
        self._mailbox_probed_at: dict[str, datetime] = {}
        # The last message list of each mailbox, when it was fetched and the
        # mailbox's unread count then - reused while that count stays the
        # same (see _reusable_mailbox_list). The unread counts themselves are
        # asked for every cycle.
        self._mailbox_lists: dict[str, list[MessageData]] = {}
        self._mailbox_fetched_at: dict[str, datetime] = {}
        self._mailbox_counts: dict[str, int | None] = {}
        # Mailboxes whose fetch failed this cycle (their list is empty then).
        self._failed_mailboxes: set[str] = set()
        # The archive (past school years) is read once a day.
        self._archived_messages: list[MessageData] = []
        # Read receipts of recently sent messages: message id -> who it
        # went to and when each one read it (see _async_refresh_read_receipts).
        self.read_receipts: dict[str, dict[str, Any]] = {}
        self._receipts_fetched_at: dict[str, datetime] = {}
        self._archive_fetched_at: datetime | None = None

        # New-item bus events: the library's ChangeTracker remembers what
        # has been seen and reports what's new. The first cycle only seeds
        # it instead of replaying history as "new" on install; what has been
        # seen is saved across restarts (async_restore_state).
        self._change_tracker = ChangeTracker()
        # Tracker kinds whose data wasn't there when the tracker was seeded
        # (a failed fetch, a module switched off in the options, an
        # unpublished timetable). The first time real data arrives for one
        # of them it is recorded silently instead of being announced as a
        # whole batch of "new" items.
        self._unseeded_kinds: set[str] = set()
        self._message_window_grew = False
        # Optional modules the school refused (403/404) at their last poll -
        # on-demand fetches skip them (see _async_fetch_extra_week).
        self._refused_modules: set[str] = set()
        # A polled timetable week changed this cycle (see
        # _remember_timetable_week).
        self._timetable_changed_this_cycle = False
        # Bus events fired before Home Assistant has started (the first
        # refresh runs while it boots), in order, and the listener that fires
        # them once it has - see async_fire_event. Saved with the tracked
        # state, next to the ids they announce: an unload, a failed setup or
        # a stop before the start leaves them to the next setup.
        self._held_events: list[tuple[str, dict[str, Any]]] = []
        # Waiting for STARTED, then for HELD_EVENTS_DELAY after it.
        self._fire_held_at_start: CALLBACK_TYPE | None = None
        entry.async_on_unload(self._async_cancel_fire_at_start)
        # Earned badge key ("sixes_10") -> date earned (YYYY-MM-DD). None =
        # not seeded yet: the first computation records everything silently
        # (badges are dated from the whole school year, so an install or an
        # upgrade must not announce them all). Never revoked once earned.
        # See _check_achievements and achievements.py.
        self._achievement_dates: dict[str, str] | None = None
        # The school year (its start date) the badges above belong to; a new
        # school year starts them over.
        self._achievement_year: str | None = None
        # Badges from the last cycle, for the Rank sensor.
        self.badges: list[Badge] = []
        # Homework ever ticked in the to-do list (the to-do itself forgets
        # ticks once Librus drops the homework) - for the homework badge.
        self.homework_done_ever: set[str] = set()
        # Badge keys saved by 0.12.4 or older (no dates), until the next
        # cycle merges them into `_achievement_dates` - saved under the old
        # "achievements" key meanwhile, so a save before that (an unload
        # while Librus is down) doesn't lose them.
        self._legacy_achievements: list[str] = []
        # The dates hold only legacy keys so far: the first pass that
        # records badges is still the quiet seeding one.
        self._achievement_seed_pending = False
        # Set on unload (async_close_state): no more delayed writes after the
        # final one.
        self._closed = False
        # subject id -> forecast grade at the previous poll (None = not
        # seeded yet), and the basis it was computed on.
        self._known_forecast: dict[int, int] | None = None
        self._known_forecast_basis: str | None = None
        # The settings the known forecast was worked out with (thresholds,
        # average mode, point scales) - a change of them is not a change of
        # the child's grades, so it re-seeds quietly.
        self._known_forecast_settings: str | None = None
        # Real homework assignments - the library's ChangeTracker doesn't
        # cover HomeWorkAssignments, so same seed-then-union set as above.
        self._known_homework_assignment_ids: set[Any] | None = None
        # Agenda entry id -> its last seen fields (see
        # _fire_agenda_change_events); None until the first sync.
        self._known_agenda: dict[str, dict[str, Any]] | None = None
        # Justification id -> its last seen status (None until first sync).
        self._known_justifications: dict[str, str] | None = None
        # Library lending id -> {title, author, lent_on} (None until the first
        # sync, which only seeds it) - see _fire_library_events.
        self._known_library: dict[str, dict[str, Any]] | None = None
        # Message recipients (fetched at, list) and when messages were sent
        # (the hourly sending limit) - memory only.
        self._message_recipients: tuple[datetime, list[MessageRecipientData]] | None = None
        # What the last recipient-list fetch saw (diagnostics only, no names).
        self.message_recipients_summary: dict[str, Any] | None = None
        self._sent_at: list[datetime] = []
        # Ids already announced per kind (text, descriptive, point and
        # behaviour grades, school trips, school documents, latenesses,
        # messages in the mailboxes other than the inbox); None until the
        # first sync, which only seeds them.
        self._known_items: dict[str, set[Any] | None] = {
            "text_grades": None,
            "descriptive_grades": None,
            "point_grades": None,
            "behaviour_grades": None,
            "school_trips": None,
            "school_files": None,
            "late": None,
            **{f"{box}_messages": None for box in _EVENT_MAILBOXES},
        }
        # Every grade as last seen, per kind ("grades" for the ordinary ones,
        # then the kinds above) - what an edit or a deletion is compared
        # against (see _fire_grade_change_events). None until the first sync,
        # which only seeds it.
        self._known_grades: dict[str, dict[str, dict[str, Any]] | None] = dict.fromkeys(
            _GRADE_SOURCES
        )
        # The school year those grades are from (Classes BeginSchoolYear): a
        # new one starts _known_grades over.
        self._known_grades_year: str | None = None
        # The edits seen this school year, per kind and grade id: when the
        # change was noticed and what the changed fields were before
        # ({"at": ISO time, "previous": {field: old value}}). Librus keeps no
        # modification date, so this is what lets the cards put an edited
        # grade ("bz" -> "5") back at the top (issue #28). See grade_edit().
        self._grade_edits: dict[str, dict[str, dict[str, Any]]] = {}
        # When an Agenda entry and a plan change (Calendars/Substitutions)
        # first showed up, per id - Librus gives neither an add date, and the
        # Recent activity card lists them under the day they appeared (issue
        # #28). None until the first sync, which records what's there with
        # "" (appeared before we looked). See first_seen().
        self._first_seen: dict[str, dict[str, str] | None] = dict.fromkeys(_FIRST_SEEN_KINDS)
        # When each throttled optional endpoint last answered (see
        # _async_optional).
        self._fetched_at: dict[str, datetime] = {}
        self._cached_text_grade_categories: dict[int, tuple[str, bool]] = {}
        # The school's grade scale ("+"/"-" values, whether 0 counts).
        self._cached_grading_system = GradingSystemData()
        self._cached_homework_assignment_categories: dict[int | str, str] = {}

        # First-failure timestamp per OPTIONAL_ENDPOINT_LABELS entry - used
        # to raise a repair issue only once a supplementary endpoint has
        # failed on EVERY attempt for a week straight (not a single
        # hiccup). In-memory only, same "a HA restart just re-seeds
        # quietly" tradeoff as the new-item id sets above - a restart just
        # restarts the 7-day countdown, which is fine for something this
        # low-stakes.
        self._optional_endpoint_first_failure: dict[str, datetime] = {}

        # Saved across restarts (see async_restore_state): the last good
        # response per endpoint label and per timetable week - the fallback
        # when one fails, or when Librus is down while HA starts.
        self._state_store: Store[dict[str, Any]] = Store(
            hass, STATE_STORE_VERSION, state_store_key(entry.entry_id)
        )
        self._last_good: dict[str, Any] = {}
        self._timetable_cache: dict[str, Any] = {}
        # On-demand weeks outside the polled two (see async_get_timetable_
        # week): week Monday -> (lessons, fetched at), the fetches in flight,
        # and how many may run at once.
        self._week_cache: dict[date, tuple[dict[date, list[LessonData]], datetime]] = {}
        self._week_fetches: dict[date, asyncio.Task[dict[date, list[LessonData]]]] = {}
        self._week_fetch_limit = asyncio.Semaphore(_WEEK_FETCH_CONCURRENCY)
        # The same weeks' activities outside the timetable (issue #23):
        # week Monday -> (activities, fetched at).
        self._extra_week_cache: dict[date, tuple[list[ExtraActivityData], datetime]] = {}
        # The Monday of the two weeks the polled activities cover - a new
        # week asks again at once instead of after the hourly cache.
        self._extra_activities_from: date | None = None
        # Week Monday -> when its on-demand fetch last failed (not retried
        # for _WEEK_FAILURE_BACKOFF), and when the last forced login was made.
        self._week_failed_at: dict[date, datetime] = {}
        self._last_forced_login_at: datetime | None = None
        # How rejected sessions were renewed since start (`session_renewals`,
        # shown in the diagnostics): Librus's token refresh or a password login.
        self._token_renewals = 0
        self._password_logins = 0
        self._last_token_renewal_at: datetime | None = None
        self._last_password_login_at: datetime | None = None
        # True from a token refresh until a request on the refreshed session
        # works. A rejection while it's still True means the refresh gave a
        # session Librus won't take, so the next renewal is a password login
        # - else every cycle refreshed the token, was rejected again and
        # never fell back to the password.
        self._token_session_unproven = False
        # The last answer for each polled timetable week, for the week asked
        # only hourly (`_polled_week`).
        self._polled_week_payloads: dict[date, tuple[dict[str, Any], datetime]] = {}
        # Wiadomości since start (`session_renewals` in the diagnostics): how
        # often its session was set up, and how often a cycle's first attempt
        # failed and was retried with a fresh one - to see whether that
        # session also dies between polls.
        self._messages_bootstraps = 0
        self._messages_retries = 0
        # The shared clock of the school-day entities (school_day.py),
        # created by the first one; stopped on unload.
        self.school_day_clock: Any = None
        # The saved state is two files (see _maybe_schedule_save): the small
        # tracked state above (`_state_store` - seen ids, receipts, badges,
        # the session, throttles), written soon after it changes, and the
        # big payloads (`_payload_store` - every last good response and the
        # two timetable weeks), written at most every
        # _PAYLOADS_SAVE_INTERVAL and on unload. A stored response that
        # differs from the one before sets `_state_dirty`; the tracked state
        # is compared with a copy of what was last handed to its store
        # (`_saved_view`, see `_tracked_view`).
        self._payload_store: Store[dict[str, Any]] = Store(
            hass, STATE_STORE_VERSION, payload_store_key(entry.entry_id)
        )
        self._state_dirty = False
        self._saved_view: Any = None
        self._state_saved_at: datetime | None = None
        self._payloads_saved_at: datetime | None = None
        # When a stored response or polled timetable week last really changed
        # - saved in the tracked state (soon after it moves), so a restart can
        # tell whether the payloads file holds it (see async_restore_state).
        self._payloads_changed_at: datetime | None = None
        # A delayed payloads write is handed to the store and not written
        # yet (handing it over again would only push it later).
        self._payload_save_pending = False
        # Bumped whenever a stored response or timetable week changes - with
        # the inputs below, what tells an unchanged poll (see
        # `_build_signature`): then the last data object is kept without
        # parsing everything again.
        self._input_version = 0
        self._built_signature: tuple[Any, ...] | None = None
        self._built_data: LibrusData | None = None
        # The data object and day the forecast events / badges were last
        # worked out for (skipped while both stay the same).
        self._forecast_checked: tuple[Any, ...] | None = None
        self._achievements_checked: tuple[Any, ...] | None = None
        # Bumped whenever the change tracker's seen ids change (new items,
        # seeding, pruning) - compared instead of the id sets themselves.
        self._seen_version = 0
        # The newest session cookies (see remember_session) and the grade-
        # average statistics digests (average_history.py), both saved in
        # the tracked state.
        self._session_state: dict[str, Any] | None = None
        self.average_digests: dict[str, str] = {}
        # The last good Wiadomości result, shown while a fetch fails.
        self._last_messages: tuple[Any, ...] | None = None
        # Requests after the core fetch (reference data, extras, read
        # receipts) share this limit - see `_limited`.
        self._request_limit = asyncio.Semaphore(_REFERENCE_CONCURRENCY)
        # Health of the last cycles, for the Status / Last update sensors.
        self.last_success_at: datetime | None = None
        # The last FAILED attempt (None until a cycle fails) - a successful
        # one is `last_success_at`.
        self.last_attempt_at: datetime | None = None
        self.last_error: str | None = None
        self.failures = 0
        self.next_attempt_at: datetime | None = None
        # "live" (fetched this cycle), "stale" (Librus failed, showing the
        # last data) or "cache" (rebuilt from the saved responses at start).
        self.data_source = "live"
        # Sections shown from their saved copy this cycle (they failed).
        self.fallback_sections: set[str] = set()
        # Every endpoint label that failed this cycle, whether or not a saved
        # copy stood in for it - their new-item tracking waits for real data.
        self._failed_this_cycle: set[str] = set()
        # Whether the school grades in points (Units); None until known.
        self.point_grades_enabled: bool | None = None

    async def async_restore_state(self) -> None:
        """Load what the previous run saved: the ids already announced (so
        a grade added while HA was off still fires its event instead of
        being swallowed by the silent first-poll seeding) and the events
        still held for them (see async_fire_event), the last good
        responses, when Librus last answered, the newest session cookies and
        when each throttled request was last made (so a restart or an
        options change doesn't ask Librus for every daily lookup again). A
        missing or unreadable file just means a fresh start."""
        stored = await self._async_load(self._state_store)
        payload_stored = await self._async_load(self._payload_store)
        if stored is None and payload_stored is None:
            return
        stored = stored or {}
        if isinstance(seen := stored.get("seen"), dict):
            self._change_tracker = ChangeTracker(SeenIds.from_dict(seen))
            if isinstance(kinds := stored.get("unseeded_kinds"), list):
                self._unseeded_kinds = {str(k) for k in kinds}
        if isinstance(agenda := stored.get("agenda"), dict):
            self._known_agenda = agenda
        if isinstance(statuses := stored.get("justifications"), dict):
            self._known_justifications = statuses
        if isinstance(library := stored.get("library"), dict):
            self._known_library = library
        if isinstance(items := stored.get("known_items"), dict):
            for kind in self._known_items:
                if isinstance(ids := items.get(kind), list):
                    self._known_items[kind] = set(ids)
        if isinstance(grades := stored.get("grades"), dict):
            for source in self._known_grades:
                if isinstance(known := grades.get(source), dict):
                    self._known_grades[source] = known
        if isinstance(year := stored.get("grades_year"), str):
            self._known_grades_year = year
        if isinstance(seen := stored.get("first_seen"), dict):
            for kind in _FIRST_SEEN_KINDS:
                if isinstance(ids := seen.get(kind), dict):
                    self._first_seen[kind] = {str(k): str(v) for k, v in ids.items()}
        if isinstance(edits := stored.get("grade_edits"), dict):
            self._grade_edits = {
                str(source): dict(items) for source, items in edits.items() if isinstance(items, dict)
            }
        if isinstance(ids := stored.get("homework_assignment_ids"), list):
            self._known_homework_assignment_ids = set(ids)
        if isinstance(dates := stored.get("achievement_dates"), dict):
            self._achievement_dates = {str(k): str(v) for k, v in dates.items()}
        if isinstance(receipts := stored.get("read_receipts"), dict):
            self.read_receipts = receipts
        if isinstance(year := stored.get("achievement_year"), str):
            self._achievement_year = year
        elif self._achievement_dates is None and isinstance(
            old := stored.get("achievements"), list
        ):
            # Saved by 0.12.4 or older (keys only): kept, dated today, so an
            # achievement earned under the old rules isn't lost.
            self._legacy_achievements = [str(k) for k in old]
        self._achievement_seed_pending = stored.get("achievement_seed_pending") is True
        if isinstance(done := stored.get("homework_done_ever"), list):
            self.homework_done_ever = {str(uid) for uid in done}
        forecast = stored.get("forecast")
        if isinstance(forecast, dict) and isinstance(forecast.get("values"), dict):
            self._known_forecast = {
                _restore_id(k): v for k, v in forecast["values"].items() if isinstance(v, int)
            }
            self._known_forecast_basis = forecast.get("basis")
            settings = forecast.get("settings")
            self._known_forecast_settings = settings if isinstance(settings, str) else None
        if isinstance(number := stored.get("student_number"), int):
            self.student_number_from_librus = number
        if isinstance(digests := stored.get("average_digests"), dict):
            self.average_digests = {str(k): str(v) for k, v in digests.items()}
        self._restore_session(stored.get("session"))
        self._restore_kindergarten(stored.get("kindergarten"))
        if saved := stored.get("last_success_at"):
            self.last_success_at = dt_util.parse_datetime(saved)
        if isinstance(held := stored.get("held_events"), list):
            # Held by a setup that ended before Home Assistant had started -
            # saved with the ids they announce, fired by this one (below).
            self._held_events = [
                (event["event_type"], event["data"])
                for event in held
                if isinstance(event, dict)
                and isinstance(event.get("event_type"), str)
                and event["event_type"].startswith(f"{DOMAIN}_")
                and isinstance(event.get("data"), dict)
            ]

        # The responses: their own file since 0.12.5-beta.9; older versions
        # kept them in the tracked state (moved to the new file with the next
        # save - `_state_dirty`).
        source = payload_stored if payload_stored is not None else stored
        if payload_stored is None and isinstance(stored.get("payloads"), dict):
            self._state_dirty = True
        # How fresh the saved responses are. They are written separately from
        # the tracked state (with its fetch times) and only when a response
        # changed, so their `saved_at` is often days older than the fetch
        # times (a quiet weekend) - that alone says nothing. What does: the
        # tracked state also keeps when a response last changed
        # (`payloads_changed_at`). Written after that change, the responses
        # file holds everything those fetches brought - all fetch times are
        # trusted. Written before it, a change never reached the file (HA
        # stopped without the final write): fetch times after `saved_at` are
        # not trusted - those responses are asked for again instead of an
        # older copy passing as fresh for up to a day. A file without these
        # times (older versions): fetch times after `saved_at`, or all of them
        # without one, are not trusted - the first restart may ask once more.
        # Both in one file (older versions still): consistent.
        payloads_saved_at: datetime | None = None
        trust_until: datetime | None = None
        changed = stored.get("payloads_changed_at")
        payloads_changed_at = dt_util.parse_datetime(changed) if isinstance(changed, str) else None
        self._payloads_changed_at = payloads_changed_at
        if payload_stored is not None:
            saved_at = payload_stored.get("saved_at")
            payloads_saved_at = dt_util.parse_datetime(saved_at) if isinstance(saved_at, str) else None
            if payloads_saved_at is None:
                trust_until = datetime.min.replace(tzinfo=dt_util.UTC)
            elif payloads_changed_at is None or payloads_saved_at < payloads_changed_at:
                trust_until = payloads_saved_at
        if isinstance(payloads := source.get("payloads"), dict):
            self._last_good = payloads
            if isinstance(units := payloads.get("Units"), dict):
                self.point_grades_enabled = point_grades_enabled(units)
            # Saved by 0.12.5-beta.6 or older: the two timetable weeks were
            # stored here as well as under "timetable". Dropped (and the
            # smaller file written after the next cycle).
            for label in _TIMETABLE_WEEK_LABELS:
                if self._last_good.pop(label, None) is not None:
                    self._state_dirty = True
        if isinstance(weeks := source.get("timetable"), dict):
            self._timetable_cache = weeks
        # Saved by 0.12.5-beta.10 or older: "Users/<the account's numeric
        # id>" - named after the field instead (diagnostics show the source).
        self._kindergarten_source = _kindergarten_source_label(
            self._kindergarten_source, self._last_good.get("Me")
        )
        self._restore_throttles(stored.get("throttles"), trust_until)
        if self._message_window_grew:
            self._reseed_messages_quietly()

        # What was just read is what the files hold: nothing to write until
        # it changes (or STATE_SAVE_MAX_INTERVAL passes).
        self._saved_view = copy.deepcopy(self._tracked_view())
        self._state_saved_at = self.last_success_at
        if self._state_dirty:
            self._payloads_saved_at = None
        elif payload_stored is not None:
            self._payloads_saved_at = payloads_saved_at
        else:
            self._payloads_saved_at = self.last_success_at
        if self._held_events:
            # Already in the file: no write until they are fired.
            self._async_fire_held_when_started(save=False)

    def _reseed_messages_quietly(self) -> None:
        """"Messages to fetch per mailbox" was raised: the next lists reach
        further back, and the older messages in them were seen ids never
        held - announcing them would send one "new message" per message.
        The first lists after the change are recorded silently instead, as
        on install (a message that really arrives during that one refresh
        is recorded with them)."""
        self._message_window_grew = False
        if self._change_tracker.is_seeded:
            self._unseeded_kinds.add("messages")
        for box in _EVENT_MAILBOXES:
            self._known_items[f"{box}_messages"] = None

    async def _async_load(self, store: Store[dict[str, Any]]) -> dict[str, Any] | None:
        try:
            stored = await store.async_load()
        except Exception:  # noqa: BLE001 - a corrupt file must not block setup
            _LOGGER.warning("Could not read the saved Librus state - starting fresh", exc_info=True)
            return None
        return stored if isinstance(stored, dict) else None

    def _restore_session(self, session: Any) -> None:
        """Re-import the session cookies saved after the last login or token
        refresh when they are newer than the ones in the config entry (which
        is rewritten only when the set of cookies changes - see
        remember_session)."""
        if not isinstance(session, dict) or not isinstance(session.get("cookies"), list):
            return
        try:
            logged_in_at = float(session.get("logged_in_at") or 0)
            entry_logged_in_at = float(
                (self.config_entry.data if self.config_entry else {}).get(
                    CONF_SESSION_LOGGED_IN_AT
                )
                or 0
            )
        except (TypeError, ValueError):
            return
        self._session_state = session
        if logged_in_at >= entry_logged_in_at:
            self._client.import_session(
                LibrusSessionData(cookies=session["cookies"], logged_in_at=logged_in_at)
            )

    def remember_session(self, session_data: LibrusSessionData) -> None:
        """The client logged in or refreshed its token: keep the cookies in
        the tracked state (written soon), and in the config entry only when
        the set of cookies changed - their names, domains and paths, and the
        long-lived DeviceCookie's value (the cookie that keeps Librus from
        asking for a captcha; the entry keeps it even if the state file is
        lost). A token refresh every ~2 h used to rewrite core.config_entries
        each time."""
        self._session_state = {
            "cookies": list(session_data.cookies),
            "logged_in_at": session_data.logged_in_at,
        }
        entry = self.config_entry
        if entry is None:
            return
        if _cookie_identity(entry.data.get(CONF_COOKIES)) != _cookie_identity(
            session_data.cookies
        ):
            self.hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_COOKIES: session_data.cookies,
                    CONF_SESSION_LOGGED_IN_AT: session_data.logged_in_at,
                },
            )
        self._schedule_tracked_save()

    def _restore_kindergarten(self, saved: Any) -> None:
        """The kindergarten child's LID, group and how it was found - kept so
        a restart doesn't run the discovery (several requests) again."""
        if not isinstance(saved, dict) or not isinstance(lid := saved.get("lid"), str):
            return
        self._kindergarten_lid = lid
        group = saved.get("group_id")
        self._kindergarten_group_id = group if isinstance(group, str) and group else None
        source = saved.get("source")
        self._kindergarten_source = source if isinstance(source, str) else None
        # Saved since 0.12.5: when it was found and since when it has had no
        # lessons. A LID saved without the date counts from today.
        found = saved.get("found_on")
        try:
            self._kindergarten_found_on = (
                date.fromisoformat(found) if isinstance(found, str) else dt_util.now().date()
            )
        except ValueError:
            self._kindergarten_found_on = dt_util.now().date()
        def when(key: str) -> datetime | None:
            value = saved.get(key)
            return dt_util.parse_datetime(value) if isinstance(value, str) else None

        self._kindergarten_empty_since = when("empty_since")
        # Not in saves of 0.12.5-beta.10 or older (None then).
        self._kindergarten_refused_since = when("refused_since")
        self._kindergarten_confirmed_at = when("confirmed_at")

    def _restore_throttles(self, saved: Any, trust_until: datetime | None = None) -> None:
        """When each throttled request was last made, with what it brought
        (the lucky number, mailbox lists, the archive), and the reference
        lookups from the saved responses - so the first cycle after a
        restart asks only for what is due, like any other cycle.

        `trust_until` is when the saved responses were written, when that
        file may lack a change (see async_restore_state); None: every fetch
        time is trusted (the file holds every change, or the times were in
        the same file). A fetch time after it - or any, when that time is
        unknown - belongs to a response the file doesn't hold, so it is
        dropped and that request made again; the mailbox lists, the lucky
        number and the archive are saved with their own times and stay
        trusted."""
        if not isinstance(saved, dict):
            return

        def when(value: Any) -> datetime | None:
            return dt_util.parse_datetime(value) if isinstance(value, str) else None

        def times(value: Any) -> dict[str, datetime]:
            if not isinstance(value, dict):
                return {}
            return {str(k): t for k, v in value.items() if (t := when(v)) is not None}

        def trusted(moment: datetime | None) -> bool:
            return moment is not None and (trust_until is None or moment <= trust_until)

        self._fetched_at.update(
            {k: t for k, t in times(saved.get("fetched_at")).items() if trusted(t)}
        )
        lucky = saved.get("lucky_number")
        if isinstance(lucky, dict) and isinstance(lucky.get("number"), int):
            self._cached_lucky_number = LuckyNumberData(day=lucky.get("day"), number=lucky["number"])
            self._lucky_number_fetched_at = when(saved.get("lucky_number_fetched_at"))
        if isinstance(missing := saved.get("missing_mailboxes"), list):
            self.missing_mailboxes = {str(box) for box in missing}
            self._mailbox_probed_at = times(saved.get("mailbox_probed_at"))
        # Lists saved with another "Messages to fetch per mailbox" (state from
        # before the option: always 10) are dropped, so a changed option shows
        # on the first refresh instead of up to a day later.
        saved_limit = saved.get("mailbox_limit", DEFAULT_MESSAGES_COUNT)
        same_limit = saved_limit == self.messages_limit
        # A larger window brings older messages into the lists for the first
        # time: they are not new (see _reseed_messages_quietly).
        self._message_window_grew = (
            isinstance(saved_limit, int) and self.messages_limit > saved_limit
        )
        if same_limit and isinstance(archive := saved.get("archive"), list):
            self._archived_messages = _messages_from_saved(archive)
            self._archive_fetched_at = when(saved.get("archive_fetched_at"))
        if same_limit and isinstance(lists := saved.get("mailbox_lists"), dict):
            counts = saved.get("mailbox_counts") or {}
            fetched = times(saved.get("mailbox_fetched_at"))
            for box, items in lists.items():
                if isinstance(items, list) and box in fetched:
                    self._mailbox_lists[box] = _messages_from_saved(items)
                    self._mailbox_counts[box] = counts.get(box)
                    self._mailbox_fetched_at[box] = fetched[box]
        self._receipts_fetched_at = times(saved.get("receipts_fetched_at"))
        reference_at = when(saved.get("reference_data_fetched_at"))
        if reference_at is not None and all(
            label in self._last_good for label in _RESTORABLE_REFERENCE_LABELS
        ):
            # The lookups from their saved responses; refetched once the
            # day is over, as without a restart - or in the first cycle when
            # the saved responses are older than that fetch.
            self._apply_reference_payloads(
                {
                    label: self._last_good[label]
                    for label in REFERENCE_DATA_ENDPOINT_LABELS
                    if label in self._last_good
                }
            )
            if self._kindergarten_lid is not None:
                self._apply_kindergarten_payloads(
                    self._last_good.get("Kindergarten/ActivityTypes") or {},
                    self._last_good.get("Kindergarten/Classrooms") or {},
                    self._last_good.get("Kindergarten/Group") or {},
                    self._last_good.get("Teachers") or {},
                )
            if trusted(reference_at):
                self._reference_data_fetched_at = reference_at

    async def async_close_state(self) -> None:
        """The entry is unloading: write the state one last time and stop
        scheduling writes. A to-do tick or a calendar fetch still finishing
        after this could otherwise schedule a delayed write of this old
        coordinator's state over the file the reloaded entry is already
        using. A failed write (a full disk) is logged, not raised - it must
        not fail the unload.

        Also stops what would outlive the entry: on-demand timetable weeks
        still being fetched (cancelled before the client's session is
        closed - they'd fail with "Session is closed" otherwise) and the
        school-day clock's timer."""
        self._closed = True
        await self._async_cancel_week_fetches()
        if self.school_day_clock is not None:
            self.school_day_clock.async_stop()
            self.school_day_clock = None
        for store, build in (
            (self._state_store, self._tracked_to_save),
            (self._payload_store, self._payloads_to_save),
        ):
            try:
                await store.async_save(build())
            except Exception:  # noqa: BLE001 - see the docstring
                _LOGGER.warning("Could not save the Librus state on unload", exc_info=True)

    def _maybe_schedule_save(self) -> None:
        """Schedule delayed writes of the saved state after a successful
        cycle - each part only when something in it changed:

        - the tracked state (small) when `_tracked_view` differs from what
          was last handed to the store, or the last write is
          STATE_SAVE_MAX_INTERVAL old (so `last_success_at` and the
          throttle timestamps stay fresh);
        - the payloads (every last good response, the big part) when one of
          them changed, at most every _PAYLOADS_SAVE_INTERVAL - they are only
          the fallback while Librus is down, and writing the whole file
          after every changed response was most of what this integration
          wrote to disk. The write is handed to the store as a delayed one,
          so Home Assistant stopping writes it too (the store's final
          write): entries aren't unloaded on a stop, and the tracked state's
          newer fetch times next to older saved responses made those
          responses pass as fresh after a restart."""
        if self._closed:
            return
        now = dt_util.utcnow()
        if (
            self._saved_view is None
            or self._state_saved_at is None
            or now - self._state_saved_at >= STATE_SAVE_MAX_INTERVAL
            or self._tracked_view() != self._saved_view
        ):
            self._schedule_tracked_save()
        if self._state_dirty:
            self._schedule_payload_save()

    def _schedule_save(self) -> None:
        """Something outside a poll changed the tracked state (a to-do tick,
        a session refresh): write it soon."""
        self._schedule_tracked_save()

    def _schedule_tracked_save(self) -> None:
        """Hand the tracked state to its store's delayed write. The write
        calls `_tracked_to_save` when it happens, so a change made after this
        is written too (and compares as changed next cycle - a harmless
        extra write at worst). Nothing after unload (async_close_state)."""
        if self._closed:
            return
        self._saved_view = copy.deepcopy(self._tracked_view())
        self._state_saved_at = dt_util.utcnow()
        self._state_store.async_delay_save(self._tracked_to_save, STATE_SAVE_DELAY)

    def _schedule_payload_save(self) -> None:
        """Hand the payloads to their store's delayed write - once: while one
        is pending, the responses changed since are written with it (the
        store builds the data when it writes). Due _PAYLOADS_SAVE_INTERVAL
        after the last write (STATE_SAVE_DELAY when there was none)."""
        if self._closed or self._payload_save_pending:
            return
        delay = float(STATE_SAVE_DELAY)
        if self._payloads_saved_at is not None:
            due = self._payloads_saved_at + _PAYLOADS_SAVE_INTERVAL - dt_util.utcnow()
            delay = max(delay, due.total_seconds())
        self._payload_save_pending = True
        self._payload_store.async_delay_save(self._write_payloads, delay)

    def _write_payloads(self) -> dict[str, Any]:
        """The store writes the payloads (the delay passed, or Home Assistant
        is stopping)."""
        self._payload_save_pending = False
        self._state_dirty = False
        self._payloads_saved_at = dt_util.utcnow()
        return self._payloads_to_save()

    def _tracked_view(self) -> tuple[Any, ...]:
        """What decides whether the tracked state needs writing - compared
        with `==` against a copy taken at the last write. Live references
        (no copying, no JSON) - a JSON dump of the whole tracked state every
        cycle was the old check. The seen ids count as `_seen_version`;
        throttle timestamps are left out on purpose (they move every hour
        and only need the periodic write)."""
        return (
            self._seen_version,
            self._unseeded_kinds,
            self._known_agenda,
            self._known_justifications,
            self._known_library,
            self._known_items,
            self._known_grades,
            self._known_grades_year,
            self._grade_edits,
            self._first_seen,
            self._known_homework_assignment_ids,
            self._achievement_dates,
            self._achievement_year,
            self._legacy_achievements,
            self._achievement_seed_pending,
            self.read_receipts,
            self.homework_done_ever,
            self._known_forecast,
            self._known_forecast_basis,
            self._known_forecast_settings,
            self.student_number_from_librus,
            self._session_state,
            (
                self._kindergarten_lid,
                self._kindergarten_group_id,
                self._kindergarten_source,
                self._kindergarten_found_on,
                self._kindergarten_empty_since,
                self._kindergarten_refused_since,
                self._kindergarten_confirmed_at,
            ),
            self.average_digests,
            self._reference_data_fetched_at,
            self._cached_lucky_number,
            self.missing_mailboxes,
            self._archived_messages,
            # Written promptly (not with the periodic write): a restart
            # compares it with the payloads file's `saved_at`.
            self._payloads_changed_at,
            # Saved next to the ids they announce (see async_fire_event).
            self._held_events,
        )

    def _payloads_changed(self) -> None:
        """A stored response or polled week really changed: the payloads
        file needs writing, the next poll rebuilds the data, and the change
        is dated (`_payloads_changed_at`, see async_restore_state)."""
        self._state_dirty = True
        self._input_version += 1
        self._payloads_changed_at = dt_util.utcnow()

    def _remember_payload(self, label: str, payload: Any) -> None:
        """Keep a section's last good response; a different one than before
        means the saved payloads need writing."""
        if self._last_good.get(label) != payload:
            self._payloads_changed()
        self._last_good[label] = payload

    def _tracked_to_save(self) -> dict[str, Any]:
        changed = self._payloads_changed_at
        return {
            **self._tracked_state(),
            "throttles": self._throttles_to_save(),
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "payloads_changed_at": changed.isoformat() if changed else None,
        }

    def _payloads_to_save(self) -> dict[str, Any]:
        """The responses, with when they were taken (see async_restore_state
        - a fetch time after it isn't trusted)."""
        return {
            "payloads": self._last_good,
            "timetable": self._timetable_cache,
            "saved_at": dt_util.utcnow().isoformat(),
        }

    def _throttles_to_save(self) -> dict[str, Any]:
        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        def isos(values: dict[str, datetime]) -> dict[str, str]:
            return {key: value.isoformat() for key, value in values.items()}

        lucky = self._cached_lucky_number
        return {
            "reference_data_fetched_at": iso(self._reference_data_fetched_at),
            "fetched_at": isos(self._fetched_at),
            "lucky_number": {"day": lucky.day, "number": lucky.number} if lucky else None,
            "lucky_number_fetched_at": iso(self._lucky_number_fetched_at),
            "missing_mailboxes": sorted(self.missing_mailboxes),
            "mailbox_probed_at": isos(self._mailbox_probed_at),
            "archive": [dataclasses.asdict(m) for m in self._archived_messages],
            "archive_fetched_at": iso(self._archive_fetched_at),
            "mailbox_lists": {
                box: [dataclasses.asdict(m) for m in items]
                for box, items in self._mailbox_lists.items()
            },
            "mailbox_counts": dict(self._mailbox_counts),
            "mailbox_fetched_at": isos(self._mailbox_fetched_at),
            "mailbox_limit": self.messages_limit,
            "receipts_fetched_at": isos(self._receipts_fetched_at),
        }

    def _tracked_state(self) -> dict[str, Any]:
        """Everything saved except the stored responses, the throttles and
        `last_success_at`."""
        tracker = self._change_tracker
        return {
            "seen": tracker.seen.to_dict() if tracker.is_seeded else None,
            "unseeded_kinds": sorted(self._unseeded_kinds),
            "agenda": self._known_agenda,
            "justifications": self._known_justifications,
            "library": self._known_library,
            "known_items": {
                kind: sorted(ids, key=str) if ids is not None else None
                for kind, ids in self._known_items.items()
            },
            "grades": self._known_grades,
            "grades_year": self._known_grades_year,
            "grade_edits": self._grade_edits,
            "first_seen": self._first_seen,
            "homework_assignment_ids": (
                sorted(self._known_homework_assignment_ids, key=str)
                if self._known_homework_assignment_ids is not None
                else None
            ),
            "achievement_dates": self._achievement_dates,
            "achievement_year": self._achievement_year,
            # Legacy keys not merged yet (read back by async_restore_state).
            "achievements": list(self._legacy_achievements) or None,
            "achievement_seed_pending": self._achievement_seed_pending,
            "read_receipts": self.read_receipts,
            "homework_done_ever": sorted(self.homework_done_ever),
            "forecast": (
                {
                    "basis": self._known_forecast_basis,
                    "settings": self._known_forecast_settings,
                    "values": {str(k): v for k, v in self._known_forecast.items()},
                }
                if self._known_forecast is not None
                else None
            ),
            "student_number": self.student_number_from_librus,
            "session": self._session_state,
            "kindergarten": (
                {
                    "lid": self._kindergarten_lid,
                    "group_id": self._kindergarten_group_id,
                    "source": self._kindergarten_source,
                    "found_on": (
                        self._kindergarten_found_on.isoformat()
                        if self._kindergarten_found_on
                        else None
                    ),
                    "empty_since": (
                        self._kindergarten_empty_since.isoformat()
                        if self._kindergarten_empty_since
                        else None
                    ),
                    "refused_since": (
                        self._kindergarten_refused_since.isoformat()
                        if self._kindergarten_refused_since
                        else None
                    ),
                    "confirmed_at": (
                        self._kindergarten_confirmed_at.isoformat()
                        if self._kindergarten_confirmed_at
                        else None
                    ),
                }
                if self._kindergarten_lid is not None
                else None
            ),
            "average_digests": self.average_digests,
            # Found before Home Assistant had started, not fired yet - in the
            # same write as the ids they announce (see async_fire_event).
            "held_events": [
                {"event_type": event_type, "data": event_data}
                for event_type, event_data in self._held_events
            ],
        }

    def set_average_digest(self, statistic_id: str, digest: str | None) -> None:
        """The grade-average statistics digest of one series (see
        average_history.py) - saved, so a restart doesn't rewrite a whole
        school year of rows the recorder already has."""
        if digest is None:
            self.average_digests.pop(statistic_id, None)
        else:
            self.average_digests[statistic_id] = digest

    @callback
    def async_start_midnight_tick(self) -> CALLBACK_TYPE:
        """One tick a few seconds after local midnight that asks every entity
        to look again (`async_update_listeners`) - "days until", today/
        tomorrow and the streaks roll over at midnight, not with the next
        poll (which smart polling or quiet hours can put hours later).
        Returns the unsubscribe callback."""

        @callback
        def _tick(_now: datetime) -> None:
            if self.data is not None:
                self.async_update_listeners()

        return async_track_time_change(self.hass, _tick, hour=0, minute=0, second=5)

    @property
    def status(self) -> str:
        """Overall health for the Status sensor: `error` while the entities
        are unavailable, `stale` while Librus fails and the last data is
        shown, `degraded` when some section failed this cycle and its last
        good copy is shown, `ok` otherwise."""
        if not self.last_update_success:
            return STATUS_ERROR
        if self.data_source != "live":
            return STATUS_STALE
        if self.fallback_sections:
            return STATUS_DEGRADED
        return STATUS_OK

    @property
    def memo_owner(self) -> str | None:
        """Owner key for the shared calculation caches (forecast.DataMemo):
        the config entry id - not the coordinator itself, which the cache
        would then keep alive after an unload."""
        return self.config_entry.entry_id if self.config_entry is not None else None

    @property
    def client(self) -> LibrusApiClient:
        """Expose the client so calendar entities can fetch arbitrary weeks
        on demand (dashboards can ask CalendarEntity.async_get_events for
        ranges outside this coordinator's current+next-week cache)."""
        return self._client

    @property
    def is_kindergarten(self) -> bool:
        """Whether this account's timetable comes from the kindergarten API."""
        return self._kindergarten_lid is not None

    @property
    def kindergarten_diagnostics(self) -> dict[str, Any]:
        """Kindergarten discovery state for `diagnostics.py` - no LIDs."""
        return {
            "detected": self._kindergarten_lid is not None,
            "source": self._kindergarten_source,
            "group_known": self._kindergarten_group_id is not None,
            "timetable_forbidden": self._timetable_forbidden,
            "empty_since": (
                self._kindergarten_empty_since.isoformat()
                if self._kindergarten_empty_since
                else None
            ),
            "refused_since": (
                self._kindergarten_refused_since.isoformat()
                if self._kindergarten_refused_since
                else None
            ),
            "next_discovery": (
                self._kindergarten_next_discovery.isoformat()
                if self._kindergarten_next_discovery
                else None
            ),
            # Week start -> entries by type (field shapes, no names or ids).
            "entries_by_week": dict(sorted(self._kindergarten_entry_summary.items())),
        }

    @property
    def reference_data_fetched_at(self) -> datetime | None:
        """When `_async_refresh_reference_data` last completed (`None` if
        never yet, e.g. right after setup). Public for `diagnostics.py` -
        reference data (subjects/teachers/school/class/...) is only
        refreshed at most once every 24h, so this tells a diagnostics
        reader whether it's looking at genuinely fresh data or something
        cached from up to a day ago."""
        return self._reference_data_fetched_at

    @property
    def degraded_endpoints(self) -> dict[str, datetime]:
        """Snapshot of `_optional_endpoint_first_failure` - label -> the
        timestamp it started failing (cleared on recovery). Public so
        `diagnostics.py` can surface it: for an account where several
        endpoints are degrading (a confirmed-403 module-unavailable case,
        or a genuinely flaky one), this is the single most direct answer
        to "what's actually going on" - a `{}` here means every degradable
        endpoint succeeded on the last cycle. A copy, not the live dict,
        so a diagnostics consumer can't accidentally mutate coordinator
        state.

        Covers all four groups that can degrade to empty instead of
        failing the whole cycle: OPTIONAL_ENDPOINT_LABELS (tier 2 of the
        core fetch), CORE_ENDPOINT_LABELS (tier 1), REFERENCE_DATA_
        ENDPOINT_LABELS, and MISC_DEGRADABLE_ENDPOINT_LABELS (Timetable/
        LuckyNumbers/Messages/Messages-Secondary, each guarding its own
        call outside any shared gather). BUG FIX (live feedback, issue
        #5's account): the last three groups were NOT covered when this
        property was first added - only OPTIONAL_ENDPOINT_LABELS/
        CORE_ENDPOINT_LABELS were, which made the very diagnostics dump
        built to debug that account's degraded state genuinely
        incomplete (it couldn't explain why Class was unknown while
        School wasn't, since reference-data failures were silently
        DEBUG-logged only). Should have covered every degrade path from
        the start rather than needing a second round to notice the gap."""
        return dict(self._optional_endpoint_first_failure)

    async def _fetch_timetable_or_unpublished(
        self, week_start: date, *, track: bool = True
    ) -> dict[str, Any]:
        """Fetch one week's raw `Timetable` payload, treating a CONFIRMED
        403 as "this class's timetable isn't published yet" (issue #4,
        reported live) rather than a session problem - Synergia's own web
        UI shows an explicit "Plan lekcji klasy ... nie został jeszcze
        opublikowany" message for this exact case, and a fresh re-login
        can never fix it (the login itself succeeds fine, as reported). A
        genuine 401 still means the session actually died and is left to
        propagate, so the normal forced-relogin-and-retry-once recovery
        (see `_async_update_data` / `async_fetch_timetable_week`) still
        runs for that case.

        BUG FIX (live feedback, issue #5's account): this predates
        `degraded_endpoints`/the repair-issue tracking and never fed it -
        a persistently-403ing Timetable was invisible in diagnostics even
        though the calendar was correctly showing empty. Now tracked
        under the "Timetable" label, same as every other degrade path.
        Called from both TIER 1 (this week/next week) and the on-demand
        `async_fetch_timetable_week` path - both count as the same
        endpoint for tracking purposes.

        Kindergarten accounts (issue #5 / PR #8): once the child's LID is
        known, the week comes from the kindergarten API instead - its
        `timetableEntries` payload is understood by `merge_timetables`
        directly, so callers don't branch on account type. Same 403 degrade,
        same "Timetable" label.

        `track=False` is for the on-demand weeks (a dashboard browsing
        another month, the Assist timetable tool): their answer says nothing
        about the polled weeks' health, so it leaves the degraded-endpoint
        tracking, the fallback sections and `_timetable_forbidden` (the
        kindergarten discovery trigger) alone - a far week the school hasn't
        published yet used to flag the whole timetable as degraded, and a
        published one cleared a real problem with the polled weeks. A
        transient failure is raised to the caller, which keeps its own copy
        (see `async_get_timetable_week`).

        A polled kindergarten week also records how it went
        (`_kindergarten_week_ok`): refused or failed weeks don't count as
        empty ones (see `_kindergarten_lid_stale`)."""
        kindergarten = self._kindergarten_lid is not None and track
        try:
            if self._kindergarten_lid is not None:
                payload = await self._client.async_get_kindergarten_timetable(
                    self._kindergarten_lid, week_start, week_start + timedelta(days=6)
                )
            else:
                payload = await self._client.async_get_timetable(week_start)
        except LibrusSessionExpiredError as err:
            if err.status_code == 403:
                if not track:
                    return {}
                self._note_optional_endpoint_failure("Timetable")
                if kindergarten:
                    self._kindergarten_week_ok[week_start] = False
                elif self._kindergarten_lid is None:
                    self._timetable_forbidden = True
                return {}
            raise
        except LibrusError:
            # A transient failure (timeout, 5xx, garbled response): the last
            # good copy of that week beats failing the whole cycle.
            cached = self._timetable_cache.get(week_start.isoformat()) if track else None
            if cached is None:
                raise
            _LOGGER.debug("Timetable %s fetch failed - using the saved copy", week_start)
            self._note_optional_endpoint_failure("Timetable")
            self.fallback_sections.add("Timetable")
            if kindergarten:
                self._kindergarten_week_ok[week_start] = False
            return cached
        if not track:
            return payload
        if kindergarten:
            self._kindergarten_week_ok[week_start] = True
            summaries = self._kindergarten_entry_summary
            summaries[week_start.isoformat()] = summarize_kindergarten_entries(
                payload.get("timetableEntries")
            )
            for stale in sorted(summaries)[:-2]:
                del summaries[stale]
        self._timetable_forbidden = False
        self._note_optional_endpoint_recovery("Timetable")
        self._remember_timetable_week(week_start, payload)
        return payload

    def _remember_timetable_week(self, week_start: date, payload: dict[str, Any]) -> None:
        """Keep the last good copy of the current and the next week (the two
        the coordinator polls; weeks a dashboard browses to are not kept)."""
        this_week = dt_util.now().date()
        this_week -= timedelta(days=this_week.weekday())
        if not this_week <= week_start <= this_week + timedelta(days=7):
            return
        key = week_start.isoformat()
        if self._timetable_cache.get(key) != payload:
            self._payloads_changed()
            if key in self._timetable_cache:
                # Something moved in a polled week: the year's plan changes
                # (Calendars/Substitutions) are asked again this cycle.
                self._timetable_changed_this_cycle = True
        self._timetable_cache[key] = payload
        for old in [k for k in self._timetable_cache if k < this_week.isoformat()]:
            # A past week dropped: written with the next save, not dated - a
            # file still holding it vouches for every fetch time all the same.
            del self._timetable_cache[old]
            self._state_dirty = True

    async def _async_maybe_discover_kindergarten(self, me_payload: dict[str, Any]) -> bool:
        """Try to find a kindergarten child's LID, returning True only when
        one was newly found (so the caller refetches this cycle's timetable).

        Gated on the standard `Timetables` having just 403'd - a regular
        student account never gets here. Also rate-limited to once per
        `_KINDERGARTEN_DISCOVERY_RETRY`, so a school whose ordinary timetable
        is simply unpublished (issue #4, also a 403) costs a handful of
        requests a day, not every cycle. Every probe is non-fatal: nothing
        here can raise into the update cycle or trigger reauth (the original
        PR #8 version re-raised a 403 from these auxiliary endpoints, which
        the coordinator would have treated as a dead session)."""
        if self._kindergarten_lid is not None or not self._timetable_forbidden:
            return False
        now = dt_util.utcnow()
        if self._kindergarten_next_discovery is not None and now < self._kindergarten_next_discovery:
            return False
        self._kindergarten_next_discovery = now + _KINDERGARTEN_DISCOVERY_RETRY
        dropped = self._kindergarten_dropped
        if not await self._async_discover_kindergarten(me_payload):
            _LOGGER.debug("Timetables is forbidden and no kindergarten timetable was found")
            return False
        if dropped is not None and dropped["lid"] == self._kindergarten_lid:
            # The LID just dropped, found again (a break: the past 30 days had
            # lessons). Not a new account: no INFO log, and the lookups stay
            # as they were - unless the ordinary ones were fetched since it
            # was dropped (they replaced the merged kindergarten ones).
            _LOGGER.debug(
                "The same kindergarten LID was found again (via %s)", self._kindergarten_source
            )
            if self._reference_data_fetched_at is None:
                self._reference_data_fetched_at = dropped["reference_at"]
            else:
                self._reference_data_fetched_at = None
            return True
        _LOGGER.info(
            "Kindergarten account detected - using the kindergarten timetable API (via %s)",
            self._kindergarten_source,
        )
        # Pick up activity names/classrooms/group in this same cycle rather
        # than up to 24h later.
        self._reference_data_fetched_at = None
        return True

    def _kindergarten_lid_stale(self, this_week: Any, next_week: Any, today: date) -> bool:
        """Whether the saved kindergarten LID should be dropped this cycle:

        - Librus has refused (403) or failed to give both polled weeks for
          _KINDERGARTEN_REFUSED_RESET (a LID that stopped working);
        - both weeks have answered without a lesson for
          _KINDERGARTEN_EMPTY_RESET (counted from the later of
          `_kindergarten_empty_since` and the last time the discovery found
          the same LID again) - long enough for a school break;
        - a new school year started since it was found.

        Keeps `_kindergarten_empty_since` / `_kindergarten_refused_since` up
        to date from this cycle's weeks (`_kindergarten_week_ok`)."""
        status = self._kindergarten_week_ok
        self._kindergarten_week_ok = {}
        if self._kindergarten_lid is None:
            return False
        now = dt_util.utcnow()
        week_start = _week_start(today)
        refused = all(
            status.get(week) is False for week in (week_start, week_start + timedelta(days=7))
        )
        if refused:
            # Says nothing about lessons: the empty clock neither starts nor
            # stops.
            if self._kindergarten_refused_since is None:
                self._kindergarten_refused_since = now
        else:
            self._kindergarten_refused_since = None
            if _has_lessons(this_week) or _has_lessons(next_week):
                self._kindergarten_empty_since = None
                self._kindergarten_confirmed_at = None
            elif self._kindergarten_empty_since is None:
                self._kindergarten_empty_since = now
        refused_since = self._kindergarten_refused_since
        empty_from = self._kindergarten_empty_since
        if empty_from is not None and self._kindergarten_confirmed_at is not None:
            empty_from = max(empty_from, self._kindergarten_confirmed_at)
        found_on = self._kindergarten_found_on
        return (
            (refused_since is not None and now - refused_since >= _KINDERGARTEN_REFUSED_RESET)
            or (empty_from is not None and now - empty_from >= _KINDERGARTEN_EMPTY_RESET)
            or (found_on is not None and _school_year(found_on) != _school_year(today))
        )

    def _forget_kindergarten(self) -> None:
        """Back to the ordinary Timetables: the next 403 there runs the
        discovery again right away (a new school year, a child who moved on
        to school, a LID whose timetable stopped working). What is dropped
        is remembered (`_kindergarten_dropped`), for the discovery finding
        the same LID again."""
        _LOGGER.info(
            "The kindergarten timetable has been refused for a day, had no "
            "lessons for three weeks, or a new school year started - asking "
            "the ordinary timetable again"
        )
        self._kindergarten_dropped = {
            "lid": self._kindergarten_lid,
            "empty_since": self._kindergarten_empty_since,
            "reference_at": self._reference_data_fetched_at,
        }
        self._kindergarten_lid = None
        self._kindergarten_group_id = None
        self._kindergarten_source = None
        self._kindergarten_found_on = None
        self._kindergarten_empty_since = None
        self._kindergarten_refused_since = None
        self._kindergarten_confirmed_at = None
        self._kindergarten_next_discovery = None
        self._kindergarten_entry_summary = {}
        # The ordinary lookups (the kindergarten ones were merged into them).
        self._reference_data_fetched_at = None

    async def _async_probe(self, coro: Any) -> dict[str, Any]:
        """Await one discovery request, degrading ANY Librus error to `{}`."""
        try:
            result = await coro
        except LibrusError as err:
            _LOGGER.debug("Kindergarten discovery probe failed: %s", err)
            return {}
        return result if isinstance(result, dict) else {}

    async def _async_discover_kindergarten(self, me_payload: dict[str, Any]) -> bool:
        """Collect candidate `LID-AUTH-USER-...` identifiers and keep the
        first one the kindergarten timetable endpoint returns entries for.

        A parent login can expose both the parent's and the child's LID, and
        the timetable endpoint is the decisive check between them (PR #8's
        finding, from Synergia's own web UI). Candidate sources, in order:
        `/Me`, `Auth/TokenInfo` (+ `Auth/UserInfo/<lid>`), and `Users/<id>`
        for the account's own numeric ids (`Me.Account.UserId` / `.Id` -
        the source is named after the field, never the id: diagnostics show
        it).

        The LID `_forget_kindergarten` just dropped, found again, keeps its
        empty clock running (`_kindergarten_confirmed_at` restarts the
        empty window, so a long break asks again at most every
        _KINDERGARTEN_EMPTY_RESET)."""
        candidates: dict[str, str] = {}  # lid -> where it came from

        def add(values: list[str], source: str) -> None:
            for value in values:
                candidates.setdefault(value, source)

        me = me_payload.get("Me") if isinstance(me_payload, dict) else None
        me = me if isinstance(me, dict) else {}
        add(collect_lid_user_identifiers(me.get("User")), "Me.User")
        add(collect_lid_user_identifiers(me), "Me")

        token_info = await self._async_probe(self._client.async_get_token_info())
        token_lid = extract_token_user_identifier(token_info)
        if token_lid:
            add([token_lid], "Auth/TokenInfo")
            user_info = await self._async_probe(self._client.async_get_user_info(token_lid))
            add(collect_lid_user_identifiers(user_info), "Auth/UserInfo")

        account = me.get("Account")
        account = account if isinstance(account, dict) else {}
        numeric_ids: dict[int, str] = {}  # id -> the Me.Account field (first wins)
        for field in ("UserId", "Id"):
            value = account.get(field)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                numeric_ids.setdefault(value, field)
        for numeric_id, field in numeric_ids.items():
            user_record = await self._async_probe(self._client.async_get_user(numeric_id))
            add(collect_lid_user_identifiers(user_record), f"Users/{field}")

        today = dt_util.now().date()
        for lid, source in list(candidates.items())[:_KINDERGARTEN_MAX_CANDIDATES]:
            payload = await self._async_probe(
                self._client.async_get_kindergarten_timetable(
                    lid, today - timedelta(days=30), today + timedelta(days=60)
                )
            )
            entries = payload.get("timetableEntries")
            if not isinstance(entries, list) or not entries:
                continue
            dropped = self._kindergarten_dropped
            self._kindergarten_dropped = None
            self._kindergarten_lid = lid
            self._kindergarten_source = source
            self._kindergarten_found_on = today
            self._kindergarten_refused_since = None
            if dropped is not None and dropped["lid"] == lid and dropped["empty_since"]:
                self._kindergarten_empty_since = dropped["empty_since"]
                self._kindergarten_confirmed_at = dt_util.utcnow()
            else:
                self._kindergarten_empty_since = None
                self._kindergarten_confirmed_at = None
            child = await self._async_probe(self._client.async_get_kindergartener(lid))
            child_data = child.get("data")
            group_id = child_data.get("groupIdentifier") if isinstance(child_data, dict) else None
            self._kindergarten_group_id = group_id if isinstance(group_id, str) and group_id else None
            return True
        self._kindergarten_source = f"not_found ({len(candidates)} candidates)"
        return False

    async def async_fetch_timetable_week(self, week_start: date, *, track: bool = True) -> Any:
        """Fetch one week's raw `Timetable` payload on demand, for
        `LibrusTimetableCalendar.async_get_events` serving a date range
        outside the current+next-week window this coordinator normally
        caches (e.g. a dashboard card asking for "this ISO week" while
        today is a Sunday, whose Monday has already rolled out of that
        window).

        BUG FIX (2026-09-06, found live): this on-demand path used to call
        `self.client.async_get_timetable(week_start)` directly, with none
        of `_async_update_data`'s forced-relogin-and-retry-once recovery
        for a mid-cycle session expiry. When the real Librus session died
        between the coordinator's own last successful poll and a
        dashboard's calendar REST request, the raw `LibrusSessionExpiredError`
        propagated straight out of `CalendarEntity.async_get_events` and
        crashed the whole `/api/calendars/<entity>` request with an
        unhandled 500 - confirmed live via `ha_config_get_calendar_events`
        returning exactly that 500 for a past-week range, traced to this
        exact exception in the error log. Same one-retry-only recovery as
        `_async_update_data`, just reusable outside the normal poll cycle.

        `track=False` for an on-demand week (see `_fetch_timetable_or_
        unpublished`); callers outside the coordinator use
        `async_get_timetable_week`, which adds the shared cache.
        """
        assert self.config_entry is not None
        seen = self._login_count
        try:
            return await self._fetch_timetable_or_unpublished(week_start, track=track)
        except LibrusSessionExpiredError:
            if (
                not track
                and self._login_count == seen
                and not self._login_lock.locked()
                and self._recent_forced_login()
            ):
                # An on-demand week (a dashboard paging months) right after
                # a forced login that didn't help: not another full password
                # login for it - the caller shows the last copy meanwhile.
                # Not while a login is still running: two weeks fetched at
                # once are both rejected by the same expired session, and the
                # second must wait for the first one's login and retry, not
                # give up (found live 2026-11-14 - one of two weeks failed).
                raise
            await self._async_relogin(seen)
            result = await self._fetch_timetable_or_unpublished(week_start, track=track)
            self._token_session_unproven = False
            return result

    @property
    def session_renewals(self) -> dict[str, Any]:
        """How sessions Librus rejected were renewed since Home Assistant
        started - for the diagnostics."""

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value is not None else None

        return {
            "token_refreshes": self._token_renewals,
            "messages_bootstraps": self._messages_bootstraps,
            "messages_retries": self._messages_retries,
            "password_logins": self._password_logins,
            "last_token_refresh": iso(self._last_token_renewal_at),
            "last_password_login": iso(self._last_password_login_at),
        }

    def _recent_forced_login(self) -> bool:
        last = self._last_forced_login_at
        return last is not None and dt_util.utcnow() - last < _ON_DEMAND_RELOGIN_GAP

    def polled_timetable_week(self, week_start: date) -> dict[date, list[LessonData]] | None:
        """This week's or next week's lessons from the coordinator's own
        timetable (fetched on every refresh), or None when `week_start` is
        another week or the data doesn't hold it - e.g. on a Monday before
        the first refresh of the new week, when the data still covers last
        week and this one."""
        data = self.data
        if data is None:
            return None
        this_week = _week_start(dt_util.now().date())
        if week_start not in (this_week, this_week + timedelta(days=7)):
            return None
        week_end = week_start + timedelta(days=7)
        days = {day: lessons for day, lessons in data.timetable.items() if week_start <= day < week_end}
        return days or None

    async def async_get_timetable_weeks(
        self, week_starts: list[date], *, fetch_weeks: int = ON_DEMAND_WEEKS
    ) -> dict[date, list[LessonData]]:
        """Lessons of several weeks merged (a month view, a few days for
        Assist): the polled weeks from the data, the others from the
        on-demand cache, the missing ones fetched together - at most
        _WEEK_FETCH_CONCURRENCY at a time (`_week_fetch_limit`). Weeks
        further than `fetch_weeks` from this one are only read from the
        cache (see `async_get_timetable_week`)."""
        weeks = await asyncio.gather(
            *(
                self.async_get_timetable_week(week, fetch_weeks=fetch_weeks)
                for week in dict.fromkeys(week_starts)
            )
        )
        merged: dict[date, list[LessonData]] = {}
        for week in weeks:
            merged.update(week)
        return merged

    async def async_get_timetable_week(
        self, week_start: date, *, fetch_weeks: int = ON_DEMAND_WEEKS
    ) -> dict[date, list[LessonData]]:
        """One week's lessons for the timetable calendar and the Assist
        timetable tool. Never raises a Librus error: a week that can't be
        fetched is its last copy (however old), or no lessons.

        Weeks outside the polled two are kept in `_week_cache` - for
        _WEEK_CACHE_NEAR_TTL when the week is within _WEEK_CACHE_NEAR of
        today (a substitution there still matters), for _WEEK_CACHE_FAR_TTL
        further away - and shared by every caller (the calendar and Assist
        used to keep separate copies). Two requests for the same week at
        once share one fetch (`_week_fetches`): a dashboard opening a month
        view and a card asking for the same weeks no longer fetched them
        twice.

        Not fetched at all (the last copy, or no lessons): a week further
        than `fetch_weeks` (default ON_DEMAND_WEEKS) from the current one -
        `count_lessons` passes COUNT_FETCH_WEEKS: further weeks it counts
        from the standing plan instead of a request each -, a week whose
        fetch failed
        less than _WEEK_FAILURE_BACKOFF ago, any week while the polls are
        backing off after failures (Librus is down), and anything once the
        entry is unloading. The fetch runs as the config entry's background
        task, cancelled on unload."""
        polled = self.polled_timetable_week(week_start)
        if polled is not None:
            return polled
        now = dt_util.utcnow()
        cached = self._week_cache.get(week_start)
        if cached is not None and now - cached[1] < self._week_ttl(week_start):
            return cached[0]
        last_copy = cached[0] if cached is not None else {}
        this_week = _week_start(dt_util.now().date())
        failed_at = self._week_failed_at.get(week_start)
        if (
            self._closed
            or abs(week_start - this_week) > timedelta(weeks=min(fetch_weeks, ON_DEMAND_WEEKS))
            or (failed_at is not None and now - failed_at < _WEEK_FAILURE_BACKOFF)
            or self._in_outage_backoff()
        ):
            return last_copy
        task = self._week_fetches.get(week_start)
        # A finished task can still be listed: an eagerly started fetch ends
        # before its done-callback (which drops it) gets a turn of the loop,
        # and awaiting a finished task never yields - so a later request
        # would get the old answer instead of fetching again.
        if task is None or task.done():
            assert self.config_entry is not None
            task = self.config_entry.async_create_background_task(
                self.hass,
                self._async_fetch_cached_week(week_start),
                f"{DOMAIN} timetable {week_start}",
            )
            self._week_fetches[week_start] = task
            # Dropped once done (a done-callback, so an eagerly finished task
            # is dropped too) - the next request after it reads the cache.
            # Only this task: a newer fetch may already have replaced it.
            task.add_done_callback(
                lambda done: self._week_fetches.pop(week_start, None)
                if self._week_fetches.get(week_start) is done
                else None
            )
        # Shielded: one caller giving up (a closed dashboard) must not cancel
        # the fetch another caller is waiting for.
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            # The shared fetch was cancelled (the entry unloading), not this
            # caller: no lessons rather than a failed calendar request.
            return last_copy

    async def _async_fetch_cached_week(self, week_start: date) -> dict[date, list[LessonData]]:
        cached = self._week_cache.get(week_start)
        try:
            async with self._week_fetch_limit:
                payload = await self.async_fetch_timetable_week(week_start, track=False)
        except (LibrusError, RuntimeError) as err:
            # The forced relogin inside async_fetch_timetable_week failed
            # too (or the session was closed under it - an unload) - a
            # day-old copy beats an empty week, an empty week beats failing
            # a whole calendar request (a dashboard's 500). Not asked again
            # for a while.
            self._week_failed_at[week_start] = dt_util.utcnow()
            _LOGGER.warning(
                "Failed to fetch the timetable for the week starting %s (%s) - %s",
                week_start,
                err,
                "showing the last copy" if cached is not None else "no lessons shown",
            )
            return cached[0] if cached is not None else {}
        merged = merge_timetables(payload)
        if self.extra_activity_kinds:
            async with self._week_fetch_limit:
                extra = await self._async_fetch_extra_week(week_start)
            if extra is not None:
                self._extra_week_cache[week_start] = (extra, dt_util.utcnow())
        self._week_cache[week_start] = (merged, dt_util.utcnow())
        self._week_failed_at.pop(week_start, None)
        self._prune_week_cache()
        return merged

    async def _async_cancel_week_fetches(self) -> None:
        """Cancel the on-demand week fetches in flight (unload) and wait for
        them to finish."""
        tasks = [task for task in self._week_fetches.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._week_fetches.clear()

    @staticmethod
    def _week_ttl(week_start: date) -> timedelta:
        this_week = _week_start(dt_util.now().date())
        if abs(week_start - this_week) <= _WEEK_CACHE_NEAR:
            return _WEEK_CACHE_NEAR_TTL
        return _WEEK_CACHE_FAR_TTL

    def _prune_week_cache(self) -> None:
        """A dashboard paging through months would otherwise keep every week
        it ever looked at. Past its TTL an entry is only a fallback for a
        failed refetch; that fallback is kept for weeks within
        _WEEK_CACHE_KEEP of the current one, and nothing fetched longer ago
        than that is kept at all."""
        now = dt_util.utcnow()
        this_week = _week_start(dt_util.now().date())
        for week_start, (_lessons, fetched_at) in list(self._week_cache.items()):
            age = now - fetched_at
            far = abs(week_start - this_week) > _WEEK_CACHE_KEEP
            if age > _WEEK_CACHE_KEEP or (far and age >= self._week_ttl(week_start)):
                del self._week_cache[week_start]
        for week_start, failed_at in list(self._week_failed_at.items()):
            if now - failed_at >= _WEEK_FAILURE_BACKOFF:
                del self._week_failed_at[week_start]
        for week_start in [w for w in self._extra_week_cache if w not in self._week_cache]:
            del self._extra_week_cache[week_start]

    async def _async_relogin(self, seen: int) -> None:
        """Force a fresh login after Librus rejected the session - one at a
        time. A dashboard asking for two timetable weeks while the poll runs
        used to log in two or three times at once; each login replaced the
        session the others had just made, so all of them failed again (seen
        live right after a restart).

        `seen` is `_login_count` as it was BEFORE the caller sent the
        rejected request. When it has changed since, another login (or token
        refresh) happened after that request went out - the rejection came
        from the old cookie and the retry can use the new session. When it
        hasn't, the current session itself was rejected and a new login is
        made, however young that session is (a time window here used to skip
        the relogin after a token refresh Librus then rejected anyway)."""
        assert self.config_entry is not None
        async with self._login_lock:
            if self._login_count != seen:
                return
            # The token first, the password only when that fails. Librus
            # drops a session after about 10 minutes without a request, so
            # with polls 20 minutes apart nearly every poll used to start
            # with a full password login (~70 a day). CONFIRMED live
            # 2026-11-14: after 11.5 idle minutes Me answered 401, and
            # /refreshToken (200, new oauth_token) brought the same session
            # back - Me answered again, no password needed.
            if not self._token_session_unproven and await self._client.async_refresh_session():
                self._token_renewals += 1
                self._last_token_renewal_at = dt_util.utcnow()
                self._token_session_unproven = True
            else:
                self._token_session_unproven = False
                await self._client.async_ensure_session_valid(
                    self.config_entry.data[CONF_PASSWORD], force=True
                )
                self._password_logins += 1
                self._last_password_login_at = dt_util.utcnow()
            # Stamped once the login is done: stamped before it, a request
            # rejected while the login was still running read "a forced
            # login just happened and didn't help" and gave up.
            self._last_forced_login_at = dt_util.utcnow()
            self._login_count += 1

    async def async_fetch_message(self, mailbox: str, message_id: str) -> Any:
        """Fetch one message's full body on demand, for `services.py`'s
        `get_message` service - deliberately outside the coordinator's
        normal poll cycle (see `LibrusApiClient.async_get_message`'s
        docstring for why: CONFIRMED live this marks the message read
        server-side, so it must only ever run on a user's own explicit
        action, never automatically).

        BUG FIX (live feedback, 2026-09-23, same session as the messages-
        polling fixes above): this used to only recover the MAIN Synergia
        session (`async_ensure_session_valid`) on a `LibrusSessionExpiredError`
        - correct for `async_fetch_timetable_week` (Timetable lives on that
        same main session), but `async_get_message` lives on the SEPARATE
        wiadomosci.librus.pl session instead, which this project has now
        confirmed dies independently and far more often. The retry used to
        reuse the same now-stale Wiadomości cookies and fail again, this
        time uncaught - surfacing as a real "couldn't load message" error
        to whoever just clicked a message in a card. Now also forces a
        fresh Wiadomości bootstrap before retrying, mirroring
        `_async_bootstrap_and_fetch_primary_messages`'s own recovery."""
        assert self.config_entry is not None
        seen = self._login_count
        try:
            payload = await self._client.async_get_message(mailbox, message_id)
        except LibrusSessionExpiredError:
            await self._async_relogin(seen)
            self._messages_bootstrapped = False
            self._messages_available = await self._client.async_bootstrap_messages()
            self._messages_bootstrapped = True
            payload = await self._client.async_get_message(mailbox, message_id)
        # Opening a message marks it read, so this mailbox's cached list now
        # shows it unread. The unread count falls too and would trigger a
        # refetch anyway, but not when another message arrived meanwhile -
        # drop the copy so the next cycle asks for the list again.
        self._forget_mailbox_list(mailbox)
        return payload

    async def _async_messages_read(self, request: Callable[[], Awaitable[_T]]) -> _T:
        """One side-effect-free Wiadomości read, with the same recovery as
        `async_fetch_message`: on a rejected session, one relogin + a fresh
        Wiadomości bootstrap, then one more try. Raises
        `LibrusMessageSendError` (`sent=False`) when the school has no
        messages module."""
        if not self._messages_bootstrapped:
            self._messages_available = await self._client.async_bootstrap_messages()
            self._messages_bootstrapped = True
        if self._messages_available is False:
            raise LibrusMessageSendError(
                "This account has no Wiadomości (messages module).", sent=False
            )
        seen = self._login_count
        try:
            return await request()
        except LibrusSessionExpiredError:
            await self._async_relogin(seen)
            self._messages_bootstrapped = False
            self._messages_available = await self._client.async_bootstrap_messages()
            self._messages_bootstrapped = True
            return await request()

    async def async_message_recipients(self, *, force: bool = False) -> list[MessageRecipientData]:
        """Who a message can go to (see `librus_synergia.parsers.
        parse_message_recipients`), kept for an hour - the staff list
        barely changes and a send shouldn't cost a dozen extra reads."""
        cached = self._message_recipients
        if (
            not force
            and cached is not None
            and dt_util.utcnow() - cached[0] < _MESSAGE_RECIPIENTS_TTL
        ):
            return cached[1]
        types = await self._async_messages_read(self._client.async_get_message_recipient_types)
        offered_types = [
            item
            for item in ((types.get("data") or {}).get("list") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        errors: dict[str, str] = {}

        # The types read above just checked the session, so a group (or the
        # subject list) Librus refuses is left out - read directly, without
        # the relogin recovery: a kindergarten account gets a 403 on
        # `receivers/student-subjects` every time (seen live 2026-10-12).
        async def group(name: str) -> tuple[str, dict[str, Any] | None]:
            try:
                return name, await self._client.async_get_message_recipients(name)
            except LibrusError as err:
                errors[name] = _redact_message_error(err)
                return name, None

        fetched = await asyncio.gather(
            *(group(name) for name in message_recipient_groups(types))
        )
        groups = {name: payload for name, payload in fetched if payload is not None}
        try:
            subjects: dict[str, Any] | None = (
                await self._client.async_get_student_subject_teachers()
            )
        except LibrusError as err:
            errors["student-subjects"] = _redact_message_error(err)
            subjects = None
        recipients = parse_message_recipients(types, groups, subjects)
        # A kindergarten account has no tutors group: the class tutor (by
        # name, from the class / kindergarten group) is moved there.
        had_tutors = any(r.group == "tutors" for r in recipients)
        recipients = mark_class_tutor(recipients, self._class_tutor_name())
        tutor_from_class = not had_tutors and any(r.group == "tutors" for r in recipients)
        now = dt_util.utcnow()
        self._message_recipients = (now, recipients)
        # For diagnostics: what Librus offers this account, without names.
        self.message_recipients_summary = {
            "checked_at": now.isoformat(),
            "offered_types": [
                {
                    "id": str(item.get("id")),
                    "name": item.get("name"),
                    "fetched": str(item.get("id")) in groups,
                    "known": str(item.get("id")) in MESSAGE_RECIPIENT_GROUPS,
                }
                for item in offered_types
            ],
            "people_by_group": {
                name: len((payload or {}).get("receivers") or [])
                for name, payload in groups.items()
            },
            "subject_teachers": len((subjects or {}).get("data") or []),
            "recipients": len(recipients),
            "tutor_from_class": tutor_from_class,
            "errors": errors,
        }
        return recipients

    def _class_tutor_name(self) -> str | None:
        """The class tutor's name (the class's `tutor_id` in the teachers
        list), for a school that offers no tutors recipient group."""
        data = self.data
        if data is None or data.school_class is None or data.school_class.tutor_id is None:
            return None
        return data.teachers.get(data.school_class.tutor_id)

    def _check_send_limit(self) -> None:
        """At most MESSAGE_SEND_LIMIT_PER_HOUR sends per hour."""
        hour_ago = dt_util.utcnow() - timedelta(hours=1)
        self._sent_at = [at for at in self._sent_at if at > hour_ago]
        if len(self._sent_at) >= MESSAGE_SEND_LIMIT_PER_HOUR:
            raise LibrusMessageSendError(
                f"Sending limit reached ({MESSAGE_SEND_LIMIT_PER_HOUR} messages an hour) - not sent.",
                sent=False,
            )

    async def async_send_message(
        self,
        account_ids: list[str],
        topic: str,
        text: str,
        *,
        reply_to: str | None = None,
    ) -> SentMessageData:
        """**Sends a message** for the `send_message` service. The
        Wiadomości session is checked with a read first (with the usual
        recovery), then the message goes out ONCE - never retried, not even
        after a rejected session (`LibrusApiClient.async_send_message_checked`
        raises `LibrusMessageSendError` and says whether it went out)."""
        validate_message(account_ids, topic, text)
        self._check_send_limit()
        await self._async_messages_read(self._client.async_get_messages_me)
        # Counted before the attempt: an unconfirmed send may still have
        # gone out.
        self._sent_at.append(dt_util.utcnow())
        try:
            sent = await self._client.async_send_message_checked(
                account_ids, topic, text, reply_to=reply_to
            )
        except LibrusMessageSendError as err:
            if err.sent is None:
                # May have gone out: show the sent messages now, so the
                # user can check before trying again.
                await self._async_refresh_outbox()
            raise
        except BaseException:
            self._forget_mailbox_list("outbox")
            raise
        await self._async_refresh_outbox()
        return sent

    async def async_withdraw_message(self, message_id: str) -> None:
        """Withdraws a message you sent (`withdraw_message` service)."""
        await self._async_messages_read(lambda: self._client.async_withdraw_message(message_id))
        await self._async_refresh_outbox()

    async def async_mark_announcements_read(self, notice_ids: list[str] | None) -> list[str]:
        """Marks school notices read in Librus (`mark_announcement_read`
        service) - the given ids, or every unread one when None. Each is one
        `SchoolNotices/MarkAsRead` request on the main session, with one
        relogin if the session was rejected. The notices show read straight
        away; the next poll brings Librus's own `WasRead` anyway. Returns the
        ids marked; a refusal raises after the ones before it are shown read."""
        data = self.data
        if notice_ids is None:
            notice_ids = [n.id for n in data.school_notices if not n.was_read] if data else []
        done: list[str] = []
        try:
            for notice_id in notice_ids:
                seen = self._login_count
                try:
                    await self._client.async_mark_school_notice_read(notice_id)
                except LibrusSessionExpiredError as err:
                    if err.status_code == 403:
                        raise
                    await self._async_relogin(seen)
                    await self._client.async_mark_school_notice_read(notice_id)
                done.append(notice_id)
        finally:
            if done:
                self._show_notices_read(set(done))
        return done

    def _show_notices_read(self, notice_ids: set[str]) -> None:
        """Shows the given notices read without waiting for the next poll -
        in the data and in the saved response (a fallback cycle shouldn't
        bring them back as unread)."""
        saved = self._last_good.get("SchoolNotices")
        if isinstance(saved, dict) and isinstance(saved.get("SchoolNotices"), list):
            # A copy, not in place: the saved payload can be shared.
            self._last_good["SchoolNotices"] = {
                **saved,
                "SchoolNotices": [
                    {**item, "WasRead": True}
                    if isinstance(item, dict) and str(item.get("Id")) in notice_ids
                    else item
                    for item in saved["SchoolNotices"]
                ],
            }
        if self.data is None:
            return
        notices = [
            dataclasses.replace(n, was_read=True) if str(n.id) in notice_ids else n
            for n in self.data.school_notices
        ]
        self.data = dataclasses.replace(self.data, school_notices=notices)
        self.async_update_listeners()

    async def async_mark_messages_read(
        self, mailbox: str, message_ids: list[str] | None
    ) -> list[str]:
        """Marks Wiadomości messages read (`mark_message_read` service) -
        the given ids, or every unread one on the mailbox's list when None.
        Wiadomości has no "mark read" call of its own: opening a message is
        what marks it read (CONFIRMED live), so each one is opened through
        `async_fetch_message` and its body dropped. They show read straight
        away; the next poll brings Librus's own counts anyway. Returns the
        ids marked; a refusal raises after the ones before it are shown
        read."""
        if mailbox not in _MARKABLE_MAILBOXES:
            raise ValueError(f"Unknown mailbox: {mailbox}")
        if message_ids is None:
            listed = self._mailbox_messages(mailbox)
            message_ids = [m.id for m in listed if m.read_date is None]
        done: list[str] = []
        try:
            for message_id in message_ids:
                await self.async_fetch_message(mailbox, message_id)
                done.append(message_id)
        finally:
            if done:
                self._show_messages_read(mailbox, set(done))
        return done

    async def async_open_message(self, mailbox: str, message_id: str) -> Any:
        """Opens one message for its whole body (Assist's full-message tool)
        and shows it read straight away, as `async_mark_messages_read` does -
        opening is what marks it read in Wiadomości. The outbox has nothing
        of ours to mark."""
        raw = await self.async_fetch_message(mailbox, message_id)
        if mailbox in _MARKABLE_MAILBOXES:
            self._show_messages_read(mailbox, {message_id})
        return raw

    def find_message(self, message_id: str) -> tuple[str, MessageData] | None:
        """(mailbox, message) for a message id on one of this student's lists
        (inbox, the other mailboxes, the archive, the outbox)."""
        if self.data is None:
            return None
        lists = [(box, getattr(self.data, attr)) for box, attr in _MARKABLE_MAILBOXES.items()]
        lists.append(("outbox", self.data.sent_messages))
        for mailbox, messages in lists:
            for message in messages or []:
                if str(message.id) == message_id:
                    return mailbox, message
        return None

    def _mailbox_messages(self, mailbox: str) -> list[MessageData]:
        if self.data is None:
            return []
        return list(getattr(self.data, _MARKABLE_MAILBOXES[mailbox]))

    def _show_messages_read(self, mailbox: str, message_ids: set[str]) -> None:
        """Shows the given messages read without waiting for the next poll:
        `read_date` set on the listed copies and the mailbox's unread count
        lowered by the ones that were unread - in the data and in the last
        messages kept for a failed cycle."""
        read_at = dt_util.utcnow().isoformat()

        def mark(messages: list[MessageData]) -> tuple[list[MessageData], int]:
            newly = 0
            marked: list[MessageData] = []
            for m in messages:
                if m.id in message_ids and m.read_date is None:
                    newly += 1
                    marked.append(dataclasses.replace(m, read_date=read_at))
                else:
                    marked.append(m)
            return marked, newly

        def lower(counts: dict[str, int], newly: int) -> dict[str, int]:
            counts = dict(counts)
            if mailbox in counts:
                counts[mailbox] = max(0, counts[mailbox] - newly)
            return counts

        position = _MESSAGE_TUPLE_POSITIONS[mailbox]
        if self._last_messages is not None:
            last = list(self._last_messages)
            last[position], newly = mark(last[position])
            last[1] = lower(last[1], newly)
            if mailbox == "inbox":
                last[0] = max(0, last[0] - newly)
            self._last_messages = tuple(last)
        if self.data is None:
            return
        field_name = _MARKABLE_MAILBOXES[mailbox]
        messages, newly = mark(getattr(self.data, field_name))
        changes: dict[str, Any] = {
            field_name: messages,
            "unread_messages_by_mailbox": lower(self.data.unread_messages_by_mailbox, newly),
        }
        if mailbox == "inbox":
            changes["unread_message_count"] = max(0, self.data.unread_message_count - newly)
        self.data = dataclasses.replace(self.data, **changes)
        self.async_update_listeners()

    async def _async_refresh_outbox(self) -> None:
        """Right after a send or a withdrawal: fetch the sent messages
        (one request) and show them now instead of at the next poll. A
        failure only leaves the list to the next poll (its cached copy is
        dropped, so that poll asks again)."""
        try:
            payload = await self._async_messages_read(
                lambda: self._client.async_get_messages(mailbox="outbox", limit=self.messages_limit)
            )
        except LibrusError as err:
            _LOGGER.debug("Sent messages not refreshed after writing: %s", err)
            self._forget_mailbox_list("outbox")
            return
        sent = parse_message_list(payload, "outbox")
        self._remember_mailbox_list("outbox", None, sent)
        if self._last_messages is not None:
            # Same tuple layout as _async_get_messages returns (outbox: 6).
            last = list(self._last_messages)
            last[6] = sent
            self._last_messages = tuple(last)
        if self.data is not None:
            self.data = dataclasses.replace(self.data, sent_messages=sent)
            self.async_update_listeners()

    async def _async_update_data(self) -> LibrusData:
        assert self.config_entry is not None
        # `self.data is not None` guard: the FIRST refresh always runs for
        # real, even if it happens to land inside the quiet-hours window -
        # there's nothing to fall back to yet, and every other coordinator
        # in this codebase expects async_config_entry_first_refresh to
        # actually populate data. Subsequent cycles during the window just
        # return the last-known data unchanged - a normal, supported
        # DataUpdateCoordinator pattern (entities keep their last state,
        # nothing goes stale/unavailable) and skips the network round-trip
        # entirely, not just the parsing - see _in_quiet_hours.
        if self.data is not None and self._in_quiet_hours():
            return self.data
        force = self._force_next_fetch
        self._force_next_fetch = False
        if self.data is not None and not force and self._smart_polling_skip():
            return self.data
        if self.data is not None and not force and self._in_outage_backoff():
            return self.data
        self.fallback_sections = set()
        self._failed_this_cycle = set()
        self._timetable_changed_this_cycle = False
        try:
            # Nothing changed (most polls): the old object comes back (see
            # `_async_fetch_live`). The entities see the same data object
            # and skip writing their state (SkipUnchangedUpdates), and every
            # calculation cached per data object (forecast.DataMemo) stays
            # valid.
            data = await self._async_fetch_live()
        except UpdateFailed as err:
            return self._handle_failed_cycle(err)
        self.last_success_at = self._last_fetch_at = dt_util.utcnow()
        self.last_error = None
        self.failures = 0
        self.next_attempt_at = None
        self.data_source = "live"
        self._maybe_schedule_save()
        return data

    def _in_outage_backoff(self) -> bool:
        return self.next_attempt_at is not None and dt_util.utcnow() < self.next_attempt_at

    def _handle_failed_cycle(self, err: UpdateFailed) -> LibrusData:
        """Librus failed this cycle (not a rejected password - that raises
        ConfigEntryAuthFailed and never gets here). Keep showing the last
        good data while it is recent enough, rebuild it from the saved
        responses when there is none yet (HA started during the outage),
        and space out the next attempts after the second failure in a row
        so an outage isn't met with a login attempt every cycle."""
        now = dt_util.utcnow()
        self.last_attempt_at = now
        self.failures += 1
        self.last_error = str(err)
        if self.failures >= 2 and self.update_interval is not None:
            delay = min(self.update_interval * 2 ** (self.failures - 1), OUTAGE_BACKOFF_MAX)
            self.next_attempt_at = now + delay
        recent = (
            self.last_success_at is not None
            and now - self.last_success_at < LAST_GOOD_DATA_MAX_AGE
        )
        if recent and self.data is not None:
            if self.failures == 1:
                _LOGGER.warning("Librus is not responding (%s) - showing the last data", err)
            if self.data_source == "live":
                self.data_source = "stale"
            return self.data
        if recent and self.data is None:
            data = self._build_data_from_saved_responses()
            if data is not None:
                _LOGGER.warning(
                    "Librus is not responding (%s) - starting with the data saved at %s",
                    err,
                    self.last_success_at,
                )
                self.data_source = "cache"
                return data
        raise err

    def _build_data_from_saved_responses(self) -> LibrusData | None:
        """LibrusData parsed from the last good responses (no events, no
        messages, no lucky number), or None when nothing usable is saved."""
        if "Me" not in self._last_good:
            return None
        today = dt_util.now().date()
        week_start = today - timedelta(days=today.weekday())
        core = [self._last_good.get(label, {}) for label in _CORE_PAYLOAD_LABELS]
        timetable_index = _CORE_PAYLOAD_LABELS.index("Timetable (this week)")
        core[timetable_index] = self._timetable_cache.get(week_start.isoformat(), {})
        core[timetable_index + 1] = self._timetable_cache.get(
            (week_start + timedelta(days=7)).isoformat(), {}
        )
        self._apply_reference_payloads(
            {label: self._last_good.get(label, {}) for label in REFERENCE_DATA_ENDPOINT_LABELS}
        )
        try:
            return self._build_data(
                tuple(core),
                None,
                _NO_MESSAGES,
                self._saved_point_grades(),
                parse_justifications(self._last_good.get("Justifications") or {}),
                {label: self._last_good.get(label) or {} for label in _EXTRA_LABELS},
            )
        except Exception:  # noqa: BLE001 - a bad saved file must not block setup
            _LOGGER.warning("Could not rebuild data from the saved responses", exc_info=True)
            return None

    async def _async_fetch_live(self) -> LibrusData:
        """One real fetch from Librus, with the new-item events."""
        assert self.config_entry is not None
        try:
            async with self._login_lock:
                age = self._client.session_age_seconds
                await self._client.async_ensure_session_valid(
                    self.config_entry.data[CONF_PASSWORD]
                )
                new_age = self._client.session_age_seconds
                if isinstance(new_age, (int, float)) and (
                    not isinstance(age, (int, float)) or new_age < age
                ):
                    # It logged in (or refreshed): a request still holding
                    # the old cookie must not log in over this session.
                    self._login_count += 1
        except LibrusAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LibrusError as err:
            raise UpdateFailed(str(err)) from err

        today = dt_util.now().date()
        week_start = today - timedelta(days=today.weekday())
        next_week_start = week_start + timedelta(days=7)

        seen = self._login_count
        try:
            core_payloads = await self._async_fetch_core_payloads(week_start, next_week_start)
        except LibrusSessionExpiredError:
            # CONFIRMED live (2026-09-05): Librus's real session lifetime can
            # run shorter than our own conservative ASSUMED_SESSION_LIFETIME_
            # SECONDS estimate - `async_ensure_session_valid` above thought
            # the session was still fresh, but a data endpoint rejected it
            # anyway. The stored password is still there for exactly this
            # case: force one fresh login and retry ONCE before ever
            # bothering the user with Home Assistant's reauth flow - never
            # retry more than once per cycle (avoid hammering Librus).
            try:
                await self._async_relogin(seen)
                core_payloads = await self._async_fetch_core_payloads(week_start, next_week_start)
            except LibrusSessionExpiredError as err:
                # The login itself worked (the password is fine) but Librus
                # still rejected a request - not something to ask the user
                # about; the next cycle tries again.
                raise UpdateFailed(str(err)) from err
            except LibrusAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except LibrusError as err:
                raise UpdateFailed(str(err)) from err
        except LibrusAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LibrusError as err:
            raise UpdateFailed(str(err)) from err
        # The session (a refreshed one too) works.
        self._token_session_unproven = False

        # Order: _CORE_PAYLOAD_LABELS (Me, tier 1, tier 2).
        me_payload = core_payloads[0]
        self._remember_payload("Me", me_payload)
        timetable_this_week = core_payloads[_TIMETABLE_THIS_WEEK]
        timetable_next_week = core_payloads[_TIMETABLE_NEXT_WEEK]

        if self._kindergarten_lid_stale(timetable_this_week, timetable_next_week, today):
            # The ordinary Timetables, once: a 403 there makes the discovery
            # below look for a (new) kindergarten LID straight away.
            self._forget_kindergarten()
            try:
                timetable_this_week, timetable_next_week = await asyncio.gather(
                    self._fetch_timetable_or_unpublished(week_start),
                    self._fetch_timetable_or_unpublished(next_week_start),
                )
            except LibrusError as err:
                _LOGGER.debug("Timetable fetch after dropping the kindergarten LID failed: %s", err)

        if await self._async_maybe_discover_kindergarten(me_payload):
            try:
                timetable_this_week, timetable_next_week = await asyncio.gather(
                    self._fetch_timetable_or_unpublished(week_start),
                    self._fetch_timetable_or_unpublished(next_week_start),
                )
            except LibrusError as err:
                # Just found - the next cycle fetches it normally.
                _LOGGER.debug("Kindergarten timetable fetch failed right after discovery: %s", err)

        # Everything after the core fetch, concurrently (O7, review round 3)
        # - it used to be one `await` after another, a dozen round trips in
        # a row. Every Synergia request among them waits for the shared
        # `_request_limit` (`_limited`), so the burst stays at
        # _REFERENCE_CONCURRENCY requests at once. Dependencies stay chained: the missing-lookup check and
        # the point grades (Units says whether the school has them) follow
        # the reference data.
        #
        # BUG FIX (live feedback, 2026-09-23): messages live on another host
        # (wiadomosci.librus.pl) and run as their own chain, sequential
        # inside, outside the Synergia limit - bundling their bootstrap into
        # the reference-data burst was a live-identified suspect for that
        # session dying far more often.

        async def reference_chain() -> list[PointGradeData]:
            refreshed = await self._async_refresh_reference_data()
            await self._async_resolve_missing_lookups(core_payloads, refreshed)
            return await self._async_get_point_grades()

        # Text grades are rare: every cycle only for two days after one was
        # added, hourly otherwise (it used to be every cycle for good once a
        # student had one).
        recent_text_grade = self._recent_text_grade(today)
        (
            lucky_number,
            point_grades,
            messages_result,
            justifications,
            *extra_results,
        ) = await asyncio.gather(
            self._async_get_lucky_number(today),
            reference_chain(),
            self._async_get_messages(),
            self._async_get_justifications(),
            self._async_optional(
                "BaseTextGrades",
                self._client.async_get_base_text_grades,
                every=None if recent_text_grade else _SPARSE_REFRESH,
            ),
            self._async_optional(
                "Realizations", self._client.async_get_realizations, every=_HOURLY
            ),
            self._async_optional(
                "SchoolTrips", self._client.async_get_school_trips, every=_HOURLY
            ),
            self._async_optional(
                "SchoolFiles", self._client.async_get_school_files, every=_HOURLY
            ),
            self._async_optional(
                "EbiblioLendings", self._client.async_get_library_lendings, every=_SLOW_REFRESH
            ),
            # The whole year's cancelled lessons and substitutions - the two
            # timetable weeks fetched every cycle carry the fresh ones, so
            # this is asked again when one of them changed, else 4x a day.
            self._async_optional(
                "Calendars/Substitutions",
                self._client.async_get_plan_changes,
                every=None if self._timetable_changed_this_cycle else _SLOW_REFRESH,
            ),
            self._async_optional(
                "TimetableEntries", self._client.async_get_timetable_entries, every=_DAILY
            ),
            self._async_get_descriptive_grade_lookups(core_payloads),
            self._async_get_partial_grades(),
            self._async_get_extra_activities(week_start),
        )
        (
            text_grades_payload,
            realizations,
            school_trips,
            school_files,
            library_lendings,
            plan_changes,
            timetable_entries,
            descriptive_lookups,
            partial_grades,
            extra_activity_payloads,
        ) = extra_results
        extras = {
            "BaseTextGrades": text_grades_payload,
            "Realizations": realizations,
            "SchoolTrips": school_trips,
            "SchoolFiles": school_files,
            "EbiblioLendings": library_lendings,
            "Calendars/Substitutions": plan_changes,
            "TimetableEntries": timetable_entries,
            **descriptive_lookups,
            **partial_grades,
            **extra_activity_payloads,
        }
        payloads = list(core_payloads)
        payloads[_TIMETABLE_THIS_WEEK] = timetable_this_week
        payloads[_TIMETABLE_NEXT_WEEK] = timetable_next_week
        core_payloads = tuple(payloads)
        signature = self._build_signature(
            timetable_this_week, timetable_next_week, lucky_number, messages_result,
            point_grades, justifications, extras,
        )
        previous = self.data
        if (
            previous is not None
            and previous is self._built_data
            and self._built_signature is not None
            and _same_signature(signature, self._built_signature)
        ):
            # Nothing that goes into the data changed (most polls): the last
            # data object as it is, without parsing every response again -
            # before the events, so they (and the forecast/badge memos) work
            # on the object that is kept.
            data = previous
        else:
            data = self._build_data(
                core_payloads, lucky_number, messages_result, point_grades, justifications, extras
            )
            if previous is not None and data == previous:
                data = previous
        self._built_signature, self._built_data = signature, data
        self._fire_change_events(self._update_change_tracker(data, today), data)
        self._fire_grade_edit_events(data)
        self._fire_new_homework_assignment_events(data)
        self._fire_agenda_change_events(data, today)
        self._note_first_seen(data)
        self._fire_justification_events(data)
        self._fire_library_events(data)
        self._fire_extra_item_events(data)
        self._check_achievements(data, today)
        self._fire_forecast_events(data, today)
        return data

    def _build_signature(
        self,
        timetable_this_week: Any,
        timetable_next_week: Any,
        lucky_number: LuckyNumberData | None,
        messages_result: tuple[Any, ...],
        point_grades: list[PointGradeData],
        justifications: list[JustificationData],
        extras: dict[str, Any],
    ) -> tuple[Any, ...]:
        """Everything `_build_data` reads, cheaply: the stored responses by
        `_input_version` (bumped by `_remember_payload` and
        `_remember_timetable_week` whenever one changes), the lookups by
        identity (re-parsing makes new objects), and by value what doesn't
        go through either - the two timetable weeks (a refused week is `{}`
        without being stored), the lucky number, the messages, the point
        grades, the justifications, which extras came back, and whether
        Wiadomości is available. Compared with `_same_signature`."""
        identity = (
            self._cached_subjects,
            self._cached_teachers,
            self._cached_classrooms,
            self._cached_lesson_subjects,
            self._cached_school,
            self._cached_class,
            self._cached_free_days,
            self._cached_homework_categories,
            self._cached_note_categories,
            self._cached_behaviour_grade_categories,
            self._cached_grade_categories,
            self._cached_attendance_types,
            self._cached_grading_system,
            self._cached_text_grade_categories,
            self._cached_homework_assignment_categories,
        )
        values = (
            self._input_version,
            timetable_this_week,
            timetable_next_week,
            lucky_number,
            messages_result,
            point_grades,
            justifications,
            tuple(sorted(extras)),
            self._messages_available or "Messages" in self.fallback_sections,
        )
        return identity, values

    def _build_data(
        self,
        core_payloads: tuple[Any, ...],
        lucky_number: LuckyNumberData | None,
        messages_result: tuple[Any, ...],
        point_grades: list[PointGradeData] | None = None,
        justifications: list[JustificationData] | None = None,
        extras: dict[str, Any] | None = None,
    ) -> LibrusData:
        """Parse one cycle's responses (in `_CORE_PAYLOAD_LABELS` order)
        together with the cached reference lookups (grade categories and
        attendance types among them)."""
        (
            me_payload,
            grades_payload,
            notes_payload,
            attendances_payload,
            timetable_this_week,
            timetable_next_week,
            homeworks_payload,
            notices_payload,
            grade_comments_payload,
            homework_assignments_payload,
            behaviour_grades_payload,
            behaviour_grade_comments_payload,
            descriptive_grades_payload,
            parent_teacher_conferences_payload,
        ) = core_payloads
        (
            unread_count,
            unread_by_mailbox,
            messages,
            substitution_messages,
            alert_messages,
            justification_messages,
            sent_messages,
            archived_messages,
        ) = messages_result

        me = parse_me(me_payload)
        grades = parse_grades(grades_payload, parse_comment_text_map(grade_comments_payload))
        school_notices = parse_school_notices(notices_payload)
        notes = parse_notes(notes_payload)
        homeworks = parse_homeworks(homeworks_payload)
        attendances = parse_attendances(attendances_payload)
        attendance_types = self._cached_attendance_types
        timetable = merge_timetables(timetable_this_week, timetable_next_week)
        grade_categories = self._cached_grade_categories
        data = LibrusData(
            me=me,
            grades=grades,
            grade_categories=grade_categories,
            notes=notes,
            attendances=attendances,
            attendance_types=attendance_types,
            timetable=timetable,
            homeworks=homeworks,
            school_notices=school_notices,
            lucky_number=lucky_number,
            subjects=self._display_subjects(),
            teachers=self._cached_teachers,
            classrooms=self._cached_classrooms,
            lesson_subjects=self._cached_lesson_subjects,
            # Also while the last messages stand in for a failed (or, for a
            # few cycles, refused) fetch - they are shown, not "unavailable".
            messages_available=self._messages_available or "Messages" in self.fallback_sections,
            unread_message_count=unread_count,
            unread_messages_by_mailbox=unread_by_mailbox,
            messages=messages,
            substitution_messages=substitution_messages,
            alert_messages=alert_messages,
            justification_messages=justification_messages,
            sent_messages=sent_messages,
            archived_messages=archived_messages,
            school=self._cached_school,
            school_class=self._cached_class,
            free_days=self._cached_free_days,
            homework_assignments=parse_homework_assignments(homework_assignments_payload),
            behaviour_grades=parse_behaviour_grades(
                behaviour_grades_payload, parse_comment_text_map(behaviour_grade_comments_payload)
            ),
            homework_categories=self._cached_homework_categories,
            note_categories=self._cached_note_categories,
            behaviour_grade_categories=self._cached_behaviour_grade_categories,
            descriptive_grades=parse_descriptive_grades(
                descriptive_grades_payload,
                parse_descriptive_skills((extras or {}).get("DescriptiveGrades/Skills") or {}),
                parse_comment_text_map((extras or {}).get("DescriptiveGrades/Comments") or {}),
            )
            + parse_partial_grades(
                (extras or {}).get("PartialGrades") or {},
                parse_auth_subjects((extras or {}).get("Auth/Subjects") or {}),
            ),
            grading_system=self._cached_grading_system,
            point_grades=point_grades or [],
            justifications=justifications or [],
            text_grades=parse_text_grades(
                (extras or {}).get("BaseTextGrades") or {}, self._cached_text_grade_categories
            ),
            lesson_topics=parse_realizations(
                (extras or {}).get("Realizations") or {}, self._cached_lesson_subjects
            ),
            school_trips=parse_school_trips((extras or {}).get("SchoolTrips") or {}),
            school_files=parse_school_files((extras or {}).get("SchoolFiles") or {}),
            library_lendings=parse_library_lendings((extras or {}).get("EbiblioLendings") or {}),
            plan_changes=parse_plan_changes((extras or {}).get("Calendars/Substitutions") or {}),
            extra_activities=self._extra_activities_from_payloads(extras or {}),
            standing_timetable=parse_timetable_entries(
                (extras or {}).get("TimetableEntries") or {}, self._cached_lesson_subjects
            ),
            homework_assignment_categories=self._cached_homework_assignment_categories,
            parent_teacher_conferences=parse_parent_teacher_conferences(
                parent_teacher_conferences_payload
            ),
        )
        data = self._rename_grade_categories(data)
        self._check_unmatched_settings(data)
        return data

    @property
    def achievements(self) -> list[dict[str, str]]:
        """Every badge key earned so far with its title and date, oldest
        first (kept across restarts) - the Rank sensor's `achievements`
        attribute."""
        dates = self._achievement_dates or {}
        return [
            {"key": key, "title": key_title(key), "date": dates[key]}
            for key in sorted(dates, key=lambda k: (dates[k], k))
        ]

    @property
    def homework_assignments_complete(self) -> bool:
        """Whether the data's homework list is this cycle's real answer -
        not a saved copy standing in for a failed fetch, nor data rebuilt
        from the saved responses at start (the to-do list prunes its ticks
        against it)."""
        return (
            self.data is not None
            and self.data_source == "live"
            and "HomeWorkAssignments" not in self._failed_this_cycle
        )

    def record_homework_done(self, uid: str) -> None:
        """The homework to-do reports a tick (for the homework badge)."""
        if uid not in self.homework_done_ever:
            self.homework_done_ever.add(uid)
            self._schedule_save()

    @property
    def weighted_average(self) -> bool:
        """The options flow's average mode (weighted unless arithmetic)."""
        if self.config_entry is None:
            return True
        mode = self.config_entry.options.get(CONF_AVERAGE_MODE, DEFAULT_AVERAGE_MODE)
        return mode != AVERAGE_MODE_ARITHMETIC

    @property
    def grade_thresholds(self) -> tuple[float, ...]:
        """The forecast's minimum averages for a 2..6 (options flow)."""
        text = self.config_entry.options.get(CONF_GRADE_THRESHOLDS) if self.config_entry else None
        return parse_thresholds(text)

    @property
    def messages_limit(self) -> int:
        """How many of the newest messages each mailbox list fetches
        ("Messages to fetch" under Configure, 10-50)."""
        raw = (
            self.config_entry.options.get(CONF_MESSAGES_COUNT, DEFAULT_MESSAGES_COUNT)
            if self.config_entry
            else DEFAULT_MESSAGES_COUNT
        )
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return DEFAULT_MESSAGES_COUNT
        return max(MIN_MESSAGES_COUNT, min(MAX_MESSAGES_COUNT, value))

    @property
    def point_grade_thresholds(self) -> PointThresholds | None:
        """Minimum percentages for a 2..6 in point-graded subjects (options
        flow): the general scale plus per-subject ones - None when neither
        is set, keeping those subjects out of the forecast."""
        return self.point_grade_thresholds_for(self.data)

    def point_grade_thresholds_for(self, data: LibrusData | None) -> PointThresholds | None:
        """`point_grade_thresholds` with the subject names of `data` - the
        refresh in progress uses its own data (`self.data` is still the
        previous one, or None on the first refresh)."""
        options = self.config_entry.options if self.config_entry else {}
        default = parse_point_thresholds(options.get(CONF_POINT_GRADE_THRESHOLDS))
        by_subject, _unmatched = self._point_thresholds_by_subject(data)
        if not default and not by_subject:
            return None
        return PointThresholds(default, tuple(sorted(by_subject.items(), key=lambda kv: str(kv[0]))))

    @property
    def point_grade_thresholds_unmatched(self) -> list[str]:
        """Per-subject threshold entries that don't work - an unknown
        subject name or unusable numbers - to show the user."""
        return self._point_thresholds_by_subject(self.data)[1]

    def _point_thresholds_by_subject(
        self, data: LibrusData | None
    ) -> tuple[dict[int | str, tuple[float, ...]], list[str]]:
        text = (
            self.config_entry.options.get(CONF_POINT_GRADE_THRESHOLDS_BY_SUBJECT)
            if self.config_entry
            else None
        )
        subjects = data.subjects if data is not None else {}
        return parse_point_thresholds_by_subject(text, subjects, self._cached_subjects)

    def _grade_category_names(self, data: LibrusData) -> tuple[dict[str, str], list[str]]:
        """Grade category names under Configure, matched against this data's
        category names (ordinary, point and text grades)."""
        text = (
            self.config_entry.options.get(CONF_GRADE_CATEGORY_NAMES) if self.config_entry else None
        )
        if not text:
            return {}, []
        known = [c.name for c in data.grade_categories.values()]
        known += [g.category for g in data.point_grades if g.category]
        known += [g.category for g in data.text_grades if g.category]
        return parse_category_names(text, known)

    def _rename_grade_categories(self, data: LibrusData) -> LibrusData:
        """Your grade category names (Configure, issue #29) in place of the
        school's, for ordinary, point and text grades. Matched against the
        original names, so it's applied once to freshly built data."""
        # What the Names step under Configure offers: the categories this
        # student's grades use, with the school's names.
        used = {g.category_id for g in data.grades}
        self.grade_category_choices = sorted(
            {c.name for cid, c in data.grade_categories.items() if cid in used and c.name}
            | {g.category for g in data.point_grades if g.category}
            | {g.category for g in data.text_grades if g.category},
            key=category_key,
        )
        names, unmatched = self._grade_category_names(data)
        self.grade_category_names_unmatched = unmatched
        if not names:
            return data

        def new(name: str | None) -> str | None:
            return names.get(category_key(name), name) if name else name

        return dataclasses.replace(
            data,
            grade_categories={
                cid: dataclasses.replace(c, name=new(c.name) or c.name)
                for cid, c in data.grade_categories.items()
            },
            point_grades=[dataclasses.replace(g, category=new(g.category)) for g in data.point_grades],
            text_grades=[dataclasses.replace(g, category=new(g.category)) for g in data.text_grades],
        )

    @property
    def original_subjects(self) -> dict[int | str, str]:
        """The subjects with the names from Librus, whatever Subject names
        under Configure renames - for options that name a subject."""
        return self._cached_subjects

    def _subject_names(self) -> tuple[dict[int | str, str], list[str]]:
        text = self.config_entry.options.get(CONF_SUBJECT_NAMES) if self.config_entry else None
        made_from = self._subject_names_for
        if made_from is None or made_from[0] is not self._cached_subjects or made_from[1] != text:
            self._subject_names_for = (self._cached_subjects, text)
            self._subject_names_parsed = parse_subject_names(text, self._cached_subjects)
        return self._subject_names_parsed

    @property
    def subject_name_overrides(self) -> dict[int | str, str]:
        """Subject id -> your name, from Subject names under Configure (the
        lines that matched)."""
        return self._subject_names()[0]

    def _display_subjects(self) -> dict[int | str, str]:
        """The subjects as the data shows them: your names from Subject
        names under Configure (issue #29) in place of Librus's. The same dict
        object while nothing changes, so an unchanged poll keeps equal data."""
        names, _unmatched = self._subject_names()
        if not names:
            return self._cached_subjects
        if self._display_subjects_for is not self._cached_subjects:
            self._display_subjects_for = self._cached_subjects
            self._display_subjects_cache = rename_subjects(self._cached_subjects, names)
        return self._display_subjects_cache

    @property
    def subject_choices(self) -> list[str]:
        """The student's subjects with the names from Librus, for the Names
        step under Configure: the ones in the timetable, the standing plan or
        the grades - not the school's whole list."""
        data = self.data
        if data is None:
            return []
        ids: set[int | str] = {g.subject_id for g in data.grades if g.subject_id is not None}
        for lessons in data.timetable.values():
            ids.update(lesson.subject_id for lesson in lessons if lesson.subject_id is not None)
        ids.update(lesson.subject_id for lesson in data.standing_timetable if lesson.subject_id is not None)
        return sorted(
            {self._cached_subjects[sid] for sid in ids if self._cached_subjects.get(sid)},
            key=category_key,
        )

    @property
    def subject_names_unmatched(self) -> list[str]:
        """Subject names lines that didn't work, to show the user."""
        return self._subject_names()[1]

    def _check_unmatched_settings(self, data: LibrusData) -> None:
        """A repair issue for each setting under Configure with lines that
        match nothing - typically the school renamed a subject - so they
        don't go unnoticed in an attribute. Cleared once they match or are
        gone. Judged only when Librus's subjects (and, for the category
        names, the grade categories) are known."""
        if self.config_entry is None or not self._cached_subjects:
            return
        options = self.config_entry.options
        found: dict[str, list[str]] = {
            "unmatched_subject_names": self._subject_names()[1],
            "unmatched_subject_colors": parse_subject_colors(
                options.get(CONF_SUBJECT_COLORS), data.subjects, self._cached_subjects
            )[1],
            "unmatched_point_thresholds": self._point_thresholds_by_subject(data)[1],
        }
        if data.grade_categories:
            found["unmatched_category_names"] = self.grade_category_names_unmatched
        entry_id = self.config_entry.entry_id
        for kind, lines in found.items():
            key = tuple(lines)
            if self._unmatched_reported.get(kind, ()) == key and kind in self._unmatched_reported:
                continue
            self._unmatched_reported[kind] = key
            issue_id = unmatched_setting_issue_id(entry_id, kind)
            if not lines:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=kind,
                translation_placeholders={
                    "student": self.config_entry.title,
                    "lines": "\n".join(f"- {line}" for line in lines),
                },
                data={"entry_id": entry_id, "kind": kind},
            )

    def _fire_forecast_events(self, data: LibrusData, today: date) -> None:
        """EVENT_FORECAST_CHANGED when a subject's forecast grade moves.
        Silent on the first poll, when the basis changes (the second
        semester starts) and when the thresholds, average mode or point
        scales under Configure change, so none of them looks like a jump. Skipped for the data
        object and day it was last worked out for (an unchanged poll keeps
        the data object - nothing can have moved)."""
        checked = (data, today)
        if self._forecast_checked is not None and (
            self._forecast_checked[0] is data and self._forecast_checked[1] == today
        ):
            return
        basis, _semester = forecast_basis(data, today)
        thresholds = self.grade_thresholds
        weighted = self.weighted_average
        point_thresholds = self.point_grade_thresholds_for(data)
        settings = repr((thresholds, weighted, point_thresholds))
        forecasts = subject_forecasts(
            data,
            today,
            thresholds,
            weighted=weighted,
            owner=self.memo_owner,
            point_thresholds=point_thresholds,
        )
        current = {f.subject_id: f.predicted for f in forecasts}
        known = self._known_forecast
        if (
            known is not None
            and basis == self._known_forecast_basis
            and settings == self._known_forecast_settings
        ):
            entry_id = self.config_entry.entry_id if self.config_entry else None
            for forecast in forecasts:
                old = known.get(forecast.subject_id)
                if old is None or old == forecast.predicted:
                    continue
                self.async_fire_event(
                    EVENT_FORECAST_CHANGED,
                    {
                        "entry_id": entry_id,
                        "student": data.me.display_name,
                        "subject_id": forecast.subject_id,
                        "subject": forecast.subject,
                        "old": old,
                        "new": forecast.predicted,
                        "direction": "up" if forecast.predicted > old else "down",
                        # A percentage for a point-graded subject (then
                        # `percentage` is set too); a 1-6 average otherwise.
                        "average": forecast.average,
                        "percentage": forecast.percentage,
                        "sixes_to_next": forecast.sixes_to_next,
                        "ones_to_drop": forecast.ones_to_drop,
                    },
                )
        self._known_forecast = current
        self._known_forecast_basis = basis
        self._known_forecast_settings = settings
        self._forecast_checked = checked

    def _feature_enabled(self, key: str, default: bool) -> bool:
        """Read one of the options-flow feature toggles (see config_flow.py)
        - defaults to enabled (the pre-toggle behaviour) if the entry has
        never set it, or if called before a config_entry is attached."""
        if self.config_entry is None:
            return default
        return bool(self.config_entry.options.get(key, default))

    async def async_force_refresh(self) -> None:
        """A refresh that skips the smart-polling throttle (the manual
        refresh button/service). Quiet hours still apply."""
        self._force_next_fetch = True
        await self.async_request_refresh()

    def smart_polling_interval(self, now: datetime | None = None) -> timedelta | None:
        """How fresh data has to be right now with smart polling on: None
        means every cycle (school day, 06:00-22:00), otherwise the minimum
        gap between fetches (a day without lessons, or the night)."""
        # Imported here: school_day -> ai_summary -> coordinator.
        from .school_day import school_days  # noqa: PLC0415

        now = dt_util.as_local(now or dt_util.now())
        if now.hour >= SMART_POLLING_NIGHT_START or now.hour < SMART_POLLING_NIGHT_END:
            return timedelta(minutes=SMART_POLLING_NIGHT)
        if now.date() not in school_days(self.data, self.memo_owner):
            return timedelta(minutes=SMART_POLLING_DAY_OFF)
        return None

    def _smart_polling_skip(self) -> bool:
        if not self._feature_enabled(CONF_SMART_POLLING, DEFAULT_SMART_POLLING):
            return False
        gap = self.smart_polling_interval()
        if gap is None or self._last_fetch_at is None:
            return False
        return dt_util.utcnow() - self._last_fetch_at < gap

    def _in_quiet_hours(self) -> bool:
        """Whether `dt_util.now()` currently falls inside the configured
        quiet-hours window (off by default - see CONF_QUIET_HOURS_ENABLED).
        Handles a window that wraps midnight (e.g. 23:00 -> 06:00, the
        default) the same way any "overnight range" check has to: it's
        NOT simply start <= now <= end once start > end."""
        if not self._feature_enabled(CONF_QUIET_HOURS_ENABLED, DEFAULT_QUIET_HOURS_ENABLED):
            return False
        start = self._option_time(CONF_QUIET_HOURS_START, DEFAULT_QUIET_HOURS_START)
        end = self._option_time(CONF_QUIET_HOURS_END, DEFAULT_QUIET_HOURS_END)
        now = dt_util.now().time()
        if start <= end:
            return start <= now < end
        return now >= start or now < end

    def _option_time(self, key: str, default: str) -> time:
        raw = self.config_entry.options.get(key, default) if self.config_entry else default
        return dt_util.parse_time(raw) or dt_util.parse_time(default)

    async def _maybe(self, enabled: bool, factory: Any) -> Any:
        """Skip a network call entirely when a feature is toggled off in the
        options flow, returning `{}` instead - the same shape every parser
        in this module already treats identically to a genuinely empty
        account, so no extra special-casing was needed downstream to wire
        these toggles up. `factory` is the client's bound method itself
        (not yet called), so a disabled feature never even builds the
        coroutine for its real network call."""
        if not enabled:
            return {}
        return await factory()

    async def _async_fetch_core_payloads(
        self, week_start: date, next_week_start: date
    ) -> tuple[Any, ...]:
        """The core (non-optional) data fetch - grades/attendance/timetable/
        agenda/announcements. Factored out of `_async_update_data` so it can
        be retried once, unmodified, after a forced re-login (see there).

        Split into two tiers, on purpose - previously all 16 endpoints were
        in ONE asyncio.gather(), so a single failure on any of them (e.g. a
        newer, less-exercised endpoint like DescriptiveGrades hiccuping)
        raised and discarded every OTHER endpoint's already-successful
        result too, wiping grades/attendance/timetable for the whole cycle
        over one unrelated endpoint. TIER 1 below is the original,
        genuinely load-bearing sensors; TIER 2 is the newer supplementary
        endpoints. Both now use `return_exceptions=True` and degrade a
        CONFIRMED 403 to empty (see `_degrade_core_payload`/
        `_degrade_optional_payload`) - a genuine 401 anywhere still
        propagates and still drives the forced-relogin-and-retry-once
        logic in `_async_update_data`, unchanged.

        `Me` is deliberately fetched separately, BEFORE either tier, and
        stays fully fatal on any failure (401 or 403) - see
        CORE_ENDPOINT_LABELS' own comment for why.

        BUG FIX (issue #5, reported live): TIER 1 used to be one plain
        `asyncio.gather()` with no `return_exceptions=True` at all - a
        CONFIRMED 403 on `Attendances/Types` (a preschool-account login
        that only has the Wiadomości module enabled) took down the whole
        setup, even though it just meant "this account doesn't have the
        attendance module", the exact same class of thing `Timetables`
        already got this treatment for once (issue #4). Generalized to
        the whole tier now, not just Timetables, since the next limited-
        access account type would otherwise just report the same bug
        again with a different endpoint name.

        Announcements/BehaviourGrades/DescriptiveGrades are additionally
        gated by their own options-flow toggle via `_maybe` - disabled ones
        never hit the network at all, in either tier."""
        announcements_enabled = self._feature_enabled(
            CONF_ANNOUNCEMENTS_ENABLED, DEFAULT_ANNOUNCEMENTS_ENABLED
        )
        behaviour_grades_enabled = self._feature_enabled(
            CONF_BEHAVIOUR_GRADES_ENABLED, DEFAULT_BEHAVIOUR_GRADES_ENABLED
        )
        descriptive_grades_enabled = self._feature_enabled(
            CONF_DESCRIPTIVE_GRADES_ENABLED, DEFAULT_DESCRIPTIVE_GRADES_ENABLED
        )

        me_payload = await self._client.async_get_me()

        # The week the next school day is in - Monday to Friday this week,
        # at the weekend the next one - is asked every cycle; the other
        # polled week hourly (a change there is days away).
        near_week = week_start if dt_util.now().weekday() < 5 else next_week_start

        gathered_labels = [
            label for label in OPTIONAL_ENDPOINT_LABELS if label not in _COMMENT_SOURCES
        ]
        had_descriptive = bool((self._last_good.get("DescriptiveGrades") or {}).get("Grades"))
        sparse_fetched: dict[str, datetime] = {}
        # Both tiers at once (they don't depend on each other - only the
        # comment lookups below need the grades): one round trip less per
        # cycle. Each tier keeps its own `return_exceptions=True`.
        core_results, optional_results = await asyncio.gather(
            asyncio.gather(
                self._client.async_get_grades(),
                self._client.async_get_notes(),
                self._client.async_get_attendances(),
                self._polled_week(week_start, None if near_week == week_start else _HOURLY),
                self._polled_week(
                    next_week_start, None if near_week == next_week_start else _HOURLY
                ),
                self._client.async_get_homeworks(),
                self._maybe(announcements_enabled, self._client.async_get_school_notices),
                return_exceptions=True,
            ),
            asyncio.gather(
                self._client.async_get_homework_assignments(),
                # A behaviour grade comes once a month or a semester: hourly.
                self._sparse(
                    "BehaviourGrades/Points",
                    behaviour_grades_enabled,
                    self._client.async_get_behaviour_grade_points,
                    _SPARSE_REFRESH,
                    sparse_fetched,
                ),
                # Most students never have descriptive grades: hourly while
                # the last answer had none, every cycle once there are some.
                self._sparse(
                    "DescriptiveGrades",
                    descriptive_grades_enabled,
                    self._client.async_get_descriptive_grades,
                    None if had_descriptive else _SPARSE_REFRESH,
                    sparse_fetched,
                ),
                # Almost always empty, and the Agenda carries the same
                # meetings anyway (confirmed live): 4x a day, not every cycle.
                self._sparse(
                    "ParentTeacherConferences",
                    True,
                    self._client.async_get_parent_teacher_conferences,
                    _SLOW_REFRESH,
                    sparse_fetched,
                ),
                return_exceptions=True,
            ),
        )
        # A genuine 401 anywhere in tier 1 means the session actually
        # died - propagate it immediately (before degrading any 403s)
        # so the existing forced-relogin-and-retry-once recovery still
        # runs exactly as before. A dead session can plausibly 403
        # unrelated endpoints too in the same broken cycle, so it's not
        # safe to interpret THOSE as "confirmed module-unavailable" once
        # a real 401 has shown up anywhere in the same batch.
        for result in core_results:
            if isinstance(result, LibrusSessionExpiredError) and result.status_code == 401:
                raise result
        # Only now: a retry after the relogin above must not skip what this
        # attempt fetched and then threw away.
        self._fetched_at.update(sparse_fetched)
        core = (
            me_payload,
            *(
                self._degrade_core_payload(label, result)
                for label, result in zip(CORE_ENDPOINT_LABELS, core_results)
            ),
        )
        optional = {
            label: self._degrade_optional_payload(label, result)
            for label, result in zip(gathered_labels, optional_results, strict=True)
        }
        # The comment lookups, once the grades they belong to are known.
        sources = {"Grades": core[_CORE_PAYLOAD_LABELS.index("Grades")], **optional}
        grade_comments, behaviour_comments = await asyncio.gather(
            self._async_get_comments(
                "Grades/Comments", self._client.async_get_grade_comments, sources["Grades"]
            ),
            self._async_get_comments(
                "BehaviourGrades/Points/Comments",
                self._client.async_get_behaviour_grade_point_comments,
                sources["BehaviourGrades/Points"],
                enabled=behaviour_grades_enabled,
            ),
        )
        optional["Grades/Comments"] = grade_comments
        optional["BehaviourGrades/Points/Comments"] = behaviour_comments

        return (*core, *(optional[label] for label in OPTIONAL_ENDPOINT_LABELS))

    async def _polled_week(self, week_start: date, every: timedelta | None) -> dict[str, Any]:
        """One of the two polled timetable weeks: a new request, or (with
        `every`) its last answer while younger than that. Only a successful
        answer is kept; only this week and the next are."""
        cached = self._polled_week_payloads.get(week_start)
        now = dt_util.utcnow()
        if every is not None and cached is not None and now - cached[1] < every:
            return cached[0]
        payload = await self._fetch_timetable_or_unpublished(week_start)
        this_week = _week_start(dt_util.now().date())
        self._polled_week_payloads = {
            week: entry
            for week, entry in self._polled_week_payloads.items()
            if week in (this_week, this_week + timedelta(days=7)) and week != week_start
        }
        self._polled_week_payloads[week_start] = (payload, now)
        return payload

    async def _sparse(
        self,
        label: str,
        enabled: bool,
        factory: Any,
        every: timedelta | None,
        fetched_at: dict[str, datetime],
    ) -> dict[str, Any]:
        """A tier-2 endpoint whose data rarely changes: its last good
        response while it is younger than `every` (None = every cycle),
        otherwise a real request. Off in the options: `{}`, no request (see
        `_maybe`). A failure raises into the tier's gather as before, and
        doesn't count as an answer - the next cycle asks again. When it was
        asked is put into `fetched_at`, which the caller commits once the
        cycle's responses are kept."""
        if not enabled:
            return {}
        every = self._stretch(every)
        fetched = self._fetched_at.get(label)
        if (
            every is not None
            and fetched is not None
            and label in self._last_good
            and dt_util.utcnow() - fetched < every
        ):
            return self._last_good[label]
        result = await factory()
        fetched_at[label] = dt_util.utcnow()
        return result

    async def _async_get_comments(
        self, label: str, factory: Any, source_payload: Any, *, enabled: bool = True
    ) -> dict[str, Any]:
        """A comment lookup (`Grades/Comments`, `BehaviourGrades/Points/
        Comments`, `DescriptiveGrades/Comments`): every comment of the
        school year, while a grade points
        at a few of them. Asked only when a grade references a comment id
        the saved lookup doesn't have yet, and otherwise once a day (a
        teacher can edit a comment's text). The saved copy stands in on a
        failure, like any optional endpoint."""
        if not enabled:
            # Switched off in the options: no request, and any earlier
            # degraded-endpoint issue for it is cleared.
            return self._degrade_optional_payload(label, {})
        referenced = _referenced_comment_ids(source_payload)
        missing = referenced - _comment_ids(self._last_good.get(label))
        if not missing:
            every: timedelta | None = _DAILY
        elif missing <= self._unresolved_lookup_ids.get(label, set()):
            # Asked already and Librus didn't have them either: hourly, not
            # every cycle.
            every = _HOURLY
        else:
            every = None
        payload = await self._async_optional(label, factory, every=every)
        if label not in self._failed_this_cycle:
            self._unresolved_lookup_ids[label] = referenced - _comment_ids(payload)
        return payload

    def _degrade_optional_payload(
        self, label: str, result: dict[str, Any] | BaseException
    ) -> dict[str, Any]:
        """Turn one `return_exceptions=True` gather result into a payload,
        degrading a LibrusError to an empty dict (so its parser sees the
        same shape as a genuinely empty account) instead of letting it take
        down the rest of the core-data fetch. Anything that ISN'T a
        LibrusError (a real bug, or asyncio.CancelledError) is re-raised -
        only confirmed API-level failures are safe to swallow here.

        Also feeds the optional-endpoint-degraded repair issue tracking -
        a `_maybe()`-skipped (disabled-in-options) endpoint arrives here as
        a plain `{}`, which counts as a "success" for that tracking (it
        clears any previously-raised issue for it - turning a feature off
        isn't a failure worth flagging)."""
        if isinstance(result, BaseException):
            if label in _OPTIONAL_MODULE_LABELS and _is_module_refusal(result):
                self._refused_modules.add(label)
                self._note_optional_endpoint_recovery(label)
                self._remember_payload(label, {})
                self._fetched_at[label] = dt_util.utcnow()
                return {}
            if isinstance(result, LibrusError):
                _LOGGER.debug(
                    "Optional endpoint '%s' fetch failed (non-fatal): %s",
                    label,
                    result,
                    exc_info=result,
                )
                self._note_optional_endpoint_failure(label)
                return self._fallback(label)
            raise result
        self._refused_modules.discard(label)
        self._note_optional_endpoint_recovery(label)
        self._remember_payload(label, result)
        return result

    def _fallback(self, label: str) -> dict[str, Any]:
        """The last good response of a failed section (`{}` if none)."""
        if label not in self._last_good:
            return {}
        self.fallback_sections.add(label)
        return self._last_good[label]

    def _degrade_core_payload(
        self, label: str, result: dict[str, Any] | BaseException
    ) -> dict[str, Any]:
        """Turn one TIER-1 `return_exceptions=True` gather result into a
        payload, degrading a CONFIRMED 403 to an empty dict - "this
        account/school type doesn't have this module" (issue #5, see
        CORE_ENDPOINT_LABELS' own comment for the full story). Every
        parser fed from TIER 1 already treats an empty payload the same
        as a genuinely empty account, so this is the same degrade path
        `_degrade_optional_payload` uses for TIER 2, just narrower:

        Unlike TIER 2 (genuinely optional endpoints, where ANY LibrusError
        is safe to swallow), TIER 1 is the load-bearing tier - only a
        CONFIRMED 403 (`LibrusSessionExpiredError` specifically, not any
        LibrusError) is treated as "module unavailable". A 401 never
        reaches here at all (the caller re-raises any 401 across the
        whole tier before calling this, see `_async_fetch_core_payloads`).
        A connection error, an unexpected-shape response, or any other
        LibrusError subtype still fails the whole cycle - those aren't a
        confirmed "this module doesn't exist for this account" signal,
        just a transient or genuinely-wrong-shaped failure that's worth
        surfacing (and retrying next cycle) rather than silently hiding.

        Shares the same repair-issue tracking as `_degrade_optional_payload`
        (`_note_optional_endpoint_failure`/`_note_optional_endpoint_recovery`)
        - a persistently-403ing core endpoint is just as worth a "hasn't
        responded in over a week" repair issue as a supplementary one."""
        if isinstance(result, BaseException):
            if isinstance(result, LibrusSessionExpiredError) and result.status_code == 403:
                _LOGGER.debug(
                    "Core endpoint '%s' returned a confirmed 403 (module "
                    "likely unavailable for this account/school) - "
                    "degrading to empty instead of failing the whole cycle: %s",
                    label,
                    result,
                )
                self._note_optional_endpoint_failure(label)
                if label not in _TIMETABLE_WEEK_LABELS:
                    self._remember_payload(label, {})
                return {}
            if (
                isinstance(result, LibrusError)
                and not isinstance(result, LibrusSessionExpiredError)
                and label in _TIMETABLE_WEEK_LABELS
            ):
                # The week failed and `_timetable_cache` has no copy of it
                # (a week the coordinator hasn't fetched yet, e.g. the next
                # one right after Sunday): no lessons known for it this
                # cycle, rather than failing the whole cycle - and rather
                # than another week's copy.
                _LOGGER.debug("Timetable week '%s' failed with no saved copy: %s", label, result)
                self._note_optional_endpoint_failure("Timetable")
                self.fallback_sections.add("Timetable")
                return {}
            if (
                isinstance(result, LibrusError)
                and not isinstance(result, LibrusSessionExpiredError)
                and label in self._last_good
            ):
                # A transient failure (timeout, 5xx, garbled response) of
                # one section: keep its last good response rather than
                # failing the whole cycle over it.
                _LOGGER.debug("Core endpoint '%s' failed - using the saved copy: %s", label, result)
                self._note_optional_endpoint_failure(label)
                return self._fallback(label)
            raise result
        self._note_optional_endpoint_recovery(label)
        if label not in _TIMETABLE_WEEK_LABELS:
            # The weeks are kept in `_timetable_cache` (by their Monday).
            self._remember_payload(label, result)
        return result

    # How long a supplementary endpoint must fail on EVERY attempt before a
    # repair issue is raised for it - deliberately generous. Most of these
    # endpoints are "confirmed real, empty" for entire school years at a
    # time (see this project's own README/BACKLOG), so a short window would
    # constantly flag perfectly normal accounts; a week of unbroken
    # failures is a much stronger signal that something is actually wrong
    # (a permission change, an endpoint Librus removed, etc.) rather than
    # this account simply never having that kind of data.
    _OPTIONAL_ENDPOINT_DEGRADED_AFTER = timedelta(days=7)

    def _note_optional_endpoint_failure(self, label: str) -> None:
        self._failed_this_cycle.add(label)
        if self.config_entry is None:
            return
        now = dt_util.utcnow()
        first_failed = self._optional_endpoint_first_failure.setdefault(label, now)
        if now - first_failed < self._OPTIONAL_ENDPOINT_DEGRADED_AFTER:
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            optional_endpoint_issue_id(self.config_entry.entry_id, label),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OPTIONAL_ENDPOINT_DEGRADED,
            translation_placeholders={"label": label, "since": first_failed.date().isoformat()},
        )

    def _note_optional_endpoint_recovery(self, label: str) -> None:
        """Always attempt the delete (a no-op if nothing was raised) rather
        than gating it on THIS coordinator instance's own in-memory
        failure tracking - the in-memory dict resets on every reload
        (options change, HA restart, ...), so a coordinator that comes back
        up already healthy would otherwise never clear an issue a PREVIOUS
        instance raised before that reload."""
        self._optional_endpoint_first_failure.pop(label, None)
        if self.config_entry is not None:
            ir.async_delete_issue(
                self.hass, DOMAIN, optional_endpoint_issue_id(self.config_entry.entry_id, label)
            )

    async def _async_get_lucky_number(self, today: date) -> LuckyNumberData | None:
        """The lucky number, asked for only when a new one can be there:
        not while the cached one is for a later day (Librus publishes the
        next school day's number the afternoon before - CONFIRMED live), not
        before LUCKY_NUMBER_PUBLISH_HOUR once today's is known, and otherwise
        at most once an hour - also when Librus has no number at all
        (holidays, a school without the feature), which used to be asked
        every cycle all day. A failed request is retried the next cycle."""
        cached = self._cached_lucky_number
        today_iso = today.isoformat()
        cached_day = ((cached.day or "")[:10]) if cached is not None else ""
        if cached_day > today_iso:
            return cached
        if cached_day == today_iso and dt_util.now().hour < LUCKY_NUMBER_PUBLISH_HOUR:
            return cached
        asked = self._lucky_number_fetched_at
        if asked is not None and dt_util.utcnow() - asked < _HOURLY:
            return cached
        try:
            payload = await self._limited(self._client.async_get_lucky_number())
        except LibrusError:
            _LOGGER.debug("Lucky number fetch failed (non-fatal)", exc_info=True)
            self._note_optional_endpoint_failure("LuckyNumbers")
            return cached
        self._note_optional_endpoint_recovery("LuckyNumbers")
        self._lucky_number_fetched_at = dt_util.utcnow()
        lucky = parse_lucky_number(payload)
        if lucky is not None:
            self._cached_lucky_number = lucky
        return self._cached_lucky_number

    def _degrade_reference_result(
        self, label: str, result: dict[str, Any] | BaseException
    ) -> dict[str, Any]:
        """Turn one `return_exceptions=True` reference-data gather result
        into a payload, degrading a LibrusError to `{}` (which every
        parser below already treats the same as a genuinely empty account)
        instead of letting one failing endpoint wipe out the other nine's
        already-successful results too - the exact same all-or-nothing
        gather bug `_degrade_optional_payload` fixed for the core-data
        fetch's own supplementary tier (code review), applied here to
        reference data instead. Anything that ISN'T a LibrusError (a real
        bug, or asyncio.CancelledError) is re-raised, same as there.

        Also feeds the SAME `degraded_endpoints`/repair-issue tracking as
        `_degrade_optional_payload`/`_degrade_core_payload` - see
        `REFERENCE_DATA_ENDPOINT_LABELS`' own comment (const.py) for why
        this wasn't wired in originally and why that was a real gap."""
        if isinstance(result, BaseException):
            if (
                label in _SCHOOL_SETTING_LABELS
                and getattr(result, "status_code", None) in (401, 403, 404)
            ):
                # Not every school or account may read its grade scale: use
                # the default one, not a degraded-endpoint repair issue -
                # and clear one an older version raised for it.
                self._note_optional_endpoint_recovery(label)
                return {}
            if isinstance(result, LibrusError):
                _LOGGER.debug(
                    "Reference-data endpoint '%s' fetch failed (non-fatal): %s",
                    label,
                    result,
                    exc_info=result,
                )
                self._note_optional_endpoint_failure(label)
                # The last good copy - an empty dict here wiped e.g. every
                # subject name for a whole day (reference data is refetched
                # only every 24h).
                return self._fallback(label)
            raise result
        self._note_optional_endpoint_recovery(label)
        self._remember_payload(label, result)
        return result

    async def _async_refresh_reference_data(self) -> bool:
        """Refresh near-static reference data at most once a day: subject/
        teacher/classroom name lookups, school/class identity, homework
        agenda categories, note categories, behaviour-grade categories,
        grade categories, attendance types and the free-days calendar.

        The Subjects/Teachers/Classrooms endpoint names were UNVERIFIED when
        first written but are now CONFIRMED live, same as everything else
        fetched here (2026-09-05) - a failure is still treated as non-fatal
        for all of it, since none of this is core data (grades/attendance/
        timetable keep working without it; entities just fall back to a raw
        numeric id, or a missing school/class sensor/calendar).

        BUG FIX (code review): this used to be ONE plain `asyncio.gather()`
        (no `return_exceptions=True`) wrapped in a single try/except - one
        of these 10 endpoints failing raised and discarded the other nine's
        already-successful results too, and the whole refresh was skipped
        for this cycle (retried again next cycle, hammering all 10 every
        time until they all happen to succeed together). None of this is
        core data (same "supplementary" classification `_async_fetch_core_
        payloads`' own TIER 2 already uses), so it's now fetched with
        `return_exceptions=True` and each result degraded independently via
        `_degrade_reference_result` - one endpoint failing only empties
        THAT ONE cache for this cycle, never blocks the other nine, and
        `_reference_data_fetched_at` still advances (this is deliberately a
        24h-cached "confirmed real, empty" degrade, not a per-cycle retry -
        a permanently-broken endpoint no longer gets hammered every single
        coordinator cycle forever).

        Returns whether it actually fetched this cycle (False within the
        day) - `_async_resolve_missing_lookups` doesn't ask again for what
        was just fetched.
        """
        now = dt_util.utcnow()
        if (
            self._reference_data_fetched_at is not None
            and now - self._reference_data_fetched_at < timedelta(hours=24)
        ):
            return False
        free_days_enabled = self._feature_enabled(CONF_FREE_DAYS_ENABLED, DEFAULT_FREE_DAYS_ENABLED)
        behaviour_grades_enabled = self._feature_enabled(
            CONF_BEHAVIOUR_GRADES_ENABLED, DEFAULT_BEHAVIOUR_GRADES_ENABLED
        )
        # Eighteen requests on one session, next to the rest of the cycle's
        # (which now run alongside): a few at a time through the shared
        # limit is gentler on Librus and on the session.
        requests = (
            self._client.async_get_subjects(),
            self._client.async_get_teachers(),
            self._client.async_get_classrooms(),
            self._client.async_get_schools(),
            self._client.async_get_classes(),
            self._client.async_get_homework_categories(),
            self._maybe(free_days_enabled, self._client.async_get_school_free_days),
            self._maybe(free_days_enabled, self._client.async_get_class_free_days),
            self._client.async_get_note_categories(),
            self._maybe(
                behaviour_grades_enabled, self._client.async_get_behaviour_grade_point_categories
            ),
            self._client.async_get_lessons(),
            self._client.async_get_text_grade_categories(),
            self._client.async_get_homework_assignment_categories(),
            self._client.async_get_units(),
            self._client.async_get_grading_system(),
            self._client.async_get_grade_categories(),
            self._client.async_get_attendance_types(),
            self._maybe(free_days_enabled, self._client.async_get_class_free_day_types),
        )
        results = await asyncio.gather(
            *(self._limited(request) for request in requests), return_exceptions=True
        )
        payloads = {
            label: self._degrade_reference_result(label, result)
            for label, result in zip(REFERENCE_DATA_ENDPOINT_LABELS, results, strict=True)
        }
        self._apply_reference_payloads(payloads)
        if self._kindergarten_lid is not None:
            await self._async_refresh_kindergarten_reference_data(payloads["Teachers"])
        self._check_school_year_rollover()
        await self._async_refresh_student_number()
        self._reference_data_fetched_at = now
        return True

    async def _async_resolve_missing_lookups(
        self, core_payloads: tuple[Any, ...], reference_refreshed: bool
    ) -> None:
        """Ask for the grade categories / attendance types again in the same
        cycle when a grade or attendance record points at an id the cached
        lookup doesn't have (a category the teacher just created) - they are
        otherwise refreshed once a day with the rest of the reference data.

        Not repeated for ids Librus itself didn't know when last asked - one
        refetch that didn't find them is enough, they wait for the daily
        refresh (asking hourly cost a request an hour for an id the
        endpoint may never list) - nor right after the daily refresh just
        fetched them. A failed request is retried the next cycle; until then its
        label counts as failed this cycle, so the absences tracker doesn't
        record absences of a type it can't see yet."""
        now = dt_util.utcnow()
        checks = (
            (
                "Grades/Categories",
                _referenced_ids(
                    core_payloads[_CORE_PAYLOAD_LABELS.index("Grades")], "Grades", "Category"
                ),
                self._client.async_get_grade_categories,
            ),
            (
                "Attendances/Types",
                _referenced_ids(
                    core_payloads[_CORE_PAYLOAD_LABELS.index("Attendances")], "Attendances", "Type"
                ),
                self._client.async_get_attendance_types,
            ),
        )
        for label, referenced, factory in checks:
            missing = referenced - set(self._lookup_map(label))
            if reference_refreshed:
                if label not in self._failed_this_cycle:
                    self._lookup_refetched_at[label] = now
                    self._unresolved_lookup_ids[label] = missing
                continue
            if not missing:
                continue
            asked = self._lookup_refetched_at.get(label)
            if (
                asked is not None
                and missing <= self._unresolved_lookup_ids.get(label, set())
                and now - asked < _DAILY
            ):
                continue
            try:
                result: dict[str, Any] | BaseException = await self._limited(factory())
            except LibrusError as err:
                result = err
            payload = self._degrade_reference_result(label, result)
            if isinstance(result, BaseException):
                continue
            if label == "Grades/Categories":
                self._cached_grade_categories = parse_grade_categories(payload)
            else:
                self._cached_attendance_types = parse_attendance_types(payload)
            self._lookup_refetched_at[label] = now
            self._unresolved_lookup_ids[label] = referenced - set(self._lookup_map(label))

    def _lookup_map(self, label: str) -> dict[Any, Any]:
        if label == "Grades/Categories":
            return self._cached_grade_categories
        return self._cached_attendance_types

    def _apply_reference_payloads(self, payloads: dict[str, Any]) -> None:
        """Parse the reference-data responses (keyed by
        REFERENCE_DATA_ENDPOINT_LABELS) into the name lookups. Also used to
        rebuild them from the saved responses when Librus is down at start.
        A disabled toggle's payload is `{}` (via `_maybe`), which every
        parser treats the same as a genuinely empty account."""

        def payload(label: str) -> dict[str, Any]:
            return payloads.get(label) or {}

        self._cached_subjects = parse_id_name_map(payload("Subjects"), ("Subjects",))
        # Also by LID (`AccountId`) - the new descriptive grading names its
        # teachers that way, like the kindergarten timetable. A new dict (see
        # _apply_kindergarten_payloads).
        self._cached_teachers = {
            **parse_id_name_map(payload("Teachers"), ("Users", "Teachers")),
            **parse_kindergarten_teachers(payload("Teachers")),
        }
        if payload("GradingSystem"):
            self._cached_grading_system = parse_grading_system(payload("GradingSystem"))
        self._cached_classrooms = parse_id_name_map(payload("Classrooms"), ("Classrooms",))
        self._cached_lesson_subjects = parse_lesson_subjects(payload("Lessons"))
        self._cached_school = parse_school(payload("Schools"))
        self._cached_class = parse_class(payload("Classes"))
        self._cached_homework_categories = parse_id_name_map(
            payload("HomeworkCategories"), ("Categories",)
        )
        # ClassFreeDays lists every class in the school - the library keeps
        # the student's class only (unknown class, e.g. a kindergarten
        # group: everything).
        # A class entry has no name of its own - it's named after its type.
        self._cached_free_days = parse_free_days(
            payload("SchoolFreeDays"), "SchoolFreeDays"
        ) + parse_free_days(
            payload("ClassFreeDays"),
            "ClassFreeDays",
            class_id=self._cached_class.id if self._cached_class else None,
            type_names=parse_free_day_types(payload("ClassFreeDays/Types")),
        )
        self._cached_note_categories = parse_id_name_map(
            payload("NoteCategories"), ("Categories",)
        )
        self._cached_behaviour_grade_categories = parse_id_name_map(
            payload("BehaviourGradeCategories"), ("Categories",)
        )
        if "Units" in payloads:
            self.point_grades_enabled = point_grades_enabled(payload("Units"))
        self._cached_text_grade_categories = parse_text_grade_categories(
            payload("TextGradeCategories")
        )
        self._cached_homework_assignment_categories = parse_id_name_map(
            payload("HomeworkAssignmentCategories"), ("Categories",)
        )
        self._cached_grade_categories = parse_grade_categories(payload("Grades/Categories"))
        self._cached_attendance_types = parse_attendance_types(payload("Attendances/Types"))

    async def _async_get_point_grades(self) -> list[PointGradeData]:
        """Point grades with their categories (maximum, weight). Skipped
        when Units says the school doesn't grade in points, and asked at most
        hourly while Units hasn't said either way (most schools don't use
        them). The categories are a lookup like the grade categories: once a
        day, and in the same cycle when a point grade points at a category
        the saved copy doesn't have - after one such refetch that didn't
        find it either, daily again. A failure keeps the last good copy,
        like any optional endpoint."""
        if self.point_grades_enabled is False:
            return []
        grades_label, categories_label = _POINT_GRADE_LABELS
        grades_payload = await self._async_optional(
            grades_label,
            self._client.async_get_point_grades,
            every=None if self.point_grades_enabled else _HOURLY,
        )
        referenced = _referenced_ids(grades_payload, "Grades", "Category")
        missing = referenced - set(
            parse_point_grade_categories(self._last_good.get(categories_label) or {})
        )
        every = (
            _DAILY
            if not missing or missing <= self._unresolved_lookup_ids.get(categories_label, set())
            else None
        )
        categories_payload = await self._async_optional(
            categories_label, self._client.async_get_point_grade_categories, every=every
        )
        categories = parse_point_grade_categories(categories_payload)
        if categories_label not in self._failed_this_cycle:
            self._unresolved_lookup_ids[categories_label] = referenced - set(categories)
        # The comments only once a point grade points at one (most point
        # grades have none), then like the other comment lookups.
        comments_payload: dict[str, Any] = {}
        if _referenced_comment_ids(grades_payload):
            comments_payload = await self._async_get_comments(
                _POINT_GRADE_COMMENTS_LABEL,
                self._client.async_get_point_grade_comments,
                grades_payload,
            )
        return parse_point_grades(
            grades_payload, categories, parse_comment_text_map(comments_payload)
        )

    async def _async_get_descriptive_grade_lookups(
        self, core_payloads: tuple[dict[str, Any], ...]
    ) -> dict[str, dict[str, Any]]:
        """Comments and skill names for the descriptive grades - skipped
        entirely when the student has none. The comments like the other
        comment lookups (when a grade points at one the saved copy doesn't
        have, otherwise once a day), the skills once a day.
        The skills list holds the whole school's skills (~330 KB, seen
        live), so only id + name are kept."""
        payload = core_payloads[_CORE_PAYLOAD_LABELS.index("DescriptiveGrades")]
        if not (payload or {}).get("Grades"):
            return {}

        async def skill_names() -> dict[str, Any]:
            skills = (await self._client.async_get_descriptive_grade_skills()).get("Skills")
            return {
                "Skills": [
                    {"Id": item.get("Id"), "Name": item.get("Name")}
                    for item in skills or []
                    if isinstance(item, dict)
                ]
            }

        return {
            "DescriptiveGrades/Comments": await self._async_get_comments(
                "DescriptiveGrades/Comments",
                self._client.async_get_descriptive_grade_comments,
                payload,
            ),
            "DescriptiveGrades/Skills": await self._async_optional(
                "DescriptiveGrades/Skills", skill_names, every=_DAILY
            ),
        }

    @property
    def extra_activity_kinds(self) -> tuple[str, ...]:
        """The kinds of activities outside the timetable switched on in the
        options (`EXTRA_ACTIVITY_KINDS`; all of them by default)."""
        if self.config_entry is None:
            return EXTRA_ACTIVITY_KINDS
        chosen = self.config_entry.options.get(CONF_EXTRA_ACTIVITIES, DEFAULT_EXTRA_ACTIVITIES)
        if not isinstance(chosen, (list, tuple)):
            return EXTRA_ACTIVITY_KINDS
        return tuple(kind for kind in EXTRA_ACTIVITY_KINDS if kind in chosen)

    async def _async_get_extra_activities(self, week_start: date) -> dict[str, dict[str, Any]]:
        """This week's and next week's activities outside the timetable
        (issue #23), one request per kind switched on, at most once an hour
        - and at once when a new week starts. A kind switched off is not
        asked for; a school without the module answers with a refusal,
        which counts as "none"."""
        kinds = self.extra_activity_kinds
        same_range = self._extra_activities_from == week_start
        payloads: dict[str, dict[str, Any]] = {}
        for kind, label in EXTRA_ACTIVITY_ENDPOINTS.items():
            if kind not in kinds:
                payloads[label] = self._degrade_optional_payload(label, {})
                continue
            # Hourly while the school has some; every few hours while it has
            # none (most schools never do) or refuses the module.
            empty = not parse_extra_activities(self._last_good.get(label) or {}, kind)
            payloads[label] = await self._async_optional(
                label,
                partial(
                    self._client.async_get_extra_activities,
                    kind,
                    week_start,
                    week_start + timedelta(days=13),
                ),
                every=(_SLOW_REFRESH if empty else _HOURLY) if same_range else None,
            )
        if not any(label in self._failed_this_cycle for label in payloads):
            self._extra_activities_from = week_start
        return payloads

    def _extra_activities_from_payloads(self, extras: dict[str, Any]) -> list[ExtraActivityData]:
        kinds = self.extra_activity_kinds
        result = [
            activity
            for kind, label in EXTRA_ACTIVITY_ENDPOINTS.items()
            if kind in kinds
            for activity in parse_extra_activities(extras.get(label) or {}, kind)
        ]
        result.sort(key=lambda activity: (activity.date or "", activity.hour_from or ""))
        return result

    async def _async_fetch_extra_week(self, week_start: date) -> list[ExtraActivityData] | None:
        """One on-demand week's activities outside the timetable, or None
        when a kind couldn't be read (the last copy is kept then). A refused
        kind (the school doesn't have it) counts as none."""
        # Kinds the poll found refused (the school doesn't have the module)
        # aren't asked for every browsed week; the others in parallel.
        kinds = [
            kind
            for kind in self.extra_activity_kinds
            if EXTRA_ACTIVITY_ENDPOINTS.get(kind) not in self._refused_modules
        ]
        answers = await asyncio.gather(
            *(
                self._client.async_get_extra_activities(
                    kind, week_start, week_start + timedelta(days=6)
                )
                for kind in kinds
            ),
            return_exceptions=True,
        )
        result: list[ExtraActivityData] = []
        for kind, answer in zip(kinds, answers, strict=True):
            if isinstance(answer, LibrusError):
                if _is_module_refusal(answer):
                    continue
                _LOGGER.debug(
                    "Activities outside the timetable (%s) for the week starting %s: %s",
                    kind,
                    week_start,
                    answer,
                )
                return None
            if isinstance(answer, BaseException):
                raise answer
            result.extend(parse_extra_activities(answer, kind))
        return result

    def extra_activities_between(self, start: date, end: date) -> list[ExtraActivityData]:
        """Activities outside the timetable dated `start`..`end` (both
        included): the polled two weeks from the data, other weeks from the
        on-demand cache (filled with their timetable weeks)."""
        found: dict[str, ExtraActivityData] = {}
        polled = self.data.extra_activities if self.data is not None else []
        cached = (activity for activities, _ in self._extra_week_cache.values() for activity in activities)
        for activity in (*polled, *cached):
            if activity.date and start.isoformat() <= activity.date <= end.isoformat():
                found.setdefault(f"{activity.kind}:{activity.id}", activity)
        return sorted(found.values(), key=lambda a: (a.date or "", a.hour_from or ""))

    async def _async_get_partial_grades(self) -> dict[str, dict[str, Any]]:
        """Grades from the new descriptive grading some schools use for
        grade 1 from 2026 (a POST per cycle, CONFIRMED reachable on a grade 7
        parent account, empty there). The child's LID is looked up once a
        day, the LID -> subject lookup only when there are grades. A 403/404
        (an account without the module) counts as "no grades"."""
        if not self._feature_enabled(
            CONF_DESCRIPTIVE_GRADES_ENABLED, DEFAULT_DESCRIPTIVE_GRADES_ENABLED
        ):
            return {}

        async def student() -> dict[str, Any]:
            # A refused lookup is an answer too ("no LID"), kept for the
            # day like any other - not retried on every poll. Anything else
            # (a dead session, a timeout, a 5xx) is not an answer: it
            # propagates, so _async_optional keeps the last good LID and
            # asks again next cycle instead of hiding the grades for a day.
            try:
                token = extract_token_user_identifier(await self._client.async_get_token_info())
                if not token:
                    return {"student": None}
                return {
                    "student": extract_student_identifier(
                        await self._client.async_get_user_info(token)
                    )
                }
            except (LibrusSessionExpiredError, LibrusUnexpectedResponseError) as err:
                status = getattr(err, "status_code", None)
                if status in (403, 404) or (
                    isinstance(err, LibrusUnexpectedResponseError) and status == 401
                ):
                    return {"student": None}
                raise

        lid = (await self._async_optional("StudentIdentifier", student, every=_DAILY)).get(
            "student"
        )
        if not lid:
            return {}

        async def grades() -> dict[str, Any]:
            try:
                return await self._client.async_get_partial_grades(lid)
            except (LibrusSessionExpiredError, LibrusUnexpectedResponseError) as err:
                status = getattr(err, "status_code", None)
                if status in (403, 404) or (
                    isinstance(err, LibrusUnexpectedResponseError) and status in (401, 405)
                ):
                    return {"data": []}
                raise

        # Most accounts never have any: then asked once an hour, not every cycle.
        had_grades = bool((self._last_good.get("PartialGrades") or {}).get("data"))
        payload = await self._async_optional(
            "PartialGrades", grades, every=None if had_grades else _HOURLY
        )
        if not payload.get("data"):
            return {"PartialGrades": payload}
        return {
            "PartialGrades": payload,
            "Auth/Subjects": await self._async_optional(
                "Auth/Subjects", self._client.async_get_auth_subjects, every=_DAILY
            ),
        }

    def _recent_text_grade(self, today: date) -> bool:
        """A text grade added in the last two days (the teacher may still
        add more for the same piece of work)."""
        data = self.data
        if data is None:
            return False
        since = (today - timedelta(days=2)).isoformat()
        return any(
            (grade.add_date or grade.date or "")[:10] >= since for grade in data.text_grades
        )

    def _stretch(self, every: timedelta | None) -> timedelta | None:
        """`every` for an endpoint asked at most hourly-ish, made
        _SLOW_REFRESH at night (22-06) and on a day without lessons -
        teachers don't post then, and these were asked 24 times a day.
        Every-cycle endpoints (None) and longer gaps stay as they are; the
        smart polling option itself doesn't matter here."""
        if every is None or every >= _SLOW_REFRESH:
            return every
        # Imported here: school_day -> ai_summary -> coordinator.
        from .school_day import school_days  # noqa: PLC0415

        now = dt_util.now()
        if now.hour >= SMART_POLLING_NIGHT_START or now.hour < SMART_POLLING_NIGHT_END:
            return _SLOW_REFRESH
        days = school_days(self.data, self.memo_owner)
        # A day off only counts when the timetable is known at all: without
        # one (not published, a kindergarten) every day would look free.
        if days and now.date() not in days:
            return _SLOW_REFRESH
        return every

    async def _async_optional(
        self, label: str, factory: Any, *, every: timedelta | None = None
    ) -> dict[str, Any]:
        """One optional endpoint's payload: the last good copy on failure,
        and with `every`, the cached copy until it's that old (endpoints
        that change a few times a day, not every cycle; stretched at night
        and on days off - see `_stretch`)."""
        every = self._stretch(every)
        fetched = self._fetched_at.get(label)
        if (
            every is not None
            and fetched is not None
            and label in self._last_good
            and dt_util.utcnow() - fetched < every
        ):
            return self._last_good[label]
        try:
            result: dict[str, Any] | BaseException = await self._limited(factory())
        except LibrusError as err:
            result = err
        payload = self._degrade_optional_payload(label, result)
        if not isinstance(result, BaseException):
            self._fetched_at[label] = dt_util.utcnow()
        return payload

    async def _limited(self, request: Awaitable[_T]) -> _T:
        """Await one Synergia request within the shared `_request_limit`.
        Only around single requests (or one factory's own short chain) -
        never around something that waits for the limit itself."""
        async with self._request_limit:
            return await request

    async def async_download_attachment(self, attachment_id: str, message_id: str) -> Any:
        """Download one message attachment for the attachment view
        (attachment_view.py), with the same one-retry Wiadomości recovery as
        `async_fetch_message`. Doesn't open (mark read) the message."""
        assert self.config_entry is not None
        seen = self._login_count
        try:
            return await self._client.async_download_message_attachment(attachment_id, message_id)
        except LibrusSessionExpiredError:
            await self._async_relogin(seen)
            self._messages_bootstrapped = False
            self._messages_available = await self._client.async_bootstrap_messages()
            self._messages_bootstrapped = True
            return await self._client.async_download_message_attachment(attachment_id, message_id)

    async def async_download_homework_attachment(self, attachment_id: str) -> Any:
        """Download one homework-assignment attachment for the attachment
        view. Lives on the main Synergia session, so a rejected session gets
        one forced relogin + retry, like `async_fetch_timetable_week`."""
        assert self.config_entry is not None
        seen = self._login_count
        try:
            return await self._client.async_download_homework_attachment(attachment_id)
        except LibrusSessionExpiredError:
            await self._async_relogin(seen)
            return await self._client.async_download_homework_attachment(attachment_id)

    async def async_download_school_file(self, file_id: str) -> Any:
        """Download one school document (by its SchoolFiles id) for the
        attachment view, with one forced relogin + retry like the homework
        files. An unknown id is reported as not found."""
        assert self.config_entry is not None
        files = self.data.school_files if self.data else []
        path = next((f.download_path for f in files if str(f.id) == file_id), None)
        if not path:
            raise LibrusUnexpectedResponseError(
                f"Unknown school document {file_id}", status_code=404
            )
        seen = self._login_count
        try:
            return await self._client.async_download_school_file(path)
        except LibrusSessionExpiredError:
            await self._async_relogin(seen)
            return await self._client.async_download_school_file(path)

    async def _async_get_justifications(self) -> list[JustificationData]:
        """The parent's submitted absence justifications, at most once an
        hour (a status changes when a teacher gets to it, not by the
        minute). A failure keeps the last good copy, like any optional
        endpoint."""
        return parse_justifications(
            await self._async_optional(
                "Justifications", self._client.async_get_justifications, every=_HOURLY
            )
        )

    def _saved_point_grades(self) -> list[PointGradeData]:
        grades_label, categories_label = _POINT_GRADE_LABELS
        return parse_point_grades(
            self._last_good.get(grades_label) or {},
            parse_point_grade_categories(self._last_good.get(categories_label) or {}),
            parse_comment_text_map(self._last_good.get(_POINT_GRADE_COMMENTS_LABEL) or {}),
        )

    async def _async_refresh_student_number(self) -> None:
        """Read the class register number: `Users/{Me.Account.UserId}
        .ClassRegisterNumber` in JSON, falling back to Synergia's informacja
        web page. A failure keeps the last known number and is tracked like
        any other optional endpoint."""
        if self._kindergarten_lid is not None:
            return
        # The student's own Users record carries ClassRegisterNumber in JSON
        # (confirmed live 2026-10-07); the web page is the fallback.
        user_id = ((self._last_good.get("Me") or {}).get("Me") or {}).get("Account", {}).get("UserId")
        if user_id:
            try:
                number = parse_user_class_register_number(
                    await self._limited(self._client.async_get_user(user_id))
                )
            except LibrusError as err:
                _LOGGER.debug("Student Users record fetch failed (non-fatal): %s", err)
                number = None
            if number is not None:
                self.student_number_from_librus = number
                self._note_optional_endpoint_recovery(STUDENT_INFO_LABEL)
                return
        try:
            page = await self._limited(self._client.async_get_student_info_page())
        except LibrusError as err:
            _LOGGER.debug("Student info page fetch failed (non-fatal): %s", err)
            self._note_optional_endpoint_failure(STUDENT_INFO_LABEL)
            return
        self._note_optional_endpoint_recovery(STUDENT_INFO_LABEL)
        number = parse_student_number(page)
        if number is not None:
            self.student_number_from_librus = number

    async def _async_refresh_kindergarten_reference_data(
        self, teachers_payload: dict[str, Any]
    ) -> None:
        """Merge kindergarten lookups into the ordinary ones (PR #8's
        findings from Synergia's web UI): activity types act as subjects,
        `Auth/Classrooms` identifiers map to room symbols, teachers match
        `Users[].AccountId` (the LIDs in `timetableEntries[].teachers`), and
        the child's group stands in for the class."""
        group_id = self._kindergarten_group_id
        results = await asyncio.gather(
            self._limited(self._client.async_get_kindergarten_activity_types()),
            self._limited(self._client.async_get_kindergarten_classrooms()),
            self._limited(
                self._maybe(
                    group_id is not None,
                    lambda: self._client.async_get_kindergarten_group(group_id),
                )
            ),
            return_exceptions=True,
        )
        activity_payload, classrooms_payload, group_payload = (
            self._degrade_reference_result(label, result)
            for label, result in zip(
                ("Kindergarten/ActivityTypes", "Kindergarten/Classrooms", "Kindergarten/Group"),
                results,
            )
        )
        self._apply_kindergarten_payloads(
            activity_payload, classrooms_payload, group_payload, teachers_payload
        )

    def _apply_kindergarten_payloads(
        self,
        activity_payload: dict[str, Any],
        classrooms_payload: dict[str, Any],
        group_payload: dict[str, Any],
        teachers_payload: dict[str, Any],
    ) -> None:
        """Merge the kindergarten lookups into new dicts, never into the
        current ones: those are the very dicts the last LibrusData holds, and
        updating them in place changed the published data under the entities
        (and made it compare equal to the next cycle's)."""
        self._cached_subjects = {
            **self._cached_subjects,
            **parse_kindergarten_activity_types(activity_payload),
        }
        self._cached_classrooms = {
            **self._cached_classrooms,
            **parse_kindergarten_classrooms(classrooms_payload),
        }
        self._cached_teachers = {
            **self._cached_teachers,
            **parse_kindergarten_teachers(teachers_payload),
        }
        group = parse_kindergarten_group(group_payload)
        if group is not None:
            self._cached_class = group

    # How long past the cached Class record's own `end_school_year` date
    # before flagging it as possibly stale - generous on purpose. The
    # coordinator already re-fetches `Classes` every 24h (see above), so
    # this normally self-heals well within a day of the real school year
    # rolling over; this only fires if Librus itself hasn't published a new
    # Class record in over a month, which is worth a nudge to reload rather
    # than silently showing a school year that ended a month ago forever.
    _SCHOOL_YEAR_ROLLOVER_GRACE = timedelta(days=30)

    def _check_school_year_rollover(self) -> None:
        """Raise (or clear) the "school year rollover" repair issue based on
        whether the cached `ClassData.end_school_year` is well in the past.
        Called every time `_cached_class` is freshly refetched (i.e. at
        most once a day) - see `_async_refresh_reference_data`."""
        if self.config_entry is None:
            return
        issue_id = school_year_issue_id(self.config_entry.entry_id)
        end_school_year = self._cached_class.end_school_year if self._cached_class else None
        end_date: date | None = None
        if end_school_year:
            try:
                end_date = date.fromisoformat(end_school_year[:10])
            except ValueError:
                end_date = None
        if end_date is not None and dt_util.now().date() - end_date >= self._SCHOOL_YEAR_ROLLOVER_GRACE:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_SCHOOL_YEAR_ROLLOVER,
                translation_placeholders={"end_date": end_school_year},
                data={"entry_id": self.config_entry.entry_id},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    async def _async_bootstrap_and_fetch_primary_messages(
        self,
    ) -> tuple[int, dict[str, int], list[MessageData]]:
        """Ensure the Wiadomości session is bootstrapped (respecting
        `_messages_bootstrapped` - skipped if already done this login), then
        fetch the primary inbox/unread-count data. Raises `LibrusError` on
        ANY genuine failure (bootstrap or fetch) so the caller can retry;
        does NOT set `_messages_bootstrapped = False` itself on failure -
        that's the caller's call to make (it needs to happen exactly once
        across a normal-attempt-then-retry pair, not once per attempt).

        A clean `async_bootstrap_messages() == False` (module not enabled
        for this school) is NOT an error - sets `_messages_available =
        False` and returns an empty result instead of raising, same as
        always."""
        now = dt_util.utcnow()
        recheck = not self._messages_available and (
            self._messages_denials < _MESSAGES_QUICK_RECHECKS
            or self._messages_recheck_at is None
            or now >= self._messages_recheck_at
        )
        if not self._messages_bootstrapped or recheck:
            self._messages_bootstraps += 1
            self._messages_available = await self._client.async_bootstrap_messages()
            self._messages_bootstrapped = True
            if self._messages_available:
                self._messages_denials = 0
            else:
                self._messages_denials += 1
                self._messages_recheck_at = now + _HOURLY
        if not self._messages_available:
            return 0, {}, []
        # The unread counts every cycle; the inbox list only when its count
        # changed, or the copy is an hour old (see _reusable_mailbox_list).
        unread_count, unread_by_mailbox, _ = parse_messages(
            await self._client.async_get_unread_messages_count(), {}
        )
        inbox = self._reusable_mailbox_list("inbox", unread_count)
        if inbox is None:
            inbox = parse_message_list(await self._client.async_get_messages(limit=self.messages_limit), "inbox")
            self._remember_mailbox_list("inbox", unread_count, inbox)
        return unread_count, unread_by_mailbox, inbox

    def _reusable_mailbox_list(self, box: str, count: int | None) -> list[MessageData] | None:
        """The last list of a mailbox, when it can stand in for a new
        request: the mailbox's unread count is the same as when it was
        fetched (a new message raises it, reading one lowers it) and it is
        less than _MESSAGE_LIST_MAX_AGE old. `count` is None for a mailbox
        without one (outbox): then only the age decides. None = fetch."""
        fetched = self._mailbox_fetched_at.get(box)
        if (
            fetched is None
            or box not in self._mailbox_lists
            or self._mailbox_counts.get(box) != count
            or dt_util.utcnow() - fetched >= _MESSAGE_LIST_MAX_AGE
        ):
            return None
        return list(self._mailbox_lists[box])

    def _remember_mailbox_list(
        self, box: str, count: int | None, messages: list[MessageData]
    ) -> None:
        self._mailbox_lists[box] = list(messages)
        self._mailbox_counts[box] = count
        self._mailbox_fetched_at[box] = dt_util.utcnow()

    def _forget_mailbox_list(self, box: str) -> None:
        """Drop a mailbox's cached list so the next cycle fetches it again
        (the archive is otherwise read once a day)."""
        self._mailbox_lists.pop(box, None)
        self._mailbox_counts.pop(box, None)
        self._mailbox_fetched_at.pop(box, None)
        if box == ARCHIVE_MAILBOX:
            self._archive_fetched_at = None

    async def _async_get_messages(
        self,
    ) -> tuple[
        int,
        dict[str, int],
        list[MessageData],
        list[MessageData],
        list[MessageData],
        list[MessageData],
    ]:
        """Fetch unread counts (per mailbox) + a recent-messages preview
        from the separate Wiadomości subsystem - inbox (full, as ever),
        plus full CONTENT (not just counts) for "substitutions", "alerts"
        and "justifications", the secondary mailboxes most worth actually
        reading rather than just knowing a count for. "justifications" was
        added 2026-09-06 (user request: "usprawiedliwienia") on the
        strength of the SAME architecture already confirmed for
        substitutions/alerts - all of these are sibling keys in one
        unread-count response, and share the identical
        `{mailbox}/messages` list endpoint, so this is a low-risk extension
        of a pattern already proven, not a new guess. UNVERIFIED: whether a
        submitted justification's accept/reject status is actually visible
        in this mailbox's message content, or only the school's own
        response text - first real submission will confirm.

        Bootstraps the dedicated session cookie once per login (not every
        cycle). Some schools don't have this Librus module enabled at all -
        that's a normal, non-fatal outcome (`async_bootstrap_messages`
        returns False, checked via the "Brak dostępu" marker), not an error.
        Any other failure here is also non-fatal - messages are a bonus
        feature, not core data, and must never fail the whole update cycle.

        BUG FIX (live feedback, 2026-09-23 - "też tak kurwa mam", reproduced
        on the maintainer's own account too): `_messages_bootstrapped` used
        to only ever get set `True`, never back to `False` - so once EITHER
        the bootstrap call OR the primary fetch below raised a real
        `LibrusError`, messages stayed silently empty FOREVER, confirmed
        live via a real account's own `last_reported` advancing on schedule
        while `last_updated` stayed frozen on the stale empty result. Only
        a full HA restart/reload cleared it. Fixed by resetting the flag on
        failure so the NEXT cycle gets a fresh bootstrap attempt.

        BUG FIX #2 (same day, same live account, confirmed by direct
        repeated observation): fixing #1 alone still left a real, visible
        gap - the dedicated wiadomosci.librus.pl session turned out to die
        far more often than expected (repeatedly, well within an hour, on
        a real account - unlike the main Synergia session's own ~20h
        lifetime), so "retry next cycle" meant the sensor could sit empty
        for however long the poll interval is. The main session has had an
        IMMEDIATE same-cycle retry for this exact class of problem since
        v0.4.2 (forced relogin + retry once, before ever surfacing a gap to
        the user) - messages never got the equivalent. `_async_bootstrap_
        and_fetch_primary` below is now called up to twice in a row: once
        normally, once more immediately if that raised, mirroring the main
        session's own proven pattern instead of waiting out a whole poll
        cycle.
        """
        if self.config_entry is not None and not self.config_entry.options.get(
            CONF_MESSAGES_ENABLED, DEFAULT_MESSAGES_ENABLED
        ):
            # Turned off in the options flow - don't bootstrap the separate
            # wiadomosci.librus.pl session or make any messages calls.
            self._messages_available = False
            return _NO_MESSAGES

        try:
            unread_count, unread_by_mailbox, inbox_messages = (
                await self._async_bootstrap_and_fetch_primary_messages()
            )
        except LibrusError:
            _LOGGER.debug(
                "Messages primary fetch failed - retrying immediately with a "
                "fresh bootstrap before giving up for this cycle",
                exc_info=True,
            )
            # Same "force a fresh attempt, retry once, never more than once
            # per cycle" shape as _async_update_data's own recovery for the
            # main session - the dedicated wiadomosci session may have died
            # independently of it.
            self._messages_retries += 1
            self._messages_bootstrapped = False
            try:
                unread_count, unread_by_mailbox, inbox_messages = (
                    await self._async_bootstrap_and_fetch_primary_messages()
                )
            except LibrusError:
                _LOGGER.debug("Messages primary fetch failed again after retry (non-fatal)", exc_info=True)
                self._note_optional_endpoint_failure("Messages")
                # Still leave a fresh bootstrap scheduled for NEXT cycle too,
                # in case this keeps failing beyond just one retry.
                self._messages_bootstrapped = False
                if self._last_messages is None:
                    return _NO_MESSAGES
                # The last good counts and lists, not 0 and empty lists: a
                # failed fetch (the Wiadomości session dies often) used to
                # show "0 unread" until the next cycle.
                self.fallback_sections.add("Messages")
                return self._last_messages
        if not self._messages_available:
            if self._last_messages is not None and self._messages_denials < _MESSAGES_QUICK_RECHECKS:
                # A "no access" answer mid-run, while it is still being
                # rechecked every cycle (often a session being replaced at
                # that moment): the last messages, not an unavailable sensor
                # for a cycle. Only a repeated answer clears them.
                self.fallback_sections.add("Messages")
                self._failed_this_cycle.add("Messages")
                return self._last_messages
            self._last_messages = None
            return _NO_MESSAGES
        self._note_optional_endpoint_recovery("Messages")

        # BUG FIX (2026-09-06, found live): the secondary mailboxes used to
        # be fetched in the SAME asyncio.gather() as the inbox -
        # asyncio.gather() fails as a whole the moment ANY one of its
        # awaitables raises, so a failure fetching a bonus mailbox wiped
        # out the otherwise-working inbox/unread-count data too (confirmed
        # live in v0.4.13). They're fetched separately, and each one on its
        # own (return_exceptions), so one mailbox can't empty the others.
        # A 404 means this account doesn't have that mailbox (confirmed
        # live for alerts/substitutions on some accounts) - empty, not a
        # failure.
        secondary = await self._async_get_secondary_mailboxes(
            ("substitutions", "alerts", "justifications", "outbox"), unread_by_mailbox
        )
        await self._async_refresh_archived_messages()
        if "outbox" not in self._failed_mailboxes:
            await self._async_refresh_read_receipts(secondary["outbox"])

        self._last_messages = (
            unread_count,
            unread_by_mailbox,
            inbox_messages,
            secondary["substitutions"],
            secondary["alerts"],
            secondary["justifications"],
            secondary["outbox"],
            list(self._archived_messages),
        )
        return self._last_messages

    async def _async_get_secondary_mailboxes(
        self, mailboxes: tuple[str, ...], unread_by_mailbox: dict[str, int]
    ) -> dict[str, list[MessageData]]:
        """The other mailboxes' lists. A mailbox the account doesn't have
        (404) is asked again only once a day - it stays in
        `missing_mailboxes` meanwhile, so the Messages card keeps hiding it.
        A list is reused while the mailbox's unread count is unchanged and
        the copy is under an hour old (outbox has no count: hourly)."""
        now = dt_util.utcnow()
        messages: dict[str, list[MessageData]] = {}
        to_fetch: list[str] = []
        for box in mailboxes:
            probed = self._mailbox_probed_at.get(box)
            if (
                box in self.missing_mailboxes
                and probed is not None
                and now - probed < _MISSING_MAILBOX_RECHECK
            ):
                messages[box] = []
                continue
            count = unread_by_mailbox.get(box)
            reused = self._reusable_mailbox_list(box, count)
            if reused is not None:
                messages[box] = reused
                continue
            to_fetch.append(box)
        results = await asyncio.gather(
            *(self._client.async_get_messages(mailbox=box, limit=self.messages_limit) for box in to_fetch),
            return_exceptions=True,
        )
        failed = False
        self._failed_mailboxes = set()
        for box, result in zip(to_fetch, results, strict=True):
            if isinstance(result, LibrusUnexpectedResponseError) and result.status_code == 404:
                messages[box] = []
                self.missing_mailboxes.add(box)
                self._mailbox_probed_at[box] = now
                self._mailbox_lists.pop(box, None)
            elif isinstance(result, BaseException):
                if not isinstance(result, LibrusError):
                    raise result
                _LOGGER.debug("Mailbox %s fetch failed (non-fatal)", box, exc_info=result)
                # Its last list, not an empty one (an outage made a whole
                # mailbox look empty until the next cycle).
                messages[box] = list(self._mailbox_lists.get(box, []))
                self._failed_mailboxes.add(box)
                failed = True
            else:
                messages[box] = parse_message_list(result, box)
                self._remember_mailbox_list(box, unread_by_mailbox.get(box), messages[box])
                self.missing_mailboxes.discard(box)
                self._mailbox_probed_at.pop(box, None)
        if failed:
            self._note_optional_endpoint_failure("Messages/Secondary")
            self.fallback_sections.add("Messages/Secondary")
        else:
            self._note_optional_endpoint_recovery("Messages/Secondary")
        return messages

    async def _async_refresh_read_receipts(self, sent: list[MessageData]) -> None:
        """Who has read the messages you sent (CONFIRMED live 2026-10-09:
        opening a SENT message has no side effect). The newest few sent in
        the last READ_RECEIPT_DAYS days, each at most once an hour, and not
        again once everyone has read it - or once it is known to have no
        recipients listed (`total == 0`, e.g. a message to a whole group),
        which would otherwise be asked for hourly for a month. The due ones
        are asked for together, at most _READ_RECEIPT_CONCURRENCY at once. A
        recipient who has newly read one fires EVENT_MESSAGE_READ; the first
        look at a message only records."""
        now = dt_util.utcnow()
        cutoff = (dt_util.now().date() - timedelta(days=_READ_RECEIPT_DAYS)).isoformat()
        recent = [m for m in sent if (m.send_date or "")[:10] >= cutoff][:_READ_RECEIPT_MESSAGES]
        keep = {m.id for m in recent}
        self.read_receipts = {k: v for k, v in self.read_receipts.items() if k in keep}
        self._receipts_fetched_at = {
            k: v for k, v in self._receipts_fetched_at.items() if k in keep
        }
        due = []
        for message in recent:
            known = self.read_receipts.get(message.id)
            if known and (known["total"] == 0 or known["read"] >= known["total"]):
                continue
            fetched = self._receipts_fetched_at.get(message.id)
            if known and fetched and now - fetched < _receipt_interval(message, now):
                continue
            due.append(message)
        if not due:
            return
        limit = asyncio.Semaphore(_READ_RECEIPT_CONCURRENCY)

        async def fetch(message: MessageData) -> Any:
            async with limit:
                return await self._client.async_get_message("outbox", message.id)

        results = await asyncio.gather(*(fetch(m) for m in due), return_exceptions=True)
        # The student's name from this cycle's Me (stored before the
        # messages are fetched) - `self.data` is still None on the first
        # refresh after a restart, when receipts saved before it can already
        # fire events.
        student = parse_me(self._last_good.get("Me") or {}).display_name
        for message, payload in zip(due, results, strict=True):
            if isinstance(payload, BaseException):
                if not isinstance(payload, LibrusError):
                    raise payload
                _LOGGER.debug("Read receipts fetch failed (non-fatal)", exc_info=payload)
                continue
            full = parse_message(payload, "outbox", message.id)
            if full is None:
                continue
            self._receipts_fetched_at[message.id] = now
            receivers = [
                {"name": r.name, "group": r.group, "read": r.read_date} for r in full.receivers
            ]
            known = self.read_receipts.get(message.id)
            if known is not None:
                before = {r["name"] for r in known["receivers"] if r["read"]}
                for receiver in receivers:
                    if receiver["read"] and receiver["name"] not in before:
                        self.async_fire_event(
                            EVENT_MESSAGE_READ,
                            {
                                "entry_id": self.config_entry.entry_id if self.config_entry else None,
                                "id": message.id,
                                "student": student,
                                "topic": message.topic,
                                "receiver": receiver["name"],
                                "group": receiver["group"],
                                "read_date": receiver["read"],
                                "send_date": message.send_date,
                            },
                        )
            self.read_receipts[message.id] = {
                "receivers": receivers,
                "read": sum(1 for r in receivers if r["read"]),
                "total": len(receivers),
            }

    async def _async_refresh_archived_messages(self) -> None:
        """The archive of past school years barely changes - read it once a
        day. A failure keeps the last list."""
        now = dt_util.utcnow()
        if (
            self._archive_fetched_at is not None
            and now - self._archive_fetched_at < _ARCHIVE_REFRESH_INTERVAL
        ):
            return
        try:
            payload = await self._client.async_get_messages(
                mailbox=ARCHIVE_MAILBOX, limit=self.messages_limit
            )
        except LibrusUnexpectedResponseError as err:
            if err.status_code != 404:
                _LOGGER.debug("Archived messages fetch failed (non-fatal)", exc_info=True)
                return
            payload = {}
            self.missing_mailboxes.add(ARCHIVE_MAILBOX)
        except LibrusError:
            _LOGGER.debug("Archived messages fetch failed (non-fatal)", exc_info=True)
            return
        if payload:
            self.missing_mailboxes.discard(ARCHIVE_MAILBOX)
        self._archived_messages = parse_message_list(payload, ARCHIVE_MAILBOX)
        self._archive_fetched_at = now

    @callback
    def async_fire_event(self, event_type: str, event_data: dict[str, Any]) -> None:
        """Fire one of this integration's bus events - all of them go
        through here (tests/test_events_after_startup.py checks). Until Home
        Assistant has started they are held, then fired in the order they
        came.

        The first refresh runs in async_setup_entry, while Home Assistant
        boots: automations arm their triggers only at the end of the start
        (startup jobs, right before EVENT_HOMEASSISTANT_STARTED) and the
        event entities don't exist yet. So what that refresh found - a grade
        added while HA was off or restarting - was announced to nobody, and
        recorded as seen: never announced again. `starting` holds too
        (`hass.is_running` is already true then, the triggers aren't armed
        yet). Running fires at once, as before - and so does stopping, when
        no start is coming to fire anything held.

        What is held is saved with the tracked state, in the same write as
        the ids it announces. So the entry unloading (a reload, an options
        change), its setup failing or Home Assistant stopping before the
        start has finished doesn't lose it: the next setup restores it and
        fires it once Home Assistant has started."""
        event_data = self._with_device_id(event_data)
        if self.hass.state not in (CoreState.not_running, CoreState.starting):
            self.hass.bus.async_fire(event_type, event_data)
            return
        self._held_events.append((event_type, event_data))
        _LOGGER.debug("Holding %s until Home Assistant has started", event_type)
        self._async_fire_held_when_started()

    @callback
    def _async_fire_held_when_started(self, *, save: bool = True) -> None:
        """Fire what is held once Home Assistant has started - at once if it
        has. Meanwhile it is written with the tracked state (`save` False:
        restored, so the file has it already); one write for a burst, as the
        store builds the data when it writes."""
        if self.hass.state not in (CoreState.not_running, CoreState.starting):
            self._async_fire_held_events()
        elif self._fire_held_at_start is None:
            # Not started yet, so this never calls back right away.
            self._fire_held_at_start = async_at_started(self.hass, self._async_started)
            if save:
                self._schedule_save()

    @callback
    def _async_started(self, _hass: HomeAssistant) -> None:
        """Home Assistant has started: fire what is held a few seconds later.
        Since Home Assistant 2026.7 automations arm their triggers before
        STARTED; older versions arm them in tasks started BY that event,
        which wouldn't be listening yet if the held events went out in the
        same dispatch. The delay costs nothing on newer versions."""
        self._fire_held_at_start = async_call_later(
            self.hass, HELD_EVENTS_DELAY, self._async_fire_held_events_later
        )

    @callback
    def _async_fire_held_events_later(self, _now: datetime) -> None:
        self._async_fire_held_events()

    @callback
    def _async_fire_held_events(self) -> None:
        """Fire what was held, without checking the state again; the next
        write drops the saved copy. An entry already unloading fires
        nothing: its final write leaves them to the next setup."""
        self._fire_held_at_start = None
        if self._closed:
            return
        held, self._held_events = self._held_events, []
        _LOGGER.debug("Home Assistant has started: firing %s held event(s)", len(held))
        for event_type, event_data in held:
            self.hass.bus.async_fire(event_type, self._with_device_id(event_data))
        self._schedule_save()

    def _with_device_id(self, event_data: dict[str, Any]) -> dict[str, Any]:
        """The student's device id in the event data - for the logbook on
        the device page (it matches events by `device_id`), and for
        automations. Events held by an older version get it when fired."""
        if "device_id" in event_data or self.config_entry is None:
            return event_data
        devices = dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.config_entry.entry_id
        )
        if not devices:
            return event_data
        return {**event_data, "device_id": devices[0].id}

    @callback
    def _async_cancel_fire_at_start(self) -> None:
        """The entry unloads, or its setup failed: this coordinator fires
        nothing more. What it holds is left to the next setup, which restores
        it with the ids it announces and fires it once Home Assistant has
        started. async_close_state has written it; after a failed setup the
        list is kept for a write still pending (until that one lands, the
        saved state doesn't have those items as seen, so the retry finds
        them again). A deleted entry's saved state goes with it."""
        if self._fire_held_at_start is not None:
            self._fire_held_at_start()
            self._fire_held_at_start = None
        if self._held_events:
            _LOGGER.debug(
                "Leaving %s held event(s) to the next setup: unloaded before Home "
                "Assistant has started",
                len(self._held_events),
            )

    def _fire_change_events(self, changes: Changes, data: LibrusData) -> None:
        """Fire one bus event per new item the tracker reported.

        Resolved names are included alongside the raw ids so an automation
        (e.g. a notification blueprint) can use {{ trigger.event.data.
        subject }} directly, without its own lookup. `student` (the child's
        name, not the login/parent's - see MeData) is on every event so a
        multi-child household's blueprint can say WHOSE grade/note/etc. this
        is, since one blueprint instance's action runs for every config
        entry that fires the event."""
        base = {
            "entry_id": self.config_entry.entry_id if self.config_entry else None,
            "student": data.me.display_name,
        }

        def fire(event: str, item_id: Any, payload: dict[str, Any]) -> None:
            self.async_fire_event(event, {**base, "id": item_id, **payload})

        def subject_name(subject_id: int | str | None) -> str | None:
            if subject_id is None:
                return None
            return data.subjects.get(subject_id, str(subject_id))

        improves, _ = grade_improvements(data.grades)
        # The subject's average before this cycle's new grades and with them,
        # computed like the subject average sensor (whole year, the selected
        # average mode, the school's grading scale). Several new grades in one
        # subject share the same pair.
        new_ids = {grade.id for grade in changes.grades}
        earlier = [grade for grade in data.grades if grade.id not in new_ids]

        def subject_average(grades: list[GradeData], subject_id: Any) -> float | None:
            if subject_id is None:
                return None
            return calculate_average(
                grades,
                data.grade_categories,
                subject_id=subject_id,
                weighted=self.weighted_average,
                grading=data.grading_system,
            )

        forecast_by_subject: dict[Any, SubjectForecast] | None = None

        def term_fields(grade: GradeData) -> dict[str, Any]:
            # A proposal: the forecast grade it is set against. A semester /
            # year-end grade given: what was proposed.
            nonlocal forecast_by_subject
            if grade.is_semester_proposition or grade.is_final_proposition:
                if forecast_by_subject is None:
                    forecast_by_subject = {
                        f.subject_id: f
                        for f in subject_forecasts(
                            data,
                            dt_util.now().date(),
                            self.grade_thresholds,
                            weighted=self.weighted_average,
                            owner=self.memo_owner,
                            point_thresholds=self.point_grade_thresholds_for(data),
                        )
                    }
                forecast = forecast_by_subject.get(grade.subject_id)
                return {
                    "predicted_grade": forecast.predicted if forecast else None,
                    "forecast_average": forecast.average if forecast else None,
                    # Set only for a subject graded in points (then the
                    # average above is this percentage too).
                    "forecast_percentage": forecast.percentage if forecast else None,
                    "compared_to_forecast": compare_proposal(grade.value, forecast),
                }
            if grade.is_semester or grade.is_final:
                return {"proposed": proposal_for(data, grade)}
            return {}

        for grade in changes.grades:
            fire(
                EVENT_NEW_GRADE,
                grade.id,
                {
                    "subject_id": grade.subject_id,
                    "subject": subject_name(grade.subject_id),
                    "value": grade.value,
                    "teacher": _teacher_name(data, grade.teacher_id),
                    "average_before": subject_average(earlier, grade.subject_id),
                    "average_after": subject_average(data.grades, grade.subject_id),
                    **_grade_event_details(grade, data.grade_categories, improves),
                    **term_fields(grade),
                },
            )
        for notice in changes.announcements:
            fire(
                EVENT_NEW_ANNOUNCEMENT,
                notice.id,
                {"subject": notice.subject, "content": (notice.content or "").strip()[:500]},
            )
        for note in changes.notes:
            fire(
                EVENT_NEW_NOTE,
                note.id,
                {
                    "positive": note.positive,
                    "sentiment": note.sentiment,
                    "teacher": data.teachers.get(note.teacher_id, str(note.teacher_id))
                    if note.teacher_id is not None
                    else None,
                    "text": note.text,
                },
            )
        for message in changes.messages:
            fire(
                EVENT_NEW_MESSAGE,
                message.id,
                {"sender": message.sender_name, "topic": message.topic, "mailbox": "inbox"},
            )
        for homework in changes.agenda:
            fire(
                EVENT_NEW_HOMEWORK,
                homework.id,
                {
                    "subject_id": homework.subject_id,
                    "subject": subject_name(homework.subject_id),
                    "category": data.homework_categories.get(homework.category_id)
                    if homework.category_id is not None
                    else None,
                    "date": homework.date,
                    "content": (homework.content or "")[:200],
                },
            )
        # Real absences only (any non-presence type); `excused` says which.
        for absence in changes.absences:
            absence_type = data.attendance_types[absence.type_id]
            fire(
                EVENT_NEW_ABSENCE,
                absence.id,
                {
                    "date": absence.date,
                    "type": absence_type.name,
                    "excused": absence_type.is_excused_absence,
                    "lesson_no": absence.lesson_no,
                },
            )
        # A lesson on today or a later date that newly turned up cancelled
        # or as a substitution. The id is the tracker's synthetic
        # date|period|kind|subject signature.
        for change in changes.timetable_changes:
            lesson = change.lesson
            day = change.date.isoformat()
            fire(
                EVENT_TIMETABLE_CHANGED,
                f"{day}|{lesson.lesson_no}|{change.kind}|{lesson.subject_id}",
                {
                    "date": day,
                    "lesson_no": lesson.lesson_no,
                    "kind": change.kind,
                    "subject_id": lesson.subject_id,
                    "subject": subject_name(lesson.subject_id),
                    "hour_from": lesson.hour_from,
                    "teacher": _teacher_name(data, lesson.teacher_id),
                    # What the substitution changes: `change` is
                    # substitution / room_change / moved (canceled for a
                    # cancelled lesson), plus the original subject,
                    # teacher, room, date and lesson number.
                    **{
                        ("change" if key == "kind" else key): value
                        for key, value in lesson_change(change.date, lesson, data).items()
                    },
                },
            )

    def _fire_extra_item_events(self, data: LibrusData) -> None:
        """New text, descriptive, point and behaviour grades (as
        EVENT_NEW_GRADE with `kind: text` / `descriptive` / `point` /
        `behaviour`), school trips, school documents and messages in the
        substitutions / alerts / justifications mailboxes (as
        EVENT_NEW_MESSAGE with their `mailbox`) - seeded silently on the
        first sync."""
        entry_id = self.config_entry.entry_id if self.config_entry else None
        student = data.me.display_name
        text_grades = {
            grade.id: {
                "subject_id": grade.subject_id,
                "subject": data.subjects.get(grade.subject_id) if grade.subject_id is not None else None,
                "value": grade.value,
                "teacher": _teacher_name(data, grade.teacher_id),
                "category": grade.category,
                "weight": None,
                "counts_to_average": grade.counts_to_average,
                "comments": [],
                "date": grade.date,
                "semester": grade.semester,
                "kind": "text",
                "improves": None,
            }
            for grade in data.text_grades
        }
        descriptive_grades = {
            grade.id: {
                "subject_id": grade.subject_id,
                "subject": data.subjects.get(grade.subject_id) if grade.subject_id is not None else None,
                "value": grade.value,
                "teacher": _teacher_name(data, grade.teacher_id if grade.teacher_id is not None else grade.teacher_lid),
                # The skill the grade is for - what Synergia shows as its category.
                "category": grade.skill,
                "skill": grade.skill,
                "weight": None,
                "counts_to_average": False,
                "comments": list(grade.comments),
                "date": grade.date or grade.add_date,
                "semester": grade.semester,
                "kind": "descriptive",
                "improves": None,
            }
            for grade in data.descriptive_grades
        }
        # Point grades keep `value` as Librus shows it (the points) and add
        # `points` / `max_points` / `percentage`, so a notification can say
        # "26/30 pkt (86,7%)" without its own category lookup.
        point_grades = {
            grade.id: {
                "subject_id": grade.subject_id,
                "subject": data.subjects.get(grade.subject_id) if grade.subject_id is not None else None,
                "value": grade.value,
                "points": grade.points,
                "max_points": grade.max_points,
                "percentage": grade.percentage,
                "teacher": _teacher_name(data, grade.teacher_id),
                "category": grade.category,
                "weight": grade.weight,
                "counts_to_average": grade.counts_to_average,
                "comments": list(grade.comments),
                "date": grade.add_date,
                "semester": grade.semester,
                "kind": "point",
                "improves": None,
            }
            for grade in data.point_grades
        }
        descriptive_on = self._feature_enabled(
            CONF_DESCRIPTIVE_GRADES_ENABLED, DEFAULT_DESCRIPTIVE_GRADES_ENABLED
        )
        trips = {
            trip.id: {
                "destination": trip.destination,
                "route": trip.route,
                "transport": trip.transport,
                "date_from": trip.date_from,
                "date_to": trip.date_to,
                "coordinator": trip.coordinator,
            }
            for trip in data.school_trips
        }
        files = {
            item.id: {"name": item.name, "added": item.added, "url": school_file_url(item.download_path)}
            for item in data.school_files
        }
        # Latenesses ("Spóźnienie"): a presence kind to Librus, so the
        # library's absence tracking (EVENT_NEW_ABSENCE) skips them. Told
        # apart by the type's name, like everywhere else (is_late_type_name).
        late = {}
        for record in data.attendances:
            kind = data.attendance_types.get(record.type_id)
            if kind is None or not kind.is_presence_kind or not is_late_type_name(kind.name):
                continue
            subject_id = data.lesson_subjects.get(record.lesson_id)
            late[record.id] = {
                "date": record.date,
                "type": kind.name,
                "lesson_no": record.lesson_no,
                "subject_id": subject_id,
                "subject": data.subjects.get(subject_id) if subject_id is not None else None,
            }
        # Behaviour grades ("ocena zachowania"): `value` is the short form
        # ("bdb", or the points "+5"), `name` the full one ("bardzo dobre"),
        # `month` the month it is for. A grade with nothing set yet is left
        # out, so it is announced once it gets a value.
        behaviour_grades = {
            grade.id: {
                "subject_id": None,
                "subject": None,
                "value": grade.display,
                "name": grade.name,
                "points": grade.value if grade.grade_id is None else None,
                "month": behaviour_month(grade),
                "teacher": _teacher_name(data, grade.teacher_id),
                "category": data.behaviour_grade_categories.get(grade.category_id)
                if grade.category_id is not None
                else None,
                "weight": None,
                "counts_to_average": None,
                "comments": list(grade.comments),
                "date": grade.add_date,
                "semester": grade.semester,
                "kind": "behaviour",
                "improves": None,
            }
            for grade in data.behaviour_grades
            if grade.display
        }
        behaviour_on = self._feature_enabled(
            CONF_BEHAVIOUR_GRADES_ENABLED, DEFAULT_BEHAVIOUR_GRADES_ENABLED
        )
        # The other mailboxes (substitutions, alerts, justifications) - same
        # event and fields as the inbox, plus which mailbox it came from.
        mailbox_items = {
            box: {
                message.id: {"sender": message.sender_name, "topic": message.topic, "mailbox": box}
                for message in getattr(data, _MARKABLE_MAILBOXES[box])
            }
            for box in _EVENT_MAILBOXES
        }
        messages_ok = (
            data.messages_available
            and "Messages" not in self._failed_this_cycle
            and "Messages" not in self.fallback_sections
        )
        for kind, event, items in (
            ("text_grades", EVENT_NEW_GRADE, text_grades),
            ("descriptive_grades", EVENT_NEW_GRADE, descriptive_grades),
            ("point_grades", EVENT_NEW_GRADE, point_grades),
            ("behaviour_grades", EVENT_NEW_GRADE, behaviour_grades),
            ("school_trips", EVENT_NEW_SCHOOL_TRIP, trips),
            ("school_files", EVENT_NEW_SCHOOL_DOCUMENT, files),
            ("late", EVENT_NEW_LATE, late),
            *((f"{box}_messages", EVENT_NEW_MESSAGE, mailbox_items[box]) for box in _EVENT_MAILBOXES),
        ):
            if kind.endswith("_messages"):
                box = kind.removesuffix("_messages")
                # Not when the fetch failed, nor while the account doesn't
                # have the mailbox (404): seeding that empty list would
                # announce everything in it once it shows up.
                available = (
                    messages_ok
                    and box not in self._failed_mailboxes
                    and box not in self.missing_mailboxes
                )
                self._known_items[kind] = self._fire_for_new_ids(
                    event,
                    entry_id,
                    self._known_items[kind],
                    items,
                    student=student,
                    available=available,
                )
                continue
            label = {
                "text_grades": "BaseTextGrades",
                "descriptive_grades": "DescriptiveGrades",
                "point_grades": "PointGrades",
                "behaviour_grades": "BehaviourGrades/Points",
                "school_trips": "SchoolTrips",
                "school_files": "SchoolFiles",
                "late": "Attendances",
            }[kind]
            available = label not in self._failed_this_cycle
            if kind == "descriptive_grades":
                # Turned off in the options: no data, so nothing to seed -
                # turning it back on seeds silently instead of announcing
                # every existing grade. Same when the new descriptive
                # grading failed this cycle.
                available = (
                    available and descriptive_on and "PartialGrades" not in self._failed_this_cycle
                )
            elif kind == "point_grades":
                # Not asked when Units says the school doesn't grade in points:
                # seeding that empty list would announce every point grade the
                # day the school turns them on.
                available = available and self.point_grades_enabled is not False
            elif kind == "behaviour_grades":
                # Turned off in the options: nothing fetched, nothing to seed.
                available = available and behaviour_on
            self._known_items[kind] = self._fire_for_new_ids(
                event,
                entry_id,
                self._known_items[kind],
                items,
                student=student,
                available=available,
            )
            if kind in self._known_grades:
                self._fire_grade_change_events(kind, items, data, available=available)

    def grade_edit(self, source: str, grade_id: Any) -> dict[str, Any] | None:
        """The last edit noticed this school year of a grade of one kind
        (see _GRADE_SOURCES): {"changed_at": ISO time, "previous": {field:
        value before the first edit}} - or None for a grade never edited."""
        edit = self._grade_edits.get(source, {}).get(str(grade_id))
        if not edit:
            return None
        return {"changed_at": edit.get("at"), "previous": edit.get("previous") or {}}

    def _prune_seen_for_new_year(self, data: LibrusData) -> None:
        """At a new school year, drop the "already seen" ids of things that
        belong to one school year (grades of every kind, notes, absences,
        latenesses) and are gone from Librus now - they never come back,
        and the sets otherwise grew every year (compared on every refresh,
        written with every save). Ids still in the data stay, so nothing
        is announced again."""
        seen = self._change_tracker.seen
        current: dict[str, set[str]] = {
            "grades": {str(g.id) for g in data.grades},
            "notes": {str(n.id) for n in data.notes},
            "absences": {str(a.id) for a in data.attendances},
        }
        for kind, ids in current.items():
            setattr(seen, kind, getattr(seen, kind) & ids)
        attendance_ids = current["absences"]
        for kind, ids in (
            ("text_grades", {str(g.id) for g in data.text_grades}),
            ("descriptive_grades", {str(g.id) for g in data.descriptive_grades}),
            ("point_grades", {str(g.id) for g in data.point_grades}),
            ("behaviour_grades", {str(g.id) for g in data.behaviour_grades}),
            ("late", attendance_ids),
        ):
            known = self._known_items.get(kind)
            if known is not None:
                self._known_items[kind] = {i for i in known if str(i) in ids}
        self._state_dirty = True

    def _fire_grade_edit_events(self, data: LibrusData) -> None:
        """EVENT_GRADE_CHANGED for the ordinary grades (/Grades), with the
        subject's average before and after, like EVENT_NEW_GRADE."""
        year = data.school_class.begin_school_year if data.school_class else None
        if year and self._known_grades_year and year != self._known_grades_year:
            # A new school year: last year's grades are gone from Librus but
            # weren't deleted - forget them and seed again, quietly.
            self._known_grades = dict.fromkeys(_GRADE_SOURCES)
            self._grade_edits = {}
            self._prune_seen_for_new_year(data)
        if year:
            self._known_grades_year = year
        improves, _ = grade_improvements(data.grades)
        self._fire_grade_change_events(
            "grades",
            {grade.id: _grade_fields(grade, data, improves) for grade in data.grades},
            data,
            available="Grades" not in self._failed_this_cycle
            and "Grades" not in self.fallback_sections,
        )

    def _fire_grade_change_events(
        self,
        source: str,
        current: dict[Any, dict[str, Any]],
        data: LibrusData,
        *,
        available: bool = True,
    ) -> None:
        """EVENT_GRADE_CHANGED for a grade of one kind (`source`, see
        _GRADE_SOURCES) whose value, points, weight or counting changed since
        the last sync (`change: changed`), or that is gone from Librus
        (`change: removed`). New grades fire EVENT_NEW_GRADE instead.

        A grade has to be missing from two syncs in a row to count as
        removed: one response leaving it out isn't a teacher deleting it.
        Everything gone at once (a failed or emptied fetch, a new school
        year) and more changes than _GRADE_CHANGE_BURST are recorded
        quietly."""
        if not available:
            # The fetch failed this cycle: nothing to compare against, and
            # seeding from an empty list would report every grade removed.
            return
        known = self._known_grades[source]
        now = {str(grade_id): fields for grade_id, fields in current.items()}
        if known is None:
            # First sync: seed silently.
            self._known_grades[source] = now
            return
        if known and not now:
            # Everything gone at once is an emptied fetch: keep comparing
            # against the grades as they were. (A new school year starts
            # over in _fire_grade_edit_events.)
            return
        changed: list[tuple[str, dict[str, Any], dict[str, Any], list[str]]] = []
        for grade_id, fields in list(now.items()):
            if (before := known.get(grade_id)) is None:
                continue
            # A weight / counting the lookup couldn't give this sync (the
            # category list failed or is late): the last known one stays, so
            # the next sync compares against it instead of reporting
            # "3 -> nothing" now and missing "3 -> 2" then.
            lost = {
                key: before[key]
                for key in _GRADE_LOOKUP_FIELDS
                if fields.get(key) is None and before.get(key) is not None
            }
            if lost:
                fields = now[grade_id] = {**fields, **lost}
            if keys := [
                key
                for key in _GRADE_COMPARED
                if before.get(key) != fields.get(key)
                # Weight / counting looked up late (the category wasn't
                # known yet) is not the teacher editing the grade.
                and not (key in _GRADE_LOOKUP_FIELDS and before.get(key) is None)
            ]:
                changed.append((grade_id, before, fields, keys))
        removed: list[tuple[str, dict[str, Any]]] = []
        missing: dict[str, dict[str, Any]] = {}
        for grade_id, before in known.items():
            if grade_id in now:
                continue
            if before.get(_GRADE_MISSING):
                removed.append(
                    (grade_id, {k: v for k, v in before.items() if k != _GRADE_MISSING})
                )
            else:
                missing[grade_id] = {**before, _GRADE_MISSING: True}
        self._known_grades[source] = {**now, **missing}
        if not changed and not removed:
            return
        quiet = len(changed) + len(removed) > _GRADE_CHANGE_BURST
        edits = dict(self._grade_edits.get(source, {}))
        for grade_id, _ in removed:
            edits.pop(grade_id, None)
        if not quiet:
            # A burst (a category's weight changed for every grade in it) is
            # not the teacher editing these grades: not moved to the top.
            at = dt_util.now().isoformat(timespec="seconds")
            for grade_id, before, fields, keys in changed:
                previous = dict(edits.get(grade_id, {}).get("previous", {}))
                # A second edit keeps the oldest value of each field; a field
                # edited back to it is no longer a change.
                previous.update({key: before.get(key) for key in keys if key not in previous})
                previous = {k: v for k, v in previous.items() if v != fields.get(k)}
                if previous:
                    edits[grade_id] = {"at": at, "previous": previous}
                else:
                    edits.pop(grade_id, None)
        if edits:
            self._grade_edits = {**self._grade_edits, source: edits}
        else:
            self._grade_edits = {k: v for k, v in self._grade_edits.items() if k != source}
        if quiet:
            _LOGGER.debug(
                "%s %s grade(s) changed and %s removed at once: recorded quietly",
                len(changed),
                source,
                len(removed),
            )
            return

        def averages(subject_id: Any) -> dict[str, float | None]:
            # Ordinary grades only, like EVENT_NEW_GRADE: the subject's
            # average with this sync's edits and deletions undone, and now.
            if source != "grades":
                return {}
            if subject_id is None:
                return {"average_before": None, "average_after": None}

            def average(grades: list[GradeData]) -> float | None:
                return calculate_average(
                    grades,
                    data.grade_categories,
                    subject_id=subject_id,
                    weighted=self.weighted_average,
                    grading=data.grading_system,
                )

            return {"average_before": average(earlier), "average_after": average(data.grades)}

        undone = {grade.id: grade for grade in data.grades}
        if source == "grades":
            for grade_id, before, *_ in (*changed, *removed):
                undone[_restore_id(grade_id)] = _grade_from_fields(_restore_id(grade_id), before)
        earlier = list(undone.values())
        base = {
            "entry_id": self.config_entry.entry_id if self.config_entry else None,
            "student": data.me.display_name,
        }
        for grade_id, before, fields, keys in changed:
            self.async_fire_event(
                EVENT_GRADE_CHANGED,
                {
                    **base,
                    "id": _restore_id(grade_id),
                    "change": "changed",
                    **fields,
                    **averages(fields.get("subject_id")),
                    "changed_fields": keys,
                    "previous": {key: before.get(key) for key in keys},
                },
            )
        for grade_id, before in removed:
            self.async_fire_event(
                EVENT_GRADE_CHANGED,
                {
                    **base,
                    "id": _restore_id(grade_id),
                    "change": "removed",
                    **before,
                    **averages(before.get("subject_id")),
                },
            )

    def _fire_justification_events(self, data: LibrusData) -> None:
        """EVENT_JUSTIFICATION_STATUS when a submitted justification's
        status changes (the school accepted or rejected it)."""
        current = {str(j.id): j.status for j in data.justifications}
        known = self._known_justifications
        # Only the justifications Librus still lists: the old merge kept
        # every one ever seen in the saved state.
        self._known_justifications = current
        if known is None or "Justifications" in self.fallback_sections:
            return
        for item in data.justifications:
            before = known.get(str(item.id))
            if before is None or before == item.status:
                continue
            self.async_fire_event(
                EVENT_JUSTIFICATION_STATUS,
                {
                    "entry_id": self.config_entry.entry_id if self.config_entry else None,
                    "student": data.me.display_name,
                    "id": item.id,
                    "status": item.status,
                    "previous_status": before,
                    "accepted": item.is_accepted,
                    "rejected": item.is_rejected,
                    "date_from": item.date_from,
                    "date_to": item.date_to,
                    "justified_absences": item.justified_absences,
                    "message": item.message[:300],
                    "teachers": item.teachers,
                },
            )

    def _fire_library_events(self, data: LibrusData) -> None:
        """EVENT_LIBRARY_CHANGED for each book the school library lent
        (`action: lent`) or got back (`action: returned`) since the last
        sync. The first sync only seeds; a failed fetch (the last good copy
        is shown) fires nothing."""
        current = {
            item.id: {"title": item.title, "author": item.author, "lent_on": item.lent_on}
            for item in data.library_lendings
        }
        if (
            "EbiblioLendings" in self._failed_this_cycle
            or "EbiblioLendings" in self.fallback_sections
        ):
            # Not seeded from a failed fetch either: an empty first list
            # would announce every book as new once Librus answers.
            return
        known = self._known_library
        if known and not current:
            # Every book gone at once is more likely a refused or emptied
            # fetch than the whole stack handed back - keep the list and
            # announce nothing.
            return
        self._known_library = current
        if known is None:
            return
        base = {
            "entry_id": self.config_entry.entry_id if self.config_entry else None,
            "student": data.me.display_name,
        }
        for action, ids, source in (
            ("lent", current.keys() - known.keys(), current),
            ("returned", known.keys() - current.keys(), known),
        ):
            for item_id in sorted(ids):
                fields = source[item_id]
                self.async_fire_event(
                    EVENT_LIBRARY_CHANGED,
                    {
                        **base,
                        "action": action,
                        "id": item_id,
                        "title": fields.get("title"),
                        "author": fields.get("author"),
                        "lent_on": fields.get("lent_on"),
                    },
                )

    def first_seen(self, kind: str, item_id: Any) -> str | None:
        """When an item of one kind (see _FIRST_SEEN_KINDS) first showed up
        in Librus, as an ISO time - None when it was already there the first
        time the integration looked (or isn't known)."""
        return (self._first_seen.get(kind) or {}).get(str(item_id)) or None

    def _note_first_seen(self, data: LibrusData) -> None:
        """Record when each Agenda entry and plan change first showed up."""
        current = {
            "agenda": {str(item.id) for item in data.homeworks},
            "plan_changes": {str(item.id) for item in data.plan_changes},
        }
        labels = {"agenda": "HomeWorks", "plan_changes": "Calendars/Substitutions"}
        now = dt_util.now()
        stamp = now.isoformat(timespec="seconds")
        cutoff = (now - _FIRST_SEEN_KEPT).isoformat(timespec="seconds")
        for kind, ids in current.items():
            label = labels[kind]
            if label in self._failed_this_cycle or label in self.fallback_sections:
                continue
            known = self._first_seen.get(kind)
            if known is None:
                # First look: what's there now came before - no date.
                self._first_seen[kind] = dict.fromkeys(ids, "")
                continue
            if known and not ids:
                # Everything gone at once is a failed or emptied fetch.
                continue
            # Items Librus no longer lists are kept a while (an entry can drop
            # out of a window and come back), then forgotten.
            kept = {
                item_id: when
                for item_id, when in known.items()
                if item_id in ids or (when and when >= cutoff)
            }
            new = {item_id: stamp for item_id in ids if item_id not in known}
            if new or len(kept) != len(known):
                self._first_seen[kind] = {**kept, **new}

    def _fire_agenda_change_events(self, data: LibrusData, today: date) -> None:
        """EVENT_AGENDA_CHANGED for an upcoming Agenda entry whose date,
        time, text, category or subject changed since the last sync, or
        that disappeared from Librus. Entries dated before today are left
        alone (old entries drop out of Librus's window, and editing them
        doesn't matter any more). New entries fire EVENT_NEW_HOMEWORK
        instead, via the change tracker."""
        today_iso = today.isoformat()

        def upcoming(fields: dict[str, Any]) -> bool:
            return (fields.get("date") or "")[:10] >= today_iso

        current = {str(item.id): _agenda_fields(item, data) for item in data.homeworks}
        known = self._known_agenda
        # Only the upcoming entries are kept: a past one can neither change
        # nor disappear in a way worth an event (see below), and keeping
        # every entry of the school year only grew the saved state.
        self._known_agenda = {
            item_id: fields for item_id, fields in current.items() if upcoming(fields)
        }
        if known is None or "HomeWorks" in self.fallback_sections:
            return
        if known and not current:
            # Everything gone at once is a failed or emptied fetch, not a
            # school cancelling every event - don't announce it.
            self._known_agenda = known
            return
        base = {
            "entry_id": self.config_entry.entry_id if self.config_entry else None,
            "student": data.me.display_name,
        }

        for item_id, fields in current.items():
            before = known.get(item_id)
            if before is None:
                continue
            changed = [key for key in _AGENDA_COMPARED if before.get(key) != fields.get(key)]
            if not changed or not (upcoming(fields) or upcoming(before)):
                continue
            self.async_fire_event(
                EVENT_AGENDA_CHANGED,
                {
                    **base,
                    "id": _restore_id(item_id),
                    "kind": "changed",
                    **fields,
                    "changed_fields": changed,
                    "previous": {key: before.get(key) for key in changed},
                },
            )
        for item_id, before in known.items():
            if item_id in current or not upcoming(before):
                continue
            self.async_fire_event(
                EVENT_AGENDA_CHANGED,
                {**base, "id": _restore_id(item_id), "kind": "removed", **before},
            )

    def _fire_new_homework_assignment_events(self, data: LibrusData) -> None:
        """EVENT_NEW_HOMEWORK_ASSIGNMENT for each newly-seen real homework
        assignment, seeded silently on the first sync."""
        by_teacher = teacher_subject_ids(data.timetable)
        items: dict[Any, dict[str, Any]] = {}
        for assignment in data.homework_assignments:
            subject_id = infer_subject_id(assignment.teacher_id, by_teacher)
            items[assignment.id] = {
                "topic": assignment.topic,
                "text": (assignment.text or "")[:500],
                "date": assignment.date,
                "due_date": assignment.due_date,
                "teacher": _teacher_name(data, assignment.teacher_id),
                "subject_id": subject_id,
                "subject": data.subjects.get(subject_id) if subject_id is not None else None,
            }
        self._known_homework_assignment_ids = self._fire_for_new_ids(
            EVENT_NEW_HOMEWORK_ASSIGNMENT,
            self.config_entry.entry_id if self.config_entry else None,
            self._known_homework_assignment_ids,
            items,
            student=data.me.display_name,
            available="HomeWorkAssignments" not in self._failed_this_cycle,
        )

    def _check_achievements(self, data: LibrusData, today: date) -> None:
        """Badges (achievements.py) for the Rank sensor, and
        EVENT_ACHIEVEMENT_UNLOCKED for each key newly earned. A key keeps the
        date it was earned and is never revoked within the school year, even
        when its streak later breaks; a new school year starts over.

        Skipped when the last complete check was for the same data object,
        day, number of ticked homework and register number (an unchanged
        poll)."""
        student_number = None
        if self.config_entry is not None:
            raw = self.config_entry.options.get(CONF_STUDENT_NUMBER)
            student_number = int(raw) if raw is not None else self.student_number_from_librus
        checked = (data, today, len(self.homework_done_ever), student_number)
        last = self._achievements_checked
        if (
            last is not None
            and not self._legacy_achievements
            and last[0] is data
            and last[1:] == checked[1:]
        ):
            return
        if self._legacy_achievements:
            # Keys saved by 0.12.4 or older: applied on the first cycle,
            # whatever its data, so they are part of the saved dates from
            # then on - and before the honours check below, which drops a
            # legacy "honours" the same way as any other. The first pass
            # that records badges still does it quietly, as it would have
            # without them (`_achievement_seed_pending`).
            dates = dict(self._achievement_dates or {})
            if self._achievement_dates is None:
                self._achievement_seed_pending = True
            for key in self._legacy_achievements:
                dates.setdefault(key, today.isoformat())
            self._achievement_dates = dates
            self._legacy_achievements = []
        try:
            badges = compute_badges(
                data,
                today,
                thresholds=self.grade_thresholds,
                point_thresholds=self.point_grade_thresholds_for(data),
                weighted=self.weighted_average,
                student_number=student_number,
                homework_done=len(self.homework_done_ever),
                owner=self.memo_owner,
            )
        except Exception:  # noqa: BLE001 - badges must never fail the update
            _LOGGER.exception("Could not compute the badges")
            return
        self.badges = badges
        # Badges come from grades, notes and attendance; a failed fetch of
        # any of them says nothing about what's earned.
        if {"Grades", "Notes", "Attendances", "Attendances/Types"} & self._failed_this_cycle:
            return
        year = data.school_class.begin_school_year if data.school_class else None
        if year and self._achievement_year and year != self._achievement_year:
            # A new school year: start over, quietly.
            self._achievement_dates = None
            self.homework_done_ever.clear()
        if year:
            self._achievement_year = year
        known = self._achievement_dates
        seeding = known is None or self._achievement_seed_pending
        dates = dict(known or {})
        honours = next((b for b in badges if b.key == "honours"), None)
        if honours is not None and not honours.earned:
            # 0.12.5-beta.3..5 awarded it from the forecast during the year;
            # it's only earned once the year is over.
            dates.pop("honours", None)
        new: list[str] = []
        for item in badges:
            for key, earned_on in item.earned.items():
                if key not in dates:
                    dates[key] = earned_on or today.isoformat()
                    new.append(key)
        self._achievement_dates = dates
        self._achievement_seed_pending = False
        self._achievements_checked = checked
        if seeding:
            return
        # Only a badge earned in the last few days is news. An older date
        # means the data behind it only arrived now (a section that failed
        # before, an option switched on) - recorded quietly.
        cutoff = (today - _ACHIEVEMENT_NEWS_DAYS).isoformat()
        entry_id = self.config_entry.entry_id if self.config_entry else None
        for key in new:
            if dates[key] < cutoff:
                continue
            self.async_fire_event(
                EVENT_ACHIEVEMENT_UNLOCKED,
                {
                    "entry_id": entry_id,
                    "id": key,
                    "student": data.me.display_name,
                    "title": key_title(key),
                    "date": dates[key],
                },
            )

    def _unavailable_kinds(self, data: LibrusData) -> set[str]:
        """ChangeTracker kinds whose data this cycle can't be trusted to be
        complete: the endpoint failed, or the module is switched off."""
        failed = self._failed_this_cycle
        options = self.config_entry.options if self.config_entry else {}
        kinds = set()
        if "Grades" in failed:
            kinds.add("grades")
        if "Notes" in failed:
            kinds.add("notes")
        if "SchoolNotices" in failed or not options.get(
            CONF_ANNOUNCEMENTS_ENABLED, DEFAULT_ANNOUNCEMENTS_ENABLED
        ):
            kinds.add("announcements")
        if (
            "Messages" in failed
            or not data.messages_available
            or not options.get(CONF_MESSAGES_ENABLED, DEFAULT_MESSAGES_ENABLED)
        ):
            kinds.add("messages")
        if "HomeWorks" in failed:
            kinds.add("agenda")
        if {"Attendances", "Attendances/Types"} & failed:
            kinds.add("absences")
        if "Timetable" in failed:
            kinds.add("timetable_changes")
        return kinds

    def _update_change_tracker(self, data: LibrusData, today: date) -> Changes:
        """`ChangeTracker.update`, minus the batch of "new" items a kind would
        otherwise produce the first time its data shows up after seeding (a
        failed first fetch, messages or announcements switched on later, a
        timetable published later): that first real data is recorded
        silently."""
        tracker = self._change_tracker
        unavailable = self._unavailable_kinds(data)
        if not tracker.is_seeded:
            changes = tracker.update(data, today=today)
            self._unseeded_kinds = unavailable
            self._seen_version += 1
            return changes
        # Timetable changes are keyed "YYYY-MM-DD|...": the tracker only
        # reports them from today on, so older keys can never matter again
        # and only grew the saved state (every substitution all year).
        today_iso = today.isoformat()
        seen_changes = tracker.seen.timetable_changes
        stale = {key for key in seen_changes if key[:10] < today_iso}
        if stale:
            seen_changes -= stale
            self._seen_version += 1
        ready = self._unseeded_kinds - unavailable
        if ready:
            current = {
                "grades": {str(g.id) for g in data.grades},
                "notes": {str(n.id) for n in data.notes},
                "announcements": {str(n.id) for n in data.school_notices},
                "messages": {str(m.id) for m in data.messages},
                "agenda": {str(h.id) for h in data.homeworks},
                "absences": {str(a.id) for a in tracked_absences(data)},
                "timetable_changes": set(tracked_timetable_changes(data, today)),
            }
            for kind in ready:
                getattr(tracker.seen, kind).update(current.get(kind, set()))
            self._unseeded_kinds -= ready
            self._seen_version += 1
        changes = tracker.update(data, today=today)
        if changes:
            # Exactly the reported items were added to the seen ids.
            self._seen_version += 1
        return changes

    def _fire_for_new_ids(
        self,
        event: str,
        entry_id: str | None,
        known: set[Any] | None,
        items: dict[Any, dict[str, Any]],
        *,
        student: str | None = None,
        available: bool = True,
    ) -> set[Any] | None:
        if not available:
            # The fetch failed this cycle: nothing to compare against, and
            # seeding from an empty list would announce everything later.
            return known
        current_ids = set(items)
        if known is None:
            # First-ever refresh for this entry: seed silently. Firing here
            # would replay the account's whole history as "new" on install.
            return current_ids
        new_ids = current_ids - known
        for item_id in new_ids:
            self.async_fire_event(
                event, {"entry_id": entry_id, "id": item_id, "student": student, **items[item_id]}
            )
        # Union, not replace: an item that later drops out of the fetch
        # window must not be re-announced if it reappears.
        return known | current_ids


# ----------------------------------------------------------------------
# Parsing. Defensive throughout (missing keys default sensibly) - Librus
# doesn't publish a schema and per-school variations are known to exist
# upstream (see RustySnek/librus-apix's README).
# ----------------------------------------------------------------------
