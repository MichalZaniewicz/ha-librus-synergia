"""Activities outside the timetable, for the AI features (Assist and the
weekly AI summary): Librus's own (issue #23 - extra activities, the
individualised learning path, one-to-one teaching) and the timed events of
the calendars picked under Configure (Other calendars with activities).

The timetable calendar shows the same activities as calendar events; this
gives them to the models as plain JSON, per day."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import CONF_EXTRA_CALENDARS
from .other_calendars import async_other_activities

if TYPE_CHECKING:
    from .coordinator import LibrusDataUpdateCoordinator

# Librus's kinds in the words the models get.
_KIND_WORDS = {
    "other": "extra activity",
    "individual_path": "individualised learning path",
    "one_to_one": "one-to-one teaching",
}


def _compact(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if value not in (None, "", [])}


async def async_activities_by_day(
    coordinator: LibrusDataUpdateCoordinator, start: date, end: date
) -> dict[date, list[dict[str, Any]]]:
    """Activities dated ``start``..``end`` (both included), per day, sorted
    by start time. Librus's come from the coordinator (other weeks than the
    polled two only once their timetable week was fetched - see
    ``extra_activities_between``); the other calendars are asked now. A
    calendar that fails is skipped (other_calendars.py)."""
    found: dict[date, list[dict[str, Any]]] = {}
    for activity in coordinator.extra_activities_between(start, end):
        try:
            day = date.fromisoformat((activity.date or "")[:10])
        except ValueError:
            continue
        found.setdefault(day, []).append(
            _compact(
                {
                    "from": activity.hour_from,
                    "to": activity.hour_to,
                    "title": activity.title,
                    "kind": _KIND_WORDS.get(activity.kind, "activity"),
                    "teacher": activity.teacher,
                    "room": activity.classroom,
                    "cancelled": True if activity.cancelled else None,
                    "source": "Librus",
                }
            )
        )

    entry = coordinator.config_entry
    calendars = tuple((entry.options.get(CONF_EXTRA_CALENDARS) or ()) if entry else ())
    if calendars:
        window_start = dt_util.start_of_local_day(start)
        window_end = dt_util.start_of_local_day(end + timedelta(days=1))
        for other in await async_other_activities(
            coordinator.hass, calendars, window_start, window_end
        ):
            # One that started the evening before belongs to the first day.
            day = max(other.start.date(), start)
            found.setdefault(day, []).append(
                _compact(
                    {
                        "from": _hhmm(other.start) if other.start.date() == day else "00:00",
                        "to": _hhmm(other.end) if other.end.date() == day else None,
                        "title": other.summary,
                        "room": other.location,
                        "source": other.source,
                    }
                )
            )
    for items in found.values():
        items.sort(key=lambda item: item.get("from") or "")
    return found


def _hhmm(moment: datetime) -> str:
    return moment.strftime("%H:%M")
