"""Config flow for the Librus Synergia (unofficial) integration.

Credential model: unlike a bearer-token OAuth API, this integration's
session (see librus_synergia.LibrusSessionData) is a cookie-based login.
The library keeps it alive through Librus's /refreshToken, but a session
that has already lapsed (Home Assistant off for a while, Librus dropping
it early) can only be replaced by a fresh login, and doing that unattended
requires the password itself, not just a revocable token - so, unlike ha-suunto's "password used once then
discarded" model, the password IS persisted here (alongside the session
cookies, which matter for staying recognized as a known device - see the
librus-synergia library's docs/authentication.md). This is disclosed to the
user in the setup form's description.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from librus_synergia import (
    LibrusAccountActionRequiredError,
    LibrusApiClient,
    LibrusCaptchaRequiredError,
    LibrusConnectionError,
    LibrusError,
    LibrusInvalidCredentialsError,
)

from .subject_names import category_key, parse_category_names
from .const import (
    AI_AUDIENCE_BOTH,
    AI_AUDIENCE_PARENT,
    AI_AUDIENCE_STUDENT,
    AI_LANGUAGES,
    AI_OPTION_KEYS,
    NAME_OPTION_KEYS,
    AVERAGE_MODE_ARITHMETIC,
    AVERAGE_MODE_WEIGHTED,
    CONF_AI_AUDIENCE,
    CONF_AI_CONTEXT,
    CONF_AI_INCLUDE_MESSAGES,
    CONF_AI_LANGUAGE,
    CONF_AI_TASK_ENTITY,
    CONF_AI_TIME,
    CONF_AI_WEEKDAY,
    CONF_ANNOUNCEMENTS_ENABLED,
    CONF_AVERAGE_MODE,
    CONF_BEHAVIOUR_GRADES_ENABLED,
    CONF_CALENDAR_EMOJI,
    CONF_CALENDAR_FEED_ENABLED,
    CONF_COOKIES,
    CONF_DESCRIPTIVE_GRADES_ENABLED,
    CONF_FREE_DAYS_ENABLED,
    CONF_GRADE_THRESHOLDS,
    CONF_EXTRA_ACTIVITIES,
    CONF_EXTRA_CALENDARS,
    CONF_SUBJECT_COLORS,
    CONF_SUBJECT_NAMES,
    CONF_GRADE_CATEGORY_NAMES,
    CONF_HIDE_EMPTY_SUBJECTS,
    CONF_MERGE_PARALLEL_LESSONS,
    CONF_MESSAGES_COUNT,
    CONF_MESSAGES_ENABLED,
    CONF_MESSAGE_SENDING_ENABLED,
    CONF_ASSIST_FULL_MESSAGES,
    CONF_POINT_GRADE_THRESHOLDS,
    CONF_POINT_GRADE_THRESHOLDS_BY_SUBJECT,
    CONF_QUIET_HOURS_ENABLED,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_START,
    CONF_SESSION_LOGGED_IN_AT,
    CONF_SMART_POLLING,
    CONF_STATUS_RULES,
    CONF_STUDENT_NUMBER,
    DEFAULT_AI_AUDIENCE,
    DEFAULT_AI_INCLUDE_MESSAGES,
    DEFAULT_AI_LANGUAGE,
    DEFAULT_AI_TIME,
    DEFAULT_AI_WEEKDAY,
    DEFAULT_ANNOUNCEMENTS_ENABLED,
    DEFAULT_AVERAGE_MODE,
    DEFAULT_BEHAVIOUR_GRADES_ENABLED,
    DEFAULT_CALENDAR_EMOJI,
    DEFAULT_CALENDAR_FEED_ENABLED,
    DEFAULT_DESCRIPTIVE_GRADES_ENABLED,
    DEFAULT_FREE_DAYS_ENABLED,
    DEFAULT_EXTRA_ACTIVITIES,
    DEFAULT_HIDE_EMPTY_SUBJECTS,
    DEFAULT_MERGE_PARALLEL_LESSONS,
    EXTRA_ACTIVITY_KINDS,
    DEFAULT_MESSAGES_COUNT,
    DEFAULT_MESSAGES_ENABLED,
    DEFAULT_MESSAGE_SENDING_ENABLED,
    DEFAULT_ASSIST_FULL_MESSAGES,
    DEFAULT_QUIET_HOURS_ENABLED,
    DEFAULT_QUIET_HOURS_END,
    DEFAULT_QUIET_HOURS_START,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_SMART_POLLING,
    DOMAIN,
    MAX_MESSAGES_COUNT,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_MESSAGES_COUNT,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .child_status import STATUS_RULES
from .forecast import DEFAULT_GRADE_THRESHOLDS

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {
        # Librus calls this field "login" (e.g. "1234567u"), not an email or
        # username in the usual sense - label follows Librus's own wording.
        vol.Required(CONF_USERNAME): TextSelector(TextSelectorConfig()),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)


def names_schema(names: list[str], current: dict[str, str]) -> vol.Schema:
    """One text field per subject or category name, for your own name
    (Names step, and the repair for names that match nothing)."""
    return vol.Schema(
        {
            vol.Optional(
                name, description={"suggested_value": current.get(category_key(name))}
            ): TextSelector(TextSelectorConfig())
            for name in names
        }
    )


def names_text(values: Mapping[str, Any], kept: Iterable[str] = ()) -> str:
    """The names fields saved the way the option stores them: one
    "Librus name: your name" a line, empty fields left out. `kept` (see
    `kept_name_lines`) goes first, so a field shown in the form wins."""
    return "\n".join(
        [
            *kept,
            *(
                f"{name}: {str(value).strip()}"
                for name, value in values.items()
                if value and str(value).strip()
            ),
        ]
    )


def kept_name_lines(
    text: str | None,
    shown: Iterable[str],
    unmatched: Iterable[str],
    shown_ids: Iterable[int | str] = (),
) -> list[str]:
    """Lines of a names option the form didn't show, to keep on save: a
    category the grades don't use yet (September), a subject written by its
    id. Not the lines that match nothing (the repair is for those) and not
    the ones a field in the form stands for - a subject id included."""
    shown_keys = {category_key(name) for name in shown}
    ids = {str(subject_id) for subject_id in shown_ids}
    bad = {line.strip() for line in unmatched}
    kept: list[str] = []
    for line in re.split(r"[\r\n]+", text or ""):
        line = line.strip()
        if not line or line in bad:
            continue
        original = line.partition(":")[0]
        if category_key(original) in shown_keys or original.strip() in ids:
            continue
        kept.append(line)
    return kept


def _login_error_code(err: LibrusError) -> str:
    """Map a `_login` failure to one of strings.json's config-flow error
    keys.

    Extracted (code review) from `async_step_user`/`async_step_reauth_confirm`/
    `async_step_reconfigure`, which all run the identical `self._login(...)`
    call and used to each duplicate this same ~6-clause except chain - a
    future new `LibrusError` subtype only needs its mapping added here once.
    Uses isinstance checks, not a dict keyed by exact type, so a subclass
    not explicitly listed here still falls through to "unknown" the same
    way the old `except (LibrusUnexpectedResponseError, LibrusError)`
    catch-all did."""
    if isinstance(err, LibrusCaptchaRequiredError):
        return "captcha_needed"
    if isinstance(err, LibrusAccountActionRequiredError):
        return "account_action_required"
    if isinstance(err, LibrusInvalidCredentialsError):
        return "invalid_auth"
    if isinstance(err, LibrusConnectionError):
        return "cannot_connect"
    return "unknown"


class LibrusSynergiaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the login/password config + reauth flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize flow state."""
        self._reauth_username: str | None = None

    async def _login(self, username: str, password: str) -> dict[str, Any]:
        """Authenticate once, fetch a display name, and shape entry data.

        Returns ``{"data": ..., "title": ..., "unique_id": ...}``. Raises one
        of the `librus_synergia` exceptions on failure.
        """
        # A throwaway, dedicated session for this one-off validation login -
        # NOT the hass-wide `async_get_clientsession(hass)`. That shared
        # session is exactly what caused a real multi-child bug (see
        # LibrusApiClient's docstring): its cookie jar is keyed only by
        # domain, so two accounts' `oauth_token` cookies collide in it.
        # Releasing this session right after is fine - the resulting
        # cookies are persisted into the entry's own data below and
        # re-imported into that entry's own dedicated session in
        # `async_setup_entry`, so nothing is lost by not keeping this
        # particular session alive.
        session = async_create_clientsession(self.hass)
        try:
            client = LibrusApiClient(session, username)
            session_data = await client.async_login(password)

            title = username
            unique_id = username.lower()
            try:
                me_payload = await client.async_get_me()
                me = me_payload.get("Me", {})
                account = me.get("Account", {})
                # `Account` is the LOGIN's own identity - for a child's login
                # under a parent-managed portal this is the PARENT's name
                # (confirmed live: Account was the parent,
                # while `User` below was "Ola Kowalska", the actual
                # student) - the student ("User") is what the title/device name
                # should show, not whoever's name is on the login itself.
                student = me.get("User", {})
                student_name = f"{student.get('FirstName', '')} {student.get('LastName', '')}".strip()
                if student_name:
                    title = f"E-dziennik {student_name}"
                else:
                    account_name = (
                        f"{account.get('FirstName', '')} {account.get('LastName', '')}".strip()
                    )
                    if account_name:
                        title = f"E-dziennik {account_name}"
                account_id = account.get("Id")
                if account_id is not None:
                    unique_id = str(account_id)
            except LibrusError:
                # A friendly title/stable id is a nice-to-have, never fatal -
                # the login above already succeeded.
                _LOGGER.debug("Could not fetch a display name for the new entry", exc_info=True)
        finally:
            # BUG FIX (reported live, issue #4): `.close()` on a session
            # from `async_create_clientsession` is replaced by HA's frame
            # helper with a no-op that only logs a "closes the Home
            # Assistant aiohttp session" deprecation report - see
            # LibrusApiClient.async_close's docstring for the full
            # explanation. `.detach()` is the real, HA-blessed release.
            session.detach()

        return {
            "data": {
                CONF_USERNAME: username,
                CONF_PASSWORD: password,
                CONF_COOKIES: session_data.cookies,
                CONF_SESSION_LOGGED_IN_AT: session_data.logged_in_at,
            },
            "title": title,
            "unique_id": unique_id,
        }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect login/password, authenticate once, store the session."""
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            try:
                info = await self._login(username, user_input[CONF_PASSWORD])
            except LibrusError as err:
                errors["base"] = _login_error_code(err)
            else:
                await self.async_set_unique_id(info["unique_id"])
                self._abort_if_unique_id_configured()
                # A new student starts with "hide subjects without grades"
                # on - a fresh install otherwise begins with a row of
                # `unknown` averages (every subject, early in the year).
                # Entries created before keep the option as they had it
                # (missing = off), so nobody's existing sensors disappear.
                return self.async_create_entry(
                    title=info["title"],
                    data=info["data"],
                    options={CONF_HIDE_EMPTY_SUBJECTS: True},
                )

        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauth when the stored session is no longer valid."""
        self._reauth_username = entry_data.get(CONF_USERNAME)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again and refresh the session."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        username = self._reauth_username or reauth_entry.data[CONF_USERNAME]

        if user_input is not None:
            try:
                info = await self._login(username, user_input[CONF_PASSWORD])
            except LibrusError as err:
                errors["base"] = _login_error_code(err)
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data={**reauth_entry.data, **info["data"]},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"login": username},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user fix their login/password from the entry's own
        "Reconfigure" menu item, without deleting and re-adding the whole
        entry (which would lose the entity ids/history/dashboard
        references/automations built on top of it). Reauth (above) only
        ever triggers automatically on a session failure and only ever
        asks for the password again - this covers the "I want to fix a
        typo'd login" or "I changed my Librus password on purpose" cases,
        proactively, from the UI.

        The login field IS editable here (unlike reauth) since a typo'd
        login is exactly one of the two things this step exists to fix -
        `_abort_if_unique_id_mismatch` below is the safety net that stops
        someone from accidentally reconfiguring this entry into pointing
        at a genuinely different Librus account."""
        errors: dict[str, str] = {}
        reconfigure_entry = self._get_reconfigure_entry()

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            try:
                info = await self._login(username, user_input[CONF_PASSWORD])
            except LibrusError as err:
                errors["base"] = _login_error_code(err)
            else:
                await self.async_set_unique_id(info["unique_id"])
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    reconfigure_entry,
                    title=info["title"],
                    data={**reconfigure_entry.data, **info["data"]},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME, default=reconfigure_entry.data[CONF_USERNAME]
                    ): TextSelector(TextSelectorConfig()),
                    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> LibrusSynergiaOptionsFlow:
        """Return the options flow handler."""
        return LibrusSynergiaOptionsFlow()


class LibrusSynergiaOptionsFlow(OptionsFlow):
    """Options menu: general settings, and the weekly AI summary."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options menu."""
        return self.async_show_menu(
            step_id="init", menu_options=["settings", "names", "ai_summary"]
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Poll interval + which optional feature groups to fetch.

        Saving replaces every general setting (a cleared optional field like
        the student number must disappear) but keeps the AI summary's own
        options, which live on the other menu step."""
        if user_input is not None:
            kept = {
                key: value
                for key, value in self.config_entry.options.items()
                if key in AI_OPTION_KEYS or key in NAME_OPTION_KEYS
            }
            return self.async_create_entry(data={**kept, **user_input})

        options = self.config_entry.options
        # The integration's own calendars can't feed the timetable calendar.
        own_calendars = [
            entity.entity_id
            for entity in er.async_entries_for_config_entry(
                er.async_get(self.hass), self.config_entry.entry_id
            )
            if entity.domain == "calendar"
        ]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL_MINUTES,
                        max=MAX_SCAN_INTERVAL_MINUTES,
                        step=5,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_MESSAGES_ENABLED,
                    default=options.get(CONF_MESSAGES_ENABLED, DEFAULT_MESSAGES_ENABLED),
                ): BooleanSelector(),
                vol.Required(
                    CONF_MESSAGES_COUNT,
                    default=options.get(CONF_MESSAGES_COUNT, DEFAULT_MESSAGES_COUNT),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_MESSAGES_COUNT,
                        max=MAX_MESSAGES_COUNT,
                        step=5,
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_MESSAGE_SENDING_ENABLED,
                    default=options.get(
                        CONF_MESSAGE_SENDING_ENABLED, DEFAULT_MESSAGE_SENDING_ENABLED
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_ASSIST_FULL_MESSAGES,
                    default=options.get(CONF_ASSIST_FULL_MESSAGES, DEFAULT_ASSIST_FULL_MESSAGES),
                ): BooleanSelector(),
                vol.Required(
                    CONF_ANNOUNCEMENTS_ENABLED,
                    default=options.get(CONF_ANNOUNCEMENTS_ENABLED, DEFAULT_ANNOUNCEMENTS_ENABLED),
                ): BooleanSelector(),
                vol.Required(
                    CONF_BEHAVIOUR_GRADES_ENABLED,
                    default=options.get(
                        CONF_BEHAVIOUR_GRADES_ENABLED, DEFAULT_BEHAVIOUR_GRADES_ENABLED
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_DESCRIPTIVE_GRADES_ENABLED,
                    default=options.get(
                        CONF_DESCRIPTIVE_GRADES_ENABLED, DEFAULT_DESCRIPTIVE_GRADES_ENABLED
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_FREE_DAYS_ENABLED,
                    default=options.get(CONF_FREE_DAYS_ENABLED, DEFAULT_FREE_DAYS_ENABLED),
                ): BooleanSelector(),
                vol.Required(
                    CONF_AVERAGE_MODE,
                    default=options.get(CONF_AVERAGE_MODE, DEFAULT_AVERAGE_MODE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[AVERAGE_MODE_WEIGHTED, AVERAGE_MODE_ARITHMETIC],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_AVERAGE_MODE,
                    )
                ),
                vol.Required(
                    CONF_GRADE_THRESHOLDS,
                    default=options.get(CONF_GRADE_THRESHOLDS, DEFAULT_GRADE_THRESHOLDS),
                ): TextSelector(TextSelectorConfig()),
                # Optional: no common scale to default to (see
                # const.CONF_POINT_GRADE_THRESHOLDS); empty keeps point-graded
                # subjects out of the forecast.
                vol.Optional(
                    CONF_POINT_GRADE_THRESHOLDS,
                    description={"suggested_value": options.get(CONF_POINT_GRADE_THRESHOLDS)},
                ): TextSelector(TextSelectorConfig()),
                # Per-subject scales, one "subject: thresholds" a line.
                vol.Optional(
                    CONF_POINT_GRADE_THRESHOLDS_BY_SUBJECT,
                    description={
                        "suggested_value": options.get(CONF_POINT_GRADE_THRESHOLDS_BY_SUBJECT)
                    },
                ): TextSelector(TextSelectorConfig(multiline=True)),
                # Optional override: the number is read from Librus
                # (coordinator.student_number_from_librus);
                # a value here wins over it.
                vol.Optional(
                    CONF_STUDENT_NUMBER,
                    description={"suggested_value": options.get(CONF_STUDENT_NUMBER)},
                ): NumberSelector(
                    NumberSelectorConfig(min=1, max=99, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_HIDE_EMPTY_SUBJECTS,
                    default=options.get(CONF_HIDE_EMPTY_SUBJECTS, DEFAULT_HIDE_EMPTY_SUBJECTS),
                ): BooleanSelector(),
                vol.Required(
                    CONF_MERGE_PARALLEL_LESSONS,
                    default=options.get(
                        CONF_MERGE_PARALLEL_LESSONS, DEFAULT_MERGE_PARALLEL_LESSONS
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_EXTRA_ACTIVITIES,
                    default=options.get(CONF_EXTRA_ACTIVITIES, DEFAULT_EXTRA_ACTIVITIES),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(EXTRA_ACTIVITY_KINDS),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_EXTRA_ACTIVITIES,
                    )
                ),
                vol.Required(
                    CONF_STATUS_RULES,
                    default=options.get(CONF_STATUS_RULES, list(STATUS_RULES)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(STATUS_RULES),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_STATUS_RULES,
                    )
                ),
                vol.Optional(
                    CONF_EXTRA_CALENDARS,
                    description={"suggested_value": options.get(CONF_EXTRA_CALENDARS)},
                ): EntitySelector(
                    EntitySelectorConfig(
                        domain="calendar", multiple=True, exclude_entities=own_calendars
                    )
                ),
                # One "Subject: colour" a line; empty = automatic colours.
                vol.Optional(
                    CONF_SUBJECT_COLORS,
                    description={"suggested_value": options.get(CONF_SUBJECT_COLORS)},
                ): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Required(
                    CONF_CALENDAR_EMOJI,
                    default=options.get(CONF_CALENDAR_EMOJI, DEFAULT_CALENDAR_EMOJI),
                ): BooleanSelector(),
                vol.Required(
                    CONF_CALENDAR_FEED_ENABLED,
                    default=options.get(CONF_CALENDAR_FEED_ENABLED, DEFAULT_CALENDAR_FEED_ENABLED),
                ): BooleanSelector(),
                vol.Required(
                    CONF_SMART_POLLING,
                    default=options.get(CONF_SMART_POLLING, DEFAULT_SMART_POLLING),
                ): BooleanSelector(),
                vol.Required(
                    CONF_QUIET_HOURS_ENABLED,
                    default=options.get(CONF_QUIET_HOURS_ENABLED, DEFAULT_QUIET_HOURS_ENABLED),
                ): BooleanSelector(),
                # The two fields below are only meaningful while the toggle
                # above is on - shown unconditionally regardless (options
                # flow forms have no native conditional-field visibility),
                # same tradeoff already accepted for the feature toggles.
                vol.Required(
                    CONF_QUIET_HOURS_START,
                    default=options.get(CONF_QUIET_HOURS_START, DEFAULT_QUIET_HOURS_START),
                ): TimeSelector(),
                vol.Required(
                    CONF_QUIET_HOURS_END,
                    default=options.get(CONF_QUIET_HOURS_END, DEFAULT_QUIET_HOURS_END),
                ): TimeSelector(),
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    async def async_step_names(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Your own names for the student's subjects and grade categories
        (issue #29): each one from the account is listed, with a field for
        your name. Stored as "Librus name: your name" lines."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None or coordinator.data is None:
            return self.async_abort(reason="no_data")
        subjects = coordinator.subject_choices
        categories = coordinator.grade_category_choices
        options = self.config_entry.options
        shown_keys = {category_key(name) for name in subjects}
        shown_ids = [
            subject_id
            for subject_id, name in coordinator.original_subjects.items()
            if category_key(name) in shown_keys
        ]

        if user_input is not None:
            data = {key: value for key, value in options.items() if key not in NAME_OPTION_KEYS}
            kept = {
                CONF_SUBJECT_NAMES: kept_name_lines(
                    options.get(CONF_SUBJECT_NAMES),
                    subjects,
                    coordinator.subject_names_unmatched,
                    shown_ids,
                ),
                CONF_GRADE_CATEGORY_NAMES: kept_name_lines(
                    options.get(CONF_GRADE_CATEGORY_NAMES),
                    categories,
                    coordinator.grade_category_names_unmatched,
                ),
            }
            for key, part in ((CONF_SUBJECT_NAMES, "subjects"), (CONF_GRADE_CATEGORY_NAMES, "categories")):
                if text := names_text(user_input.get(part) or {}, kept[key]):
                    data[key] = text
            return self.async_create_entry(data=data)

        # A subject written by its id ("41999: Maths") fills its field too.
        current_subjects = {
            category_key(coordinator.original_subjects[subject_id]): name
            for subject_id, name in coordinator.subject_name_overrides.items()
            if subject_id in coordinator.original_subjects
        }
        current_categories, _ = parse_category_names(options.get(CONF_GRADE_CATEGORY_NAMES), categories)

        schema: dict[Any, Any] = {}
        if subjects:
            schema[vol.Required("subjects")] = section(names_schema(subjects, current_subjects), {"collapsed": False})
        if categories:
            schema[vol.Required("categories")] = section(
                names_schema(categories, current_categories), {"collapsed": True}
            )
        if not schema:
            return self.async_abort(reason="no_data")
        return self.async_show_form(step_id="names", data_schema=vol.Schema(schema))

    async def async_step_ai_summary(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the ai_task entity for the weekly AI summary (empty = off),
        who it is written to, when it runs and what goes into it."""
        if "ai_task" not in self.hass.config.components:
            return self.async_abort(reason="no_ai_task")
        options = self.config_entry.options
        if user_input is not None:
            general = {
                key: value for key, value in options.items() if key not in AI_OPTION_KEYS
            }
            # Spelled out: a cleared optional field is simply missing from
            # user_input and must not keep its old value.
            ai_options = {
                CONF_AI_TASK_ENTITY: user_input.get(CONF_AI_TASK_ENTITY),
                CONF_AI_AUDIENCE: user_input.get(CONF_AI_AUDIENCE, DEFAULT_AI_AUDIENCE),
                CONF_AI_LANGUAGE: user_input.get(CONF_AI_LANGUAGE, DEFAULT_AI_LANGUAGE),
                CONF_AI_WEEKDAY: user_input.get(CONF_AI_WEEKDAY, DEFAULT_AI_WEEKDAY),
                CONF_AI_TIME: user_input.get(CONF_AI_TIME, DEFAULT_AI_TIME),
                CONF_AI_CONTEXT: (user_input.get(CONF_AI_CONTEXT) or "").strip(),
                CONF_AI_INCLUDE_MESSAGES: user_input.get(
                    CONF_AI_INCLUDE_MESSAGES, DEFAULT_AI_INCLUDE_MESSAGES
                ),
            }
            return self.async_create_entry(
                data={**general, **{k: v for k, v in ai_options.items() if v not in (None, "")}}
            )

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_AI_TASK_ENTITY,
                    description={"suggested_value": options.get(CONF_AI_TASK_ENTITY)},
                ): EntitySelector(EntitySelectorConfig(domain="ai_task")),
                vol.Required(
                    CONF_AI_AUDIENCE,
                    default=options.get(CONF_AI_AUDIENCE, DEFAULT_AI_AUDIENCE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[AI_AUDIENCE_PARENT, AI_AUDIENCE_STUDENT, AI_AUDIENCE_BOTH],
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_AI_AUDIENCE,
                    )
                ),
                vol.Required(
                    CONF_AI_LANGUAGE,
                    default=options.get(CONF_AI_LANGUAGE, DEFAULT_AI_LANGUAGE),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(AI_LANGUAGES),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_AI_LANGUAGE,
                    )
                ),
                vol.Required(
                    CONF_AI_WEEKDAY,
                    default=options.get(CONF_AI_WEEKDAY, DEFAULT_AI_WEEKDAY),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(day) for day in range(1, 8)],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_AI_WEEKDAY,
                    )
                ),
                vol.Required(
                    CONF_AI_TIME, default=options.get(CONF_AI_TIME, DEFAULT_AI_TIME)
                ): TimeSelector(),
                vol.Required(
                    CONF_AI_INCLUDE_MESSAGES,
                    default=options.get(CONF_AI_INCLUDE_MESSAGES, DEFAULT_AI_INCLUDE_MESSAGES),
                ): BooleanSelector(),
                vol.Optional(
                    CONF_AI_CONTEXT,
                    description={"suggested_value": options.get(CONF_AI_CONTEXT)},
                ): TextSelector(TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="ai_summary", data_schema=schema)
