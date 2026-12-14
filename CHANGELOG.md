# Changelog

## Unreleased

### Changed

- **Current lesson shows "No lesson"** between lessons and outside school
  hours instead of "Unknown". Its state is `none` then (`unknown` only
  before the first data) - an automation that checks this sensor for
  `unknown` should check for `none` too. The Live Lesson blueprint already
  does (re-import it).

### Added
- **Child status, one sensor for "does anything need a parent?".** A new
  **Child status** sensor is OK, Attention or Problem - the worst of its
  reasons, listed in `reasons` (rule, level, subject, date, count, and a
  ready-made `text` in the Home Assistant language). Problems: a forecast
  1, a subject under 50% attendance, an absence unexcused for over a week,
  no absences left in a subject this semester. Attention: a test or quiz
  within 24 hours, absences to excuse, a 1 or 2 in the last 3 days, a
  negative note in the last 7 days, 3 or fewer absences left in a subject,
  a message unread for over 2 days. Pick which count under Configure
  ("What counts towards the child status", changes without a reload). It
  re-checks itself when a test enters or leaves the 24-hour window and when
  a message turns two days unread. No extra Librus request.
- **`librus_synergia_child_status_changed`** when the level moves (`from`,
  `to`, `reasons`) - also when it moved while Home Assistant was off, never
  for the first state. With a **Child status changed** event entity, an
  automation-editor trigger (filter: new status) and a logbook line.

### Fixed
- **A note mentioning "egzamin" no longer counts as a test.** An Agenda entry
  in a non-test category (e.g. "Inne") was a test whenever its text said
  egzamin or diagnoza - so "room changes for the 8th graders' mock exams"
  turned on *Test within 24 hours*, the Next exam sensor and now the Child
  status. In the text only sprawdzian, kartkówka, praca klasowa and quiz
  count; egzamin and diagnoza still count as the category name.

## 0.12.64

### Added
- **Proposed grades, next to the forecast.** Teachers give proposed
  semester grades a few weeks before the semester ends (late December /
  January) and proposed year-end grades in May / June. A new **Proposed
  grades** sensor counts the subjects that have one and lists each proposal
  with the forecast grade the averages point to and whether the proposal is
  lower, the same or higher; also the subjects still waiting for a proposal,
  those whose average is within 0.1 of the next grade, the mean of the
  proposals and, once given, the real grade. Semester proposals during
  semester 1, year-end ones after it. No extra Librus request.
- **New grade event**: a proposal (`kind` `semester_proposition` /
  `final_proposition`) carries `predicted_grade`, `forecast_average`,
  `forecast_percentage` (point-graded subjects) and `compared_to_forecast`
  (lower / same / higher); a semester or year-end grade given carries
  `proposed`, what was proposed for it. The logbook names them ("proposed
  semester grade: 4 - Matematyka") instead of "new grade".
- **Grade Proposals blueprint**: a message for each proposal as it appears,
  or one message a day listing that day's proposals; optionally only the
  ones lower than the forecast.
- The weekly AI summary sees the proposals (`grade_proposals`), and Assist's
  grades tool says how each proposal compares with the forecast.

### Fixed
- **The Fix button on the unmatched-settings repairs** (subject and category
  names, subject colours, point grade thresholds per subject) showed no form
  and saved right away: the subject colours or point thresholds were emptied
  and the names typed for the subjects could be lost. It now opens the form,
  and only Save writes the option.

## 0.12.62

### Fixed
- **Message attachments download again.** The Messages card's download
  ended with "Librus didn't send the file" (HTTP 502; in the log "wasn't ready
  to download") although Librus's own page delivered the same file in a few
  seconds. Librus hands out two kinds of download link for message
  attachments, and the integration only knew one: for the other kind it asked
  a page that never returns the file. Librus Synergia library 0.3.35 follows
  both kinds (the second one the way homework files are fetched), asks
  Librus's file server less often (asking every 2 seconds only slows the
  preparation down) and tries a fresh link when Librus gives up on one.
  School documents and homework files benefit too. (Thanks @Flower7C3 for
  reporting)

### Changed
- **Assist and the weekly AI summary see activities outside the timetable.**
  Librus's own extra activities and the events of the calendars picked under
  Other calendars with activities (a club, day-care, a sports class) only
  reached the timetable calendar and the cards. Now Assist's timetable tool
  lists them per day (`other_activities`: times, title, room, teacher or the
  calendar they come from), so "what does she have after school on Monday?"
  gets an answer, and the weekly AI summary gets the coming week's ones. They
  stay separate from the lessons, and a week with only a club in it is still
  skipped as empty.

## 0.12.60

### Added
- **Action `librus_synergia.get_lesson_topics`.** The lessons held with their
  topics for any part of the school year, optionally of one subject, with
  `absent` on the lessons the student missed and `subjects` (every subject
  with topics this year). Read from the data the integration already has,
  no extra Librus request. The What was taught card uses it to go back
  week by week.

### Changed
- **Lesson topics: a month back.** The Lesson topics sensor's `recent` now
  covers the last 31 days (was 14), up to 200 lessons, so the Lesson topics
  card can show up to 20 school days.
- **Catch up: every recent absence.** The `catch_up` attribute gains
  `periods`: every absence of the last three weeks, each shaped like the top
  level (dates, day back, lessons missed with topics, homework given
  meanwhile). Absence days more than 3 days apart count as separate
  absences, and before only the latest one was listed; the top level still
  is the latest one, so the Catch-up blueprint and Assist don't change.

## 0.12.58

### Added
- **Each grade carries its semester.** Every entry in a subject sensor's
  `grades`, `point_grades` and `text_grades` now has `semester` (1 or 2), the
  semester Librus files the grade under. A card had to guess it from the
  date, which goes wrong for a grade entered after the semester boundary for
  work done before it (or the other way round), so a semester's grade list
  could disagree with that semester's average. Cards can now split grades
  exactly like `average_semester_1/2` and `points_percentage_semester_1/2`.

## 0.12.56

### Added
- **Praise and reprimand counts on the Behaviour notices sensor.** Its state
  counts every notice and `recent` lists only the last five, so a card could
  not tell praise from reprimands. The sensor now has `positive` and
  `negative` attributes counting all notices by their sentiment (a neutral
  notice counts in neither).

### Fixed
- **The "Świadectwo z paskiem" badge showed a far too low progress.** Its
  value is the report-card forecast, but with point-graded subjects the badge
  code reused the grade-thresholds variable for a subject's percentage scale,
  so the forecast ran on the wrong scale: a real student with a 5.0 forecast
  (the Grade forecast sensor) saw 2.29 of 4.75. The badge now uses the grade
  thresholds, the same as the Grade forecast sensor.

## 0.12.54

### Added
- **Teachers' comments on point grades.** A point grade's comment ("Zadanie 3
  bez wniosków") was never fetched - on a real account 21 of 39 point grades
  had one, while every 1-6 grade's comment already came through. Point grades
  now carry `comments` in the subject sensors' `point_grades` attribute, the
  `get_grades` service, the new-grade event and the Assist grades tool. The
  comments are asked from Librus (`PointGrades/Comments`) only when a point
  grade points at one, then like the other comment lookups. Requires
  librus-synergia 0.3.33.

### Fixed
- **The Homework to-do list kept every homework not ticked off.** Ticked-off
  homework dropped off 14 days after its due date, but homework nobody ticked
  stayed on the list as "to do" for the whole school year, so the list's count
  only grew (6 on a real account, all of them past their due date, the oldest
  a month old). It now stays a week after its due date - Home Assistant shows
  it as overdue - and then drops off. Homework without a due date stays.
  (Thanks @oat1 for reporting)

## 0.12.52

### Fixed
- **A point-graded subject weighed far too much in the rank's average.** It was
  added once per point grade, so a school with many tests per subject let a few
  point subjects outweigh all the 1-6 grades: 17 subjects with a 5.06 report
  average showed 4.77 and a Gold rank. A point-graded subject now counts at its
  forecast grade with the weight of a typical 1-6 subject (the 1-6 grades
  divided by the subjects they're in): 5.02 in that case, next to the report
  card's 5.06. The Hero card uses the same average. Without point grades
  nothing changes. (Thanks @keysim86 for the fix)
- **The calendar link's secret is no longer in the diagnostics file.**
  Anyone who got a diagnostics download (it often ends up attached to a
  GitHub issue) could open the child's timetable, Agenda and announcements
  through the link. Turn the link off and on again under Configure to get
  a new one if you ever shared diagnostics with it on.
- **The calendar link** no longer answers an error 500 to an address with a
  non-ASCII letter in it, gives every event its own UID (two groups of one
  subject in the same slot showed as one in Google and Apple calendars),
  answers "try again later" (503, not 404) while the integration reloads,
  and turning it off drops the old link even when that reload fails.
- **Saving Subject and category names keeps the names the step doesn't
  list**: a renamed grade category with no grades yet (in September) and a
  subject written by its id were dropped. A subject written by its id now
  fills its field. The same in the repair for names that match nothing.
- **A refreshed session Librus still rejects** now leads to a password login
  on the next try instead of refreshing the token again and again.
- **Synced calendar copies** (`sync_calendar` with a time) no longer get
  00:00 from an Agenda entry with Librus's "no time".
- **School day end** no longer leaves a timer running after a reload during
  its first read of the other calendars.
- **Subject colours** (and the unmatched-settings lists) are also there when
  the school has no Schools data.
- **Assist, whole message**: says when a message id is on several
  students' lists, or when the student named matches nobody.

### Added
- The Overall average and the subject average sensors have a `statistic_id`
  attribute: the integration's daily average series in long-term statistics,
  kept since the first grade. The companion Grade trend card charts it - the
  sensor's own state history only goes back as far as the recorder keeps it
  (10 days by default), so "the last 60 days" showed a day or two.
- Subject average sensors have a `subject_librus` attribute: the subject's
  name from Librus, also when Subject names under Configure renamed it. The
  companion Hero cards use it, so a renamed subject still counts in its group.

### Changed
- **About 400 fewer Librus requests a day per student** (default options,
  smart polling off):
  - The session is refreshed before a refresh starts when Librus has
    probably dropped it (8 minutes without a request), not after Librus
    rejects the first request - nearly every 20-minute refresh used to start
    with an HTTP 401 (librus-synergia 0.3.32).
  - Parent-teacher meetings are asked 4 times a day (the Agenda carries them
    too); the polled timetable week without the next school day hourly;
    text grades hourly except for two days after a new one.
  - What's asked hourly (lesson topics, trips, documents, justifications,
    behaviour grades...) waits 6 hours at night (22-06) and on a day
    without lessons. Messages and the lucky number don't.
  - Read receipts of a sent message: hourly for two days, then every 6
    hours, then daily.
- The Connection status sensor shows `last_success` and `next_attempt` only
  while something is wrong: they moved on every refresh and wrote the
  entity 72 times a day for nothing. The Last update sensor has the time of
  the last success.
- At a new school year the "already seen" ids of last year's grades, notes
  and absences are dropped (they only grew).
- Diagnostics `session_renewals` also count how often the Wiadomości session
  was set up and retried.
- `count_lessons` (action and Assist) fetches real timetable weeks only up
  to 3 weeks ahead, where a substitution or cancellation can be known, and
  counts further weeks from the standing plan - an automation counting
  "lessons until the end of the semester" every hour no longer makes a
  dozen Librus requests.
- The calendar link no longer reads the "Other calendars with activities"
  (a round-trip to Google or CalDAV each) only to leave them out.

## 0.12.50

### Added
- **Announcements calendar.** School notices ("Ogłoszenia") show on the days
  they're valid: "Upały - skrócone lekcje" across 15-17.11. A notice valid
  for two weeks or longer (a school rule from September to June) shows on its
  first day only, with "Ważne do ..." in the description. Read ones too; no
  extra request. Exists while announcements are on under Configure.
- **Calendar link for others.** A new Configure option, off by default: a
  private `.ics` link to this week's and next week's timetable, the Agenda,
  the days off and the announcements, for a grandparent or the other parent
  to subscribe to on their phone or in Google Calendar without a Home
  Assistant account. The link is in a new "Calendar link" sensor. Anyone
  with the link can see the calendar (no grades, absences or messages in
  it). Turning the option off and on again gives a new link and the old one
  stops working. The feed never makes the integration ask Librus for more.
- **Count lessons action.** `librus_synergia.count_lessons` answers "how many
  maths lessons before the test?": the lessons of a subject (a name, part of
  it, several, or an id) between two dates. Known weeks count from the real
  timetable (cancelled lessons left out unless asked for), further ones from
  the standard weekly plan; days off are skipped. The answer lists each
  lesson with its date, number, hours and source.
- **Lessons left before a test.** The Next exam sensor has `lessons_left`: how
  many lessons of the test's subject fall after today and before the test
  (cancelled ones left out), for the next test and for each one in
  `upcoming`. Today isn't counted, so the number stays the same all day.
- **Assist counts lessons.** A new Assist tool, `librus_count_lessons`,
  answers "how many maths lessons until the 4th of December?" the same way
  as the action.
- **A time for copied events.** `librus_synergia.sync_calendar` takes an
  `event_time` (e.g. `07:00`): copied tests, quizzes and trips become timed
  events at that hour instead of all-day ones, so a phone reminds about them
  at a useful time. An entry with its own time in Librus (a meeting at 17:30)
  keeps it and lasts an hour. Days off stay all-day. Copies already in the
  calendar are rewritten when the option changes. The Copy School Events to
  a Calendar blueprint has a "Give the copies a time" switch.
- **Parent to-dos from announcements (AI).** A new blueprint (41 now): every
  new announcement - and, optionally, the start of every new message - is
  read by your AI Task entity, and what you have to do (sign, pay, bring,
  return, sign up) goes to a to-do list of your choice, each task with its
  own deadline when the text gives one. Announcements that only inform add
  nothing. The text is sent to that AI service.

### Changed
- **Library 0.3.31.** The integration now uses `librus-synergia` 0.3.31, which
  renews a rejected session with the token as well.
- **Fewer password logins.** Librus drops a session after about 10 minutes
  without a request, so with the default 20-minute refresh nearly every
  refresh started with a full password login (about 70 a day). A rejected
  session is now renewed with Librus's own token refresh first, the way the
  Librus website does it, and the password is only used when that fails.
  Tested on a real account: after 11.5 idle minutes the token brought the
  session back. The diagnostics show how it went since Home Assistant
  started: `session_renewals` counts token refreshes and password logins,
  with the time of the last of each.

### Fixed
- **Older and later timetable weeks no longer fail with "HTTP 401".** A
  dashboard showing weeks outside this one and the next (a month calendar, the
  week arrows) sometimes logged "Failed to fetch the timetable for the week
  starting ... (HTTP 401) - showing the last copy". Two causes: when two weeks
  were fetched at once, the second gave up while the first was still logging
  in instead of waiting for that login; and a rejected session within 10
  minutes of the last login was never logged in again, although Librus drops a
  session after about 10 minutes without a request. Now the second week waits
  for the login, and the guard against repeated logins only covers the last
  2 minutes.

## 0.12.48

### Added
- **Latenesses get an event.** `librus_synergia_new_late` (date, type, lesson
  number, subject) fires when the student is marked late ("Spóźnienie"). Librus
  counts a lateness as being present, so `librus_synergia_new_absence` never
  covered it. Also a "New lateness" event entity, a "New lateness" trigger in
  the automation editor, a logbook line and a New Lateness Notification
  blueprint (40 blueprints). The first sync after updating only records the
  latenesses already there. The trigger can be limited to some subjects
  ("matem, fizyka").
- **Lateness counts on the Attendance sensor.** `late_count` (the school year)
  and `late_this_semester`, plus a `late` count in each `by_semester` entry.
  A lateness counts as being present, so it was never in the sensor's state.
- **Assist can read a whole message.** A new tool, `librus_get_full_message`,
  opens one message by the id `librus_get_messages` now gives each message,
  for questions where the start of the text isn't enough ("what does she need
  for tomorrow's assembly?"). Opening a message marks it read in Librus, so
  the tool is off by default: turn on "Let Assist open whole messages" under
  Configure. It only opens messages on the student's own lists.

### Fixed
- **Weekly AI summary made up after a failed run covered the wrong week.** When
  the scheduled run failed (for example the AI hit its output token limit) and a
  coordinator update made it up the next morning, the summary covered the 7 days
  up to the catch-up day instead of the scheduled week - a Monday catch-up said
  "3-9.11" and wrote about "a great start of the week". A made-up run now covers
  the week ending on its scheduled day (the next week starts the day after it),
  and the model is told the summary is late.

## 0.12.46

### Added
- **Russian, German and French.** The integration's own texts (entity names,
  Configure, services, triggers and conditions, repairs) are translated, and so
  are the logbook lines, the labels of the weekly AI summary report and the
  Language option for the AI summary. The companion cards follow. Librus data
  stays as the school writes it - use Subject and category names to translate
  those. (Thanks @snooppoland-cpu for the Russian translation)

## 0.12.44

### Fixed
- **Weekly AI Summary Report blueprint, "One message per section" didn't
  send.** The section list was stored with Jinja's `tojson`, which writes an
  emoji (the 🟢 status dots) as an escaped pair Home Assistant then read back
  as two broken halves, so the notify call failed with
  `UnicodeEncodeError ... surrogates not allowed`. Home Assistant's own
  `to_json` keeps the emoji whole. (Thanks @tOOmki for reporting)

### Changed
- **Weekly AI Summary Report blueprint, "One message per section".** An
  action written with `{{ message_full }}` or `{{ message_short }}` now
  sends the section too - it used to send the whole report once per
  section. New "Longest message" setting splits a section that is still
  too long for the messenger (about 700 for CallMeBot on WhatsApp) at line
  and sentence breaks. (Thanks @tOOmki for reporting)

### Added
- **Ukrainian and Portuguese.** The integration's own texts (entity names,
  Configure, services, triggers and conditions, repairs) are translated, and
  so are the logbook lines and the labels of the weekly AI summary report.
  The companion cards follow (0.16.35). Librus data stays as the school
  writes it - use Subject and category names to translate those.
- **A repair when a setting stops matching.** When a line under Configure
  matches nothing any more - the school renamed a subject, or a typo - in
  Subject and category names, Subject colours or Point grade thresholds per
  subject, a repair appears under Settings → Repairs naming the lines. Its
  Fix lists the subjects again with a field for your name (colours and
  scales are edited as text); it goes away once everything matches.
- **Your own names for subjects and grade categories** - for families where
  someone doesn't read Polish. Configure has a new step, **Subject and
  category names**: every subject of the student and every grade category in
  use is listed with a field for your name ("Edukacja matematyczna" ->
  "Maths", "kartkówka" -> "Quiz"); an empty field keeps the Librus name.
  Subject names are swapped where the integration builds its data, so they
  show everywhere: entity names, attributes, events, calendars, Assist, the
  weekly AI summary and every companion card. Category names cover
  ordinary, point and text grades (only the name changes, not the weight).
  Agenda categories keep their Polish names - tests are recognised by them.
  Subject colours and point scales accept the Librus name or yours, and a
  renamed subject keeps its colour. (Thanks @dyingstr for the idea)
- **School day end** sensor: when the school day really ends - the last
  lesson, or a later activity that day (Librus's own activities outside the
  timetable and the Other calendars with activities picked under
  Configure). Today's until it passes, then the next school day's;
  attributes `date`, `is_today`, `lessons_end` and `activity` (what ends
  the day, or none when the lessons do). School end stays the lessons' own
  end. The School Pick-Up Reminder blueprint can use either and says
  "kończy zajęcia (Basen)" when an activity ends the day.
- **Grade Changed Notification** blueprint: "Ola: ocena zmieniona
  (Matematyka): bz → 5", with the average before and after; deleted grades
  optional.
- **Daily Digest** blueprint: one message a day with everything new in the
  gradebook - grades (new and edited), absences and late arrivals, homework,
  new Agenda entries, timetable changes, messages and notes. Quiet days can
  be skipped. 39 blueprints.
- **Subject colours.** Every subject the student has gets its own colour,
  the same in every companion card: the School sensor's `subject_palette`
  (a slot 1-16 of the cards' palette, stable per subject name) and
  `subject_colors` - the ones you pick under Configure (Subject colours,
  one "Matematyka: #2563eb" a line; `subject_colors_unmatched` lists lines
  that didn't work).

## 0.12.42

### Added
- **Edited grades are remembered.** When a teacher changes a grade after
  giving it (a "bz" for missing homework turned into a 5, a weight changed),
  the grade now carries `changed_at` (when the integration noticed it) and
  `previous` (the fields before the first edit, e.g. `{"value": "bz"}`) in
  the subject sensors' `grades` / `text_grades` / `point_grades`, the
  Descriptive and Point grades sensors and the `get_grades` action - the
  companion cards put such a grade back at the top. Librus keeps no date of
  the change, so only edits noticed from this version on show; a whole
  category reweighted at once doesn't count. Kept until the school year
  ends. (Thanks @jarekprzybyl-netizen for the idea)
- **What appeared lately, for a timeline.** The Attendance sensor's new
  `recent` lists the latest absences and late arrivals (date, lesson,
  subject, `kind`: unexcused / excused / late). The Next exam sensor's
  `recently_added` lists the Agenda entries (any category) and the Cancelled
  lessons sensor's `recently_added` the plan changes that showed up in the
  last 30 days, with `seen` - when the integration first saw them, since
  Librus gives no date for that. Entries already there when you update
  aren't listed. The companion Recent activity card shows all of it.
- **Other calendars with activities** (Configure). Pick calendars of yours
  (Local Calendar, Google, ...) with activities Librus doesn't know about -
  an after-school club, day-care, a sports class - and their timed events
  show in the timetable calendar as activities outside the timetable, so
  every companion timetable card shows them, as do phones and Assist's
  calendar. All-day events are left out; School start / School end and At
  school still follow the lessons only. (Thanks @Lucaspog for the idea)

### Fixed
- **Tests on lessons without a teacher.** When Librus gave no teacher for a
  lesson (kindergartens, activities outside the timetable, a teacher missing
  from the school's list), the first line under it moved up into the
  teacher's place: the companion cards then showed "Sprawdzian: ..." as the
  teacher and lost the test tag and the room change. The teacher line now
  stays (empty).
- **No flood of "new message" after raising Messages to fetch per mailbox.**
  The older messages the larger lists bring in were announced as new, one
  notification each; the first lists after the change are now recorded
  quietly.
- **No forecast-changed events after changing the settings.** Editing the
  grade thresholds, the average mode or the point scales under Configure
  fired `librus_synergia_forecast_changed` for every subject whose forecast
  moved, though no grade had changed. The forecast now starts over quietly.
- **Test within 24 hours with a midnight time.** An Agenda test with the
  time 00:00 (Librus's "no time") turned the sensor on at midnight the day
  before and off at midnight - off during the school day of the test. Such
  a test now starts with the subject's first lesson, like one with no time.
- **Events found at startup on older Home Assistant versions.** They now go
  out a few seconds after Home Assistant has started: before 2026.7,
  automations arm their triggers only after the start, so they could still
  miss them.
- **No second weekly AI summary after changing its time.** Moving the day
  or time under Configure after this week's summary had gone out sent
  another one at once.
- **A grade edit isn't lost when the category list fails.** A grade's weight
  or counting that Librus couldn't give in one refresh was reported as
  "weight 3 → nothing", and the real change to 2 on the next refresh was
  then missed. The last known value now stays until Librus gives one.

### Changed
- **Fewer requests to Librus** - roughly 140 a day fewer per student with the
  default 20 minutes: the school library and the year's plan changes are
  checked every 6 hours (plan changes also at once when the timetable
  changes), activities outside the timetable every 6 hours while the school
  has none (still at once when a new week starts), and absence
  justifications once an hour instead of on every refresh. Weeks browsed in
  a timetable card no longer ask for activity kinds the school doesn't
  have, and ask for the others at the same time.
- The Test within 24 hours sensor works out the tests once per refresh
  instead of three times, and no longer writes its state when nothing
  changed.

## 0.12.40

### Added
- **Edited and deleted grades.** A grade the teacher changes after it was
  announced (a 1 corrected to a 5, another weight, no longer counting
  towards the average) fires the new `librus_synergia_grade_changed` event
  with `change: changed`, `changed_fields` and the `previous` values; a
  grade deleted from Librus fires it with `change: removed` and the grade
  as it was. Both carry the same fields as `librus_synergia_new_grade`
  (for ordinary grades also `average_before` / `average_after`), for every
  kind of grade (ordinary, point, text, descriptive, behaviour). Until now
  an edit only showed as a forecast change, and a deletion not at all.
  A grade counts as deleted once it is missing from two syncs in a row;
  more than five changes at once (a category reweighted) are recorded
  quietly, a new school year starts over without announcing last year's
  grades as removed, and a weight that only shows up once Librus lists the
  grade's category isn't an edit. With a *Grade changed* event entity, a *Grade
  changed or removed* trigger (filter by change and subject) and logbook
  lines ("zmieniona ocena 1 → 5 - Język niemiecki (prezentacje)").
- **Weekly AI summary, one message per section.** The Weekly AI Summary
  Report blueprint has a new "Send as" setting: "One message per section"
  runs your action once per section (grades, attendance, behaviour, next
  week, from the school), each with that section's full text and "(1/4)" in
  the title - for messengers that show only the start of a long message.
  The headline and warning go with the first message, the to-dos with the
  last one. `{{ part }}` / `{{ parts }}` give the message number and total.
  Re-import the blueprint to get it.

## 0.12.39

### Added
- **Librus triggers and conditions in the automation editor** (Home
  Assistant 2025.12 or newer; tested on 2026.10). Pick *New grade*, *Timetable change*, *New
  absence*, *New message* and the rest of the integration's events straight
  from the editor's list, with filters: grade kind, subject, "grade at most
  2", only unexcused absences, which mailbox, which kind of timetable
  change, and more. Conditions: *School day* (today / tomorrow), *At
  school*, *Test within 24 hours*, *Lucky number is yours*, *Absences to
  justify*. The target picks the student (none: every student). The trigger
  variables carry the event's data (`trigger.subject`, `trigger.value`...);
  the Librus item id is `trigger.item_id`.
- **Readable logbook entries.** Every Librus event shows in the logbook and
  on the student's device page as a sentence ("Ola: nowa ocena 5 -
  Matematyka (Sprawdzian)"), in Polish or English after Home Assistant's
  language.
- **System information.** Settings > System > Repairs > System information
  shows whether Home Assistant reaches Synergia, the Librus login and
  Wiadomości, each student's connection status, the oldest last successful
  update, the failing parts of Librus and the library version - no names.
- **School Alarm on an Android Phone** blueprint. Every evening before a
  school day it sets an alarm in the phone's clock app for a set time
  before the first lesson (later when the day starts with lesson 2, none on
  days off). Android with the Home Assistant app only.
- Every `librus_synergia_*` event carries `device_id` (the student's
  device).

## 0.12.37

### Added
- **Test within 24 hours** binary sensor: on from 24 hours before a test or
  a short test in the Agenda until it starts (the entry's own time, else
  that day's first lesson of the subject, else the day's first lesson).
  Switches exactly on time; `exams`, `tests` and `quizzes` in attributes.
- **Tests on the lesson in the Timetable calendar.** A lesson whose subject
  has a test in the Agenda that day gets a "Sprawdzian: ..." or
  "Kartkówka: ..." description line; the companion cards show it as a tag.
- **Grades that don't count towards the average.** Each entry of a subject
  sensor's `grades` attribute carries its category's `weight` and
  `counts_to_average` (Librus's "Licz do śr."), so cards can mark them.

### Changed
- **Weekly AI summary: a clear hint when the AI runs out of room.** When the
  provider stops because the answer hit its output limit (Claude: "reached
  the output token limit"), the error on the sensor and in the toast now
  says what to change: raise the maximum tokens in the AI Task entity's
  settings (about 8000) or turn thinking off. Claude's default of 3000
  tokens, with thinking counted in, is often too little for the summary.

## 0.12.35

### Fixed
- **Events found right after a restart reach automations.** A grade (or a
  note, a message, a forecast change...) added while Home Assistant was off
  or restarting fired its `librus_synergia_*` event during the start, before
  any automation was listening: its notification never came, and the item
  was recorded as seen, so it was never announced later either. The first
  refresh runs while Home Assistant is still starting - its events are now
  held until Home Assistant has started (automations armed, event entities
  in place) and then fired, in the order they came. They are saved together
  with what has been seen, so reloading the integration (or changing its
  options) while Home Assistant starts, a failed setup or another restart
  before the start has finished doesn't lose them either: the next start
  fires them.

## 0.12.34

### Added
- **Activities outside the timetable in the timetable calendar.** Synergia's
  timetable page has three extra lists: extra activities ("zajęcia
  dodatkowe"), the individualised learning path (ZŚK) and one-to-one
  teaching (NI). They now show in the Timetable calendar next to the lessons,
  at their own times (they don't follow the bell), with the teacher and room;
  a cancelled one gets "(odwołane)" like a lesson. Each kind can be switched
  off under Configure -> Settings -> "Activities outside the timetable" (all
  on by default). This week and next are asked for once an hour (one request
  per kind); other weeks with their timetable when a dashboard asks. They
  don't count as lessons: school start and end, attendance and the bell
  schedule stay as they were. Needs librus-synergia 0.3.30. (Thanks
  @Flower7C3 for reporting)

## 0.12.32

### Added
- **Language of the weekly AI summary.** Configure -> Weekly AI summary has a
  new "Language" choice: Automatic, Polish or English. Automatic keeps the old
  behaviour and follows Home Assistant's server language (Settings -> System
  -> General), not the language of your user profile, which is why an
  English-language Home Assistant always got an English summary. The labels
  in the `librus_synergia_weekly_summary` event follow the same language.
  (Thanks @pmajkutewicz for reporting)

## 0.12.30

### Added
- **Weekly AI summary for the parent and the student.** "Written to" under
  Configure -> Weekly AI summary has a third choice, "Parent and student":
  each week two separate texts are written (two AI Task calls), one to the
  parent and one to the child. `librus_synergia_weekly_summary` fires once
  per text, with `audience` telling which. The Weekly summary sensor keeps
  the parent's text as its state and attributes, and a new `versions`
  attribute holds both. The Weekly AI Summary Report blueprint has a new
  "Version" input (Any / For the parent / For the student) - make one
  automation per phone. With "Any" (the default) one automation sends both.
  (Thanks @xdw15c for the idea)

## 0.12.29

### Fixed
- **Point grades count in the badges, the good grade streak and the rank.**
  With `point_grade_thresholds` set, a point grade now counts like a 1-6
  grade: as the grade its percentage makes on its subject's scale (the
  forecast's thresholds) - a 100 % quiz is a six, a 45 % test breaks the
  streak. Before, only 1-6 grades counted, so a student graded mostly in
  points had few sixes, a streak that ignored half the grades and a rank
  from the 1-6 grades alone. Badges: sixes, hat-trick, good grade streak,
  test ace (a point test by its category name), subject star (a point
  subject's percentage so far) and no ones; comeback stays 1-6 only (a point
  grade has no link to the grade it improves). The rank's average adds each
  point-graded subject at its forecast grade, weighted by its number of
  point grades - the same average the Hero card shows. Without a scale
  nothing changes. The weekly AI summary gets the same streak as the sensor.
  With a scale the Rank's `average` can differ from the Overall average
  sensor, which stays 1-6 grades only.

## 0.12.28

### Added
- **Copy to calendar that keeps up.** New action
  `librus_synergia.sync_calendar` copies tests, trips, meetings and days off
  into another calendar (e.g. a family Google Calendar) and keeps the copies
  up to date: a test moved to another day is moved there too, a cancelled
  one is removed. Every copy carries a short `[librus-sync:...]` tag in its
  description, so only those are ever changed - events people added by
  hand and another child's copies stay untouched. Optional category filter,
  title prefix (e.g. the child's name) and a dry run. The "Copy School
  Events to a Calendar" blueprint now uses it and also runs when an Agenda
  entry changes; events it copied before are taken over, not duplicated.
  Moving and removing need a calendar that allows editing and deleting
  (Google, Local Calendar); otherwise new entries are still added.
- **Absences calendar.** One all-day entry per day with an absence or a
  late arrival: "Nieobecność nieusprawiedliwiona (3 lekcje)", the lessons
  and subjects in the description, and "Usprawiedliwienie wysłane" once a
  justification was sent. Built from the attendance already fetched.
- **Live lesson on the lock screen.** New blueprint "Live Lesson on the Lock
  Screen": the lesson happening now, its room and a countdown to the bell,
  or during a break what comes next - with a progress bar for the school
  day. A Live Update on Android 16+, a Live Activity on iOS 17.2+ (Home
  Assistant 2026.7+), an ordinary updating notification on older phones.
  It updates only when a lesson starts or ends.
- **Emoji in calendar titles** (option, off by default): "📐 Matematyka",
  "📝 [Sprawdzian] Chemia: ..." in the timetable and Agenda calendars and
  in calendar copies - easier to read on a phone or a watch. The companion
  cards show titles without it.
- **New point grades fire `librus_synergia_new_grade`.** Schools grading
  in points never got a notification for a new point grade - only 1-6,
  text and descriptive grades fired the event. Point grades now do too,
  with `kind: point`, the points as `value` and `points` / `max_points` /
  `percentage`, the category, weight and teacher. The ones already in the
  diary are taken in silently on the first sync. The New Grade Notification
  blueprint shows them as "17/20 pkt (85%)" (or "9,47/10 pkt"), and the Low Grade Notification
  blueprint leaves them out (their value is points, not a 1-6 grade).
- **New behaviour grades fire `librus_synergia_new_grade`** with
  `kind: behaviour`: `value` is the short form ("bdb", or the points),
  `name` the full one ("bardzo dobre"), `month` the month it is for. The New
  Grade Notification blueprint shows "Ocena z zachowania: bdb (bardzo
  dobre) za październik"; the Low Grade Notification blueprint leaves them
  out. Nothing fires while behaviour grades are turned off in the options.
- **New messages in the substitutions, alerts and justifications
  mailboxes fire `librus_synergia_new_message`** too (only schools that use
  these mailboxes have them). Every new-message event now carries
  `mailbox`. Both message blueprints label these messages ("Nowa wiadomość
  (Zastępstwa) od ...") and have an "Other mailboxes too" switch (on by
  default); the read button marks the message read in the right mailbox. A
  mailbox without an unread count in Librus is checked hourly, so its
  messages can arrive up to an hour late.

### Changed
- **The class as the device model.** The device page shows "Klasa 7a by
  Librus" instead of "Synergia by Librus", and follows the class into the
  next school year.

## 0.12.26

### Added
- **The semester in numbers.** The Overall average sensor has a
  `semester_summary` attribute with each semester summed up: the average
  and how it changed in the last 30 days (with a week-by-week series), how
  many grades and of which kind (1-6, tests, pluses, corrections), the best
  week, every subject's semester average, attendance with absences by
  weekday, lessons held and cancelled, praise and remarks, homework, tests
  done and still to come, trips and badges. It feeds the new Semester in
  numbers card. No extra requests to Librus.

### Changed
- **Icons that follow the state.** Every icon now comes from the
  integration's `icons.json`, and many change with the state: the averages
  and the grade forecast show the grade they point to (a circled 1-6), Rank
  shows its tier, the count sensors switch to a calm icon at 0 (messages,
  announcements, unexcused absences, pending justifications, plan changes,
  homework), the streaks show a flame that goes out at 0, Lowest subject
  attendance warns below 75% and 50%, Connection status shows a broken link
  during an outage, the school-day sensors show a sofa on a day off, and
  the lucky number shows a party popper on the student's own number. The
  calendars and every action got their own icon too. Icons that depend on
  a number need Home Assistant 2025.6 or newer; older versions show the
  plain icon there.
  If you set an icon yourself in the entity settings, yours still wins.

## 0.12.24

### Added
- **Tests this week and next.** The Next exam sensor has `this_week` and
  `next_week`: how many tests (`tests`) and short tests (`quizzes`,
  "kartkówka") the Agenda has in that Monday-Sunday week, with each one's
  day, subject and category (`items`). Also there when no test is coming.
- **New blueprint: Heavy Week Ahead.** On the days and at the time you pick
  (Sunday 18:00 by default) it counts the tests in the coming week and
  notifies when there are at least 3: "Ola: w nadchodzącym tygodniu 3
  sprawdziany i 2 kartkówki - pon Matematyka, wt Biologia (kartkówka), ...".
- **New blueprint: New Message With a Read Button.** A notification on a
  phone with the Home Assistant app for every new Wiadomości message, with
  a **Przeczytane** button that marks it read in Librus
  (`mark_message_read`) and clears the notification.
- **Behaviour grade history.** The Behaviour grade sensor has `history`:
  every grade of the year, oldest first, with `month` - the month the grade
  is for ("2026-09"), read from a "za IX/26" comment, else the month it was
  added. The Behaviour grade card draws a month strip from it.
- **New blueprint: New Announcement With a Read Button.** A notification on a
  phone with the Home Assistant app for every new announcement, with the
  start of its text and a **Przeczytane** button that marks it read in Librus
  (`mark_announcement_read`) and clears the notification.
- `librus_synergia_new_announcement` now carries `content` (the first 500
  characters).

## 0.12.22

### Added
- **The average change in the new grade event.** `librus_synergia_new_grade` now
  carries `average_before` and `average_after`: the subject's average without
  and with the new grade, computed like the subject average sensor. The New
  Grade Notification blueprint shows it as "Średnia: 4,20 → 4,35" (new
  input "Show the average change", on by default).
- **Absences left per subject.** The Lowest subject attendance sensor now
  estimates, for every subject, how many more lessons can be missed this
  semester before more than half of them are missed (the point past which
  a student can be left unclassified): `absence_budget` (per subject:
  `left`, `absent`, `allowed`, `held`, `remaining`),
  `fewest_absences_left` / `fewest_absences_left_subject`,
  `absence_budget_semester` and `absence_budget_until`. The lessons still
  to come are counted from the known timetable weeks and the standing
  weekly plan, skipping free days; no extra Librus requests. A subject that
  isn't in the student's plan (e.g. religion they don't attend, with a few
  old records) gets no estimate. Assist's attendance answer and the weekly
  AI summary include it too.
- **New blueprint: Few Absences Left.** Notifies once only a few lessons
  of some subject can still be missed this semester.
- **New action: `librus_synergia.mark_message_read`.** Marks Wiadomości
  messages read - one, a few, or every unread one on a mailbox's list.
  Wiadomości has no separate "mark read" call, so each message is opened,
  exactly as reading it in Librus does; the unread count drops straight
  away.

## 0.12.20

### Added
- **More for point-graded subjects.** A subject average sensor of a subject
  graded in points now also has `points_earned` / `points_possible` (the
  weighted sums behind its percentage), `points_percentage_semester_1` /
  `_2`, `forecast_points_earned` / `forecast_points_possible` (on the
  forecast's basis) and `points_statistic_id`. The grade-average history in
  long-term statistics gets a daily percentage series for each point-graded
  subject ("<student> - punkty <subject>", unit %). The companion cards use
  these for the Grade simulator, Grade goal, Semester comparison and Grade
  trend. (Thanks @keysim86 for the idea)
- **Point grade thresholds per subject.** New option under Configure,
  "Point grade thresholds per subject": one subject a line, e.g.
  `fizyka: 30, 50, 70, 85, 96` (case and Polish letters don't matter). Those
  subjects' point grades are forecast on their own scale; the rest use the
  general "Point grade forecast thresholds" (or stay out if that's empty).
  The Grade forecast sensor shows `point_thresholds_by_subject` and
  `point_thresholds_unmatched` (entries that matched no subject or had
  unusable numbers); a subject sensor shows the scale it uses in
  `point_thresholds`. (Thanks @keysim86 for the idea)
- **Class free days have a name.** A class's free day comes from Librus
  without a name of its own; the Free days calendar now shows its type
  ("Wycieczka", "Rekolekcje"...) instead of a plain "Dzień wolny". One more
  request a day (`Calendars/ClassFreeDays/Types`); a school that doesn't
  allow it just keeps "Dzień wolny". (Thanks @keysim86 for reporting)
- **Free days that free only some lessons.** Such a day shows as
  "Rekolekcje (lekcje 3–4)" in the Free days calendar, with the lessons'
  times in the description. It no longer counts as a day off for the
  school-day sensors (School day today/tomorrow, In school, School start/end),
  and the weekly AI summary and Assist say only those lessons are off.
  (Thanks @keysim86 for reporting)

### Changed
- **librus-synergia 0.3.29.** The free days calendar now uses the library's
  own filter for the student's class (the library had the same bug the
  integration fixed in 0.12.18, now fixed there too) - the integration's
  copy of the filter is gone. Nothing changes in what you see.

## 0.12.18

### Added
- **Mark announcements read.** New action `librus_synergia.mark_announcement_read`
  marks school notices read in Librus, the same as opening them there: one
  or more ids (`id` from the Unread announcements sensor's `notices`), or
  every unread notice when no id is given. The notices show read straight
  away. The Announcements card does it when you open an unread notice and has
  a "mark all read" button. A notice that's already read counts as done
  (Librus answers it with HTTP 400 `InvalidRequest`, seen live). Needs
  librus-synergia 0.3.27.
- **Messages to fetch per mailbox** (Configure, 10-50, default 10): how many
  of the newest messages each mailbox list holds - received, sent, archive
  and the others - and so how long the Messages card's lists can get. A
  changed value shows on the first refresh after saving (the lists kept from
  before are fetched again).
- **Point-graded subjects in the grade forecast.** New option "Point grade
  forecast thresholds (%)": the minimum percentage of points for a 2, 3, 4, 5
  and 6 (e.g. `40, 55, 75, 90, 98`). With it, a subject graded only in points
  (`PointGrades`) gets a forecast from its percentage - the same percentage
  the subject sensor shows - so it counts in the Grade forecast sensor (report
  card average, at risk, declining), the Grade at risk binary sensor, the
  honours badge, the AI summary and Assist. Its entry in the forecast's
  `subjects` has `percentage` set, and `average`/`next_grade_at` are
  percentages; "how many 6s/1s" don't apply (`null`). A subject with 1-6
  grades keeps its usual forecast - the two scales aren't mixed. Empty (the
  default): point-graded subjects stay out, as before - there's no common
  scale to assume. The Grade forecast sensor also shows `point_thresholds`.
  The `librus_synergia_forecast_changed` event gained `percentage` (set for
  a point-graded subject), and the Grade Forecast Changed blueprint shows
  "(60,8% punktów)" for such a subject instead of an average.

### Fixed
- **Free days calendar: only the student's own class.** Librus answers
  `ClassFreeDays` with the free days of every class in the school (each
  tagged with its class), and all of them landed in the calendar - at a
  school with many classes, other classes' trips and work placements made
  school days show as free (and the free days card showed "ongoing" on a
  normal school day). Class free days are now kept only for the student's
  class (`Classes`); school-wide free days are unchanged. If the class is
  unknown, nothing is dropped, as before.

## 0.12.16

### Fixed
- **Writing messages on kindergarten accounts** (seen in a tester's
  diagnostics):
  - "wychowawca" finds the group's tutor even though Librus offers a
    kindergarten account no tutors group - the tutor is matched by name
    (from the class) among the teachers.
  - Every recipient group Librus offers is read, not only a fixed list - e.g.
    "Logopeda" (speech therapist). Parent councils, custom groups and
    Librus's support account are still left out.
  - A group or the subject list Librus refuses (a kindergarten account gets
    HTTP 403 on the subject list) no longer triggers a password login each
    time the recipient list is read.
- Diagnostics no longer include the school's street address (street,
  number, post code); the school's name and town stay.

Needs librus-synergia 0.3.25.

## 0.12.15

### Changed
- **Timetable: a cancelled lesson held alongside another one joins it.**
  When only the parallel lesson is called off (e.g. the support teacher,
  "Wspomaganie") and the other lesson still takes place, the slot shows as
  one entry - "Edukacja wczesnoszkolna (Wspomaganie odwołane)" - with an
  "Odwołane: Wspomaganie – <teacher>" line in the description, instead of
  two entries. A slot cancelled entirely, and a cancelled lesson with its
  substitution, still show as before. Only with "Merge lessons held at the
  same time" on (the default).

## 0.12.14

### Added
- **Diagnostics show the message recipient groups** Librus offers the
  account (group ids and names, whether the integration reads them, head
  counts per group, errors) - no person's name. Helps with schools and
  kindergartens that name their groups differently.

### Fixed
- One recipient group Librus refuses (e.g. a 404) no longer empties the
  whole recipient list; the other groups still work and the refusal shows in
  the diagnostics.
- **A reply in a thread showed "Librus didn't confirm the message - it may
  have been sent" although it went out.** Librus answers a reply without the
  confirmation a new message gets; any success answer now counts as sent
  (librus-synergia 0.3.24). The service then returns `message_id: null`, so
  the Messages card shows no Withdraw button for that reply.
- When a send may have gone out, the sent messages are fetched right away
  too, so they can be checked before trying again.
- The "may have gone out" error is short now ("Not sure the message went
  out - check Sent before trying again."); the technical cause goes to the
  Home Assistant log.

## 0.12.13

### Added
- **Writing messages (Wiadomości).** New services:
  - `librus_synergia.send_message` sends a message to the class tutor
    ("wychowawca"), a subject's teacher ("Matematyka"), the secretary's office
    ("sekretariat"), someone by name or by account id - or, with `reply_to`, a
    reply to a received message in its thread. Returns Librus's message id.
  - `librus_synergia.withdraw_message` withdraws a message you sent, while
    Librus still allows it.
  - `librus_synergia.get_message_recipients` lists who a message can go to
    (read-only).
  Sending is **off by default** - turn on "Allow sending messages (beta)"
  under the integration's Configure (changing it doesn't reload the
  integration). The Unread messages sensor shows it as `sending_enabled`.
  Right after a send or a withdrawal the sent messages are fetched again
  (one request), so the message shows in the Messages card's Sent tab at once. A message is sent once and never retried; when Librus doesn't
  confirm it, the error says whether it may have gone out. At most 10
  messages an hour per student, a name that matches several people is
  refused instead of guessed, and `dry_run` shows who would get what without
  sending (also with sending off). Not offered to Assist or the AI summary.
  The send, reply and withdraw requests follow Librus's own web app and
  haven't been confirmed on a live account yet. Needs librus-synergia 0.3.23.
- `get_message` also returns `no_reply` (Librus doesn't take a reply to it) and
  `can_withdraw` (a sent message that can still be withdrawn).

### Fixed
- **Blueprints can be saved again.** 29 of the 31 blueprints put the
  notification action in a way Home Assistant refuses: the automation editor
  stores an action input as a list, and the blueprint placed that list inside
  its own action list, so saving failed with "Message malformed: expected
  dictionary at 'actions[1]'". The action is now wrapped in a `sequence`.
  Re-import the blueprints (or update them in Settings > Blueprints) to get
  the fix. A test now checks every blueprint with an action given the way the
  editor stores it.

## 0.12.11

### Added
- **Library books.** A new "Library books" sensor counts the books the
  school library lent to the student; its `books` attribute lists them
  (title, author, lent on, due date, can be extended). For the free
  textbooks lent for the whole year, Librus's due date is nominal and has
  usually passed, so nothing treats it as overdue. A new
  `librus_synergia_library_changed` event (and a "School library" event
  entity) fires when a book is lent or returned.
- **Return Library Books blueprint.** Reminds you on chosen days before the
  school year ends (by default 14, 7 and 2 days before) when the student
  still has library books, with their titles.
- **Cancelled lessons this year.** A new sensor counts every lesson
  cancelled since the school year started - not just in the two timetable
  weeks. Attributes: `substitutions`; `lessons_held` and `cancelled_percent`
  (the share of lessons that didn't take place); `since`; `by_subject` and
  `by_month` (cancelled and substituted per subject and per month); `by_date`
  (each day's changes, for a calendar); and `recent` (the latest 10 changes
  with the replacing subject and teacher).
- Assist's school info tool lists the library books and the year's
  cancelled lessons and substitutions per subject.
- **Point grades in Assist.** At a school grading in points, the grades tool
  lists them (points, maximum, percent, category, teacher) with the
  percentage per subject.
- **The weekly AI summary mentions cancelled lessons.** Lessons the school
  cancelled or covered with a substitute that week, and the totals for the
  school year, go into the Attendance section.
- A school without the library module, or an account that can't read the
  year's plan changes, gets an empty sensor - not a repair issue.
- Needs librus-synergia 0.3.22.

### Changed
- **Agenda entries show their time.** When Librus gives an Agenda entry a
  time (a parent-teacher meeting at 17:30, say), the event description now
  starts with it ("17:30 · Zebranie z rodzicami ..."). The entries stay
  all-day. Parent-teacher conferences show "17:30" instead of "17:30:00".
  Automations can read the time from the description, as in the
  "Parent-teacher meeting: leave on time" recipe on the wiki's
  Automation ideas page.

## 0.12.9

### Fixed
- **Kindergarten substitutions no longer show twice.** On a day with a
  substitution, Librus sends both the replaced block (`substituted`) and the
  blocks that replace it (`substitution`), and both were shown as
  substitutions. Now only the replacements are shown, each naming the
  planned teacher ("Zastępstwo za: ..."); a replaced block that nothing
  replaces shows as cancelled. Comes from
  librus-synergia 0.3.21. (Thanks @Lucaspog for reporting and for sending the
  diagnostics that made this fix possible)

## 0.12.8

Everything from 0.12.7-beta.1 (released as 0.12.8, so HACS updates the beta
too), plus:

### Added
- **Kindergarten timetable entries in diagnostics.** A substitution on a
  kindergarten account shows up twice, both marked as a substitution: so far
  only the ordinary `planned` entry type has been seen, so the replaced block
  and the one replacing it can't be told apart yet. The diagnostics file's
  `kindergarten` section now lists the polled weeks' entries by type: how
  many, every field's value shape and a few dates and times. No names or
  ids; a link to another entry shows as `ref:<type>`.

### Changed
- **A new README**: an animated banner, a new 45-second trailer and 3-minute
  tour, a stats strip, feature tiles, and the weekly AI summary, card wall and
  get-started sections redone from the real cards. The SVG graphics are built
  by `tools/readme_graphics.py`. Every graphic fills the full width, also in
  HACS, and the film's banner links to the video (HACS shows no player).
- **Long-term statistics only where a trend over the school year makes
  sense.** Absences, unexcused absences, the lowest subject attendance and
  the grade forecast keep them. The overall and subject averages (whose
  history the integration already writes as its own statistics - the ones a
  Statistics graph card uses) and the "right now" counters and streaks
  (unread messages and announcements, homework, notes, justifications,
  descriptive and point grades, the three streaks) no longer add an hourly
  statistics row each, forever. Home Assistant may list them under
  Developer tools → Statistics as no longer having a state class; their old
  statistics can be deleted there.

## 0.12.6

Everything from 0.12.5-beta.1 to beta.11 (released as 0.12.6, so HACS
updates the betas too). Uses [librus-synergia 0.3.20](https://pypi.org/project/librus-synergia/0.3.20/)
(installed on its own).

### Added
- **20 badges, counted from the whole school year.** Besides the first six
  and the good-grade / attendance / behaviour streaks: sixes collector
  (5/10/25), hat-trick (3 sixes in a week), a test at 5 or more, subject star
  (average 5.5+), honours average (after the school year ends), comeback (a
  correction to a higher grade), a semester without a 1, a full month without
  absence or lateness, punctuality (30 school days without being late),
  perfect attendance in a subject (20 lessons in a row), first praise,
  praises (3/5), exemplary behaviour, lucky number, homework ticked in the
  to-do list (10/25) and the finished school year. Each badge keeps the date
  it was earned, also for ones earned before installing; badges belong to one
  school year and start over quietly in September. The Rank sensor has
  `badges` (tiers, earned dates, progress) and `achievements` (`key`,
  `title`, `date`); the achievement event carries `date`. Existing badges are
  recorded silently once, and only badges dated within the last 7 days are
  announced.
- **Averages use the school's own `+` and `-` values** (`GradingSystem`, read
  once a day); averages, forecast, rank and the AI summary follow it. A
  school that doesn't share it gets +0.5 / -0.25 as before.
- **The new descriptive grading for grade 1** shows up in the Descriptive
  grades sensor (with `requirements`), `get_grades`, Assist, the AI summary
  and the new-grade event. No such grade has been seen yet, so the field
  mapping may need a fix once one appears.
- **Read receipts for messages you sent**: `outbox_recent` has `read_by`,
  `read_count`, `receivers_count`; new event `librus_synergia_message_read`
  and a *Message read* event entity; `get_message` returns `receivers`.
  `get_message` also accepts `outbox` and `archive/inbox`.
- **School documents download through Home Assistant**
  (`/api/librus_synergia/school_file/<device>/<file id>`, nothing saved).
- **The whole notice board**: the Unread announcements sensor has `notices`,
  the latest 15 notices with a `read` flag (Librus marks a notice read once
  it's opened anywhere, so the unread-only `recent` was usually empty).
- Subject averages: `semester_grade` and `proposed_final_grade` (see below).

### Changed
- **Next lesson `minutes_until` and Current lesson `minutes_left` are gone.**
  Use `start` / `end`; the sensors now change exactly when a lesson starts
  or ends.
- **Next exam `upcoming[].days_until` is gone** (the top-level `days_until`
  stays) - work it out from `upcoming[].date`.
- **Subject average `final_grade` is now the real year-end grade**; the
  proposal is `proposed_final_grade`, new `semester_grade`.
- **Status `last_attempt` is the last failed attempt** (empty while
  everything works); a good cycle shows in `last_success`.
- **Unread announcements `recent` no longer carries the notice text** - it
  is in `notices`.
- **Timetable calendar**: this week and next come from every refresh; other
  weeks are fetched when asked, up to 12 weeks back or ahead.
- Assist's timetable tool reports `change` (cancelled, substitution, room
  change, moved); AI-summary dates carry the weekday.
- New entries get "Hide subjects without grades" on by default.
- Blueprints: "Time to leave" fires only before the first lesson; the
  morning briefing says "first" or "next" lesson and only for today; the
  trip reminder only covers tomorrow's trips; the unexcused-absence notice
  sends one message per batch of absences; new optional inputs
  `school_start_entity` and `unexcused_absences_entity`.

### Fixed
- **Messages stuck as "module not enabled" after a restart** (logins
  replacing each other); forced logins now happen one at a time, a "no
  access" answer is checked again, and a short one keeps the last messages
  (Status "degraded"). A failed Wiadomości fetch keeps the last messages too.
- **Every reload kept the old copy of the integration in memory.**
- **After a restart, school data saved hours earlier could pass as fresh**
  for up to a day; saved data is now written when Home Assistant stops and
  carries its own time - and a restart after a quiet spell no longer
  refetches all daily data.
- **Calendar weeks fetched on demand** can't cause repeated logins (15-minute
  back-off after a failure, nothing while Librus is down, no second forced
  login within 10 minutes) and no longer mark the whole timetable as failed.
- **Homework list kept the oldest items**: `recent` lists what's due from
  today first (soonest first), then the last month (newest first), 30 in all.
- **Today's and next week's lessons in the cards come from the latest
  refresh** (a substitution could show up to a day late).
- **The Agenda calendar** no longer shows yesterday's entry as the current
  one; Agenda and Free days return entries in date order.
- **Diagnostics hide much more**: extra AI context, register number, account
  ids, receivers, trip details, file names, justification messages, teacher
  names, substitution notes, descriptive-grade requirements, the school's
  e-mail and phone, and every `LID-...` id (also inside error texts).
- **Removing the integration** also removes its saved weekly summary, saved
  data and grade-average statistics; unloading one of several students keeps
  the services and the Assist API for the others.
- **Kindergarten accounts** keep the child through school breaks, and a child
  who moved to grade 1 gets the normal timetable again.
- **Read receipts** survive a failed sent-mail fetch and a restart; "Message
  read" right after a restart names the student.
- A homework file whose Synergia web session expired is downloaded after a
  fresh login; attachment downloads check the ids first and error pages no
  longer repeat Librus's text.
- Day-dependent sensors (school day, in school, school start/end, lucky
  number) update at midnight and at the first / last lesson instead of
  polling every minute.
- The grade-scale repair issue clears itself when the school doesn't share
  its scale; an unknown school document answers 404; the good-grade streak
  uses the school's scale; subject sensors of a subject gone from Librus are
  removed; last year's homework ticks don't count toward this year's badge.

### Performance
- **About 40% fewer requests to Librus on a normal refresh** (~24 → ~15):
  missing mailboxes checked daily, categories and types read daily with the
  other school data (at once when an unknown one appears), comments only when
  a new one appears, the lucky number at most hourly, message lists only when
  a mailbox's unread count changes, rarely filled lists hourly, at most 6
  requests at a time.
- **A refresh whose Librus answers didn't change writes no entity states**
  and skips building the data, the forecast and the badges.
- One attendance summary and one average pass serve every sensor; timetable
  events are built once per refresh; the grade-average history recalculates
  only from the first changed day; saved state is written only when
  something changed.
- Long or fast-changing attributes are no longer stored in the history
  database; event entities subscribe only to their own student's events.

## 0.12.4

Everything from 0.12.3-beta.1 and beta.2 (released as 0.12.4, so HACS updates
the betas too).

### Fixed
- **Descriptive grades show the real grade** (#13). A "6" in Synergia came
  through as `3`: Librus keeps the shown grade in a different field.
  Needs librus-synergia 0.3.13 (installed on its own).

### Added
- **Descriptive grades: what each one is for, who gave it, and the comment**
  (#13). The Descriptive grades sensor has a `grades` attribute with every
  grade (`recent` keeps the newest five), each with `skill` (e.g. "Ekspresja
  muzyczna. Śpiew" - what Synergia shows as the category), `teacher`,
  `comments`, `date` and `semester`. `get_grades` returns them as
  `descriptive_grades`, and Assist's grades tool includes the skill, teacher
  and comment. The skill names and comments are only fetched for students
  who have descriptive grades (the skill list once a day).
- **A new descriptive grade sends the "new grade" notification too** (#13).
  `librus_synergia_new_grade` fires with `kind: descriptive`, the skill as
  `category` (and `skill`), the teacher and the comments; the *New grade*
  event entity and the New Grade Notification blueprint pick it up. Existing
  grades are recorded silently, also when descriptive grades are switched on
  later.
- **The weekly AI summary includes the week's descriptive grades**, with the
  skill, teacher and comment.

### Changed
- **Lessons held at the same time are one calendar entry** (#14). A subject
  plus Wspomaganie (a support teacher), or split groups, used to show as two
  entries with the same hours. The Timetable calendar now shows one entry,
  e.g. "Edukacja wczesnoszkolna + Wspomaganie", with all teachers and rooms.
  On by default; turn off *Merge lessons held at the same time* under
  Configure to keep them apart. A cancelled lesson and its substitution
  always stay two entries.

## 0.12.2

Everything from 0.12.2-beta.1 to beta.5.

### Added
- **What to catch up after an absence.** The *Lesson topics* sensor has a
  `catch_up` attribute for the latest absence (within three weeks): the
  period (`from`, `to`, `days`), the day the student was back (`back_on`,
  `back_today`), the lessons missed with their topics and the homework given
  meanwhile. New blueprint **What to Catch Up After an Absence** sends it on
  the day back at school (30 blueprints).
- **Sent messages and the archive.** The *Unread messages* sensor has
  `outbox_recent` (messages you sent, each with a `receiver`) and
  `archive_recent` (past school years, read once a day). `get_message` opens
  them with `mailbox: outbox` / `archive/inbox`. `missing_mailboxes` lists
  the mailboxes the account doesn't have (Librus answers 404), so the
  Messages card can hide them.
- **Homework attachments.** *Homework assignments* `recent[].attachments`
  lists the files a teacher attached (`id`, `filename`), and
  `/api/librus_synergia/homework_attachment/<device id>/<attachment id>`
  passes one straight from Librus to the browser. Checked with a real file:
  the download goes through a sandbox.librus.pl waiting page that can take
  over 30 seconds the first time and now and then rejects a download key;
  the integration waits up to about two minutes and retries with a fresh key.
- **Assist:** the attendance tool says what to catch up on after the latest
  absence (missed lessons with topics, homework given meanwhile); the
  messages tool lists sent messages; homework comes with the names of its
  files (also in the weekly AI summary).

### Fixed
- New-item events: when a part of Librus is missing on the very first
  refresh (Wiadomości not answering, homework, trips, documents or text
  grades failing), or when messages or announcements are switched on later,
  or a timetable is published later, the items that show up then are
  recorded silently instead of arriving as a batch of "new" notifications.
- A mailbox the account doesn't have (Librus answers 404, seen for alerts,
  substitutions and justifications) no longer marks messages as degraded,
  and one failing mailbox no longer empties the others.
- A failed attachment download or timetable week now logs why.
- No more deprecation warning about `DeviceEntry.config_entries` (it would
  stop working in Home Assistant 2027.10).

### Changed
- Requires librus-synergia 0.3.12.

## 0.12.1

Everything from 0.12.1-beta.1.

### Added
- **What to revise for a test.** The *Next exam* sensor lists, for the next
  test and for each one in `upcoming`, the topics taught in that subject since
  the previous test in the same subject (or since the start of the school
  year): `topics` (date, lesson number, topic, `absent`), `topics_since`,
  `missed_topics`, `more_topics`. New blueprint **What to Revise Before a
  Test** sends them a few days ahead (29 blueprints).
- **Changes to the usual timetable.** A new sensor compares this week and
  next with the standing weekly plan Librus keeps (`TimetableEntries`): the
  state is how many lesson slots from today on differ, `changes` lists them
  (cancelled, missing, extra, another subject, another room, a weekday
  without lessons). The standing plan is read once a day.
- **Ask Assist knows more.** A new tool, `librus_get_lesson_topics` (what was
  taught, which lessons the student missed), and the existing tools now
  cover the topics to revise for each test, school trips, differences from
  the usual plan, text and descriptive grades, the justifications sent with
  the school's decision, and the school's documents (eight tools).
- **The weekly AI summary sees more:** the topics of the lessons missed this
  week, the topics to revise for next week's tests, school trips, new school
  documents, waiting or rejected justifications, and text grades.
- Absence justifications: each entry in `recent` carries `decision`
  (`accepted` / `rejected` / `pending`).

### Changed
- Requires `librus-synergia` 0.3.7.

### Fixed
- Topics to revise: a topic the teacher entered for several lessons is listed
  once, with every date in `dates` and the count in `lessons` (it showed up
  once per lesson).

## 0.12.0

Everything from the 0.11.1 betas.

### Added
- **Grade forecast.** A *Grade forecast* sensor: what each subject's
  average gives on the report card (thresholds under Configure, default
  1.75 / 2.75 / 3.75 / 4.75 / 5.50), how many 6s lift a grade and how many
  1s drop it, subjects heading for a 1, subjects whose forecast fell in the
  last two weeks, and the forecast report-card average. First semester's
  grades until the semester ends, then the whole year. Subject average
  sensors carry the same forecast in attributes. Binary sensor **Grade at
  risk** (on while a subject points to a 1), event
  `librus_synergia_forecast_changed` with an event entity, and the blueprint
  **Grade Forecast Changed**. Ask Assist and the weekly AI summary see the
  forecast too.
- **Lesson topics.** Sensor *Lesson topics* (today's and the last 14 days'
  topics with subject and lesson number; lessons the student missed are
  marked `absent`); past lessons in the Timetable calendar get a
  "Temat: ..." line.
- **Text grades.** Grades a teacher enters as text never showed up anywhere -
  they live in a separate place in Librus. Subject average sensors now carry
  them (`text_grades`, on one line), `get_grades` returns them, and a new one
  fires `librus_synergia_new_grade` with `kind: text`.
- **Point grades** for schools grading in points or percent (e.g. 0-100):
  a *Point grades* sensor (share of points earned, weighted by category,
  per subject in attributes), `points_percentage`/`point_grades` on the
  subject average sensors and `point_grades` in `get_grades`. Created only
  where the school uses them; the requests are skipped where the school
  configuration says they are off. A number outside the 1-6 scale in the
  regular grades (e.g. "85") no longer counts towards the averages.
- **School trips.** Sensor *Next school trip* (date, destination, route,
  transport, coordinator), event `librus_synergia_new_school_trip` + event
  entity, and the blueprint **School Trip Tomorrow**.
- **School documents.** Sensor *School documents* (with links), event
  `librus_synergia_new_school_document` + event entity, and the blueprint
  **New School Document**.
- **Message attachments.** A logged-in endpoint
  (`/api/librus_synergia/attachment/<device>/<message>/<attachment>`) passes a
  Wiadomości attachment straight from Librus to the browser, without saving
  it in Home Assistant and without opening the message in Librus. The
  companion Messages card uses it when a file name is tapped.
- **Absence justifications.** Sensor *Absence justifications* (how many wait
  for the school's decision, with the list and statuses), event
  `librus_synergia_justification_status` when one is accepted or rejected,
  event entity *Absence justification decided* and the blueprint **Absence
  Justification Decided**. The Unexcused absences sensor gains
  `awaiting_justification` and `justification_sent`, and the Absences To
  Justify Reminder skips days a justification was already sent for.
- **Agenda entry changed or removed.** Event `librus_synergia_agenda_changed`
  when an upcoming Agenda entry changes (`kind: changed`: date, time,
  description, subject or category, with `changed_fields` and the old
  values in `previous`) or disappears from Librus (`kind: removed`). Event
  entity *Agenda entry changed* (`changed` / `removed`) and the blueprint
  **Agenda Entry Changed or Removed**. Entries dated before today are
  ignored; the first sync only records what's there.
- **What a substitution changes.** Librus marks room changes and moved
  lessons as substitutions too, with the original lesson attached. The
  Timetable calendar now titles them "(zmiana sali)" / "(przeniesiona)"
  and adds the details to the description ("Zastępstwo za: Chemia, Jan
  Kowal", "Zmiana sali: 12 → 21", "Przeniesiona z: 29.09, lekcja 3"). The
  same goes into `librus_synergia_timetable_changed` (`change`, `teacher`,
  `original_subject`, `original_teacher`, `classroom`, `original_classroom`,
  ...) and the Next/Current lesson attributes; the Lesson Change blueprint's
  message says what changed.
- **Works through Librus outages.** The last good response of every part of
  Librus is saved. A part that fails (grades, timetable, subject names, ...)
  shows its last good copy instead of going empty; if Librus doesn't answer
  at all, the last data stays up for up to 3 days instead of every entity
  going unavailable, and when Home Assistant starts during an outage the
  data is rebuilt from the saved responses instead of the integration
  failing to load.
- **Retry backoff.** After two failed refreshes in a row the next attempts
  are spaced out (2x, 4x the poll interval, up to 2 hours) - no login
  attempt every cycle during an outage. The refresh action ignores it.
- Diagnostic sensors **Connection status** (`ok` / `degraded` / `stale` /
  `error`, with the last error, failures and next attempt) and **Last
  successful update**. Diagnostics gained a `connection` section.
- Blueprint **Copy School Events to a Calendar**: tests, quizzes, trips,
  meetings and days off copied into a calendar of your choice (daily and on
  a new Agenda entry), filtered by Agenda category, without duplicates.
  28 blueprints in total.
- Homework assignments carry their category name (`category`).

### Changed
- **Fewer logins.** The session is renewed through Librus's own refresh
  (`refreshToken`) once it's two hours old, instead of a password login every
  day.
- The class register number is read from Librus's JSON (the student's own
  user record), with the web page only as a fallback.
- What has already been announced is saved, so a grade, note, absence or
  message that arrives while Home Assistant is off still fires its event
  after the restart (it used to be swallowed as part of the silent first
  poll).
- Long attribute lists (grade logs, `recent` lists, attendance breakdowns,
  bell schedule, ...) are no longer written to the recorder's history -
  a smaller database; the live attributes are unchanged.
- Requires `librus-synergia` 0.3.6.

## 0.11.0

### Added
- **Ask Assist about school.** A "Librus Synergia" tool set (LLM API) that
  a conversation agent turns on next to *Assist*: seven read-only tools for
  the timetable, grades and averages, what's coming up, attendance,
  behaviour, school/class info and messages. Answers come from data already
  fetched, so questions add no Librus requests.
- **Event entities** for new grades, behaviour notes (positive / negative /
  neutral), absences (excused / unexcused), timetable changes (cancelled /
  substitution), homework, agenda entries, announcements, messages and
  achievements - automations from the UI, entries in the logbook. The bus
  events are unchanged.
- **School day sensors.** Binary sensors *School day today*, *School day
  tomorrow* and *At school*; timestamp sensors *School start* and *School
  end* for automations with an offset. Re-checked every minute.
- Blueprints **School Wake-Up** and **School Pick-Up Reminder** (22 now).
- **Homework to-do list** (`todo` entity) with due dates; ticks are stored
  in Home Assistant.
- **Grade-average history in long-term statistics**: overall and
  per-subject averages for every day since the first grade.
- **Class register number read from Librus** (Synergia's *Informacje*
  page): the Lucky number sensor's `is_yours` works without setup, a number
  entered under **Configure** still wins (`student_number_source`). The
  Class sensor carries `student_number` too.
- **Grade corrections ("poprawy")**: `improves` / `improved` in the subject
  `grades` attribute and `get_grades`, `improves` in the new-grade event.
- Options **Smart polling** (off by default: the poll interval on school
  days 06:00-22:00, at most hourly on days without lessons, at most every
  3 hours at night) and **Hide subjects without grades**.

### Fixed
- Behaviour grade `recent[].comments` kept Librus's padding spaces.

### Changed
- Requires librus-synergia 0.3.2.

## 0.10.0

### Added
- **Weekly AI summary.** Once a week (day and time of your choice, default
  Sunday 18:00) an AI model writes a summary of the school week: grades and
  how the averages moved, attendance, behaviour, and what is coming next
  week (tests, homework due, timetable changes, free days), plus 2-4 to-dos
  and a warning only when something needs attention. It runs through Home
  Assistant's AI Task, so there is no API key here - set up any AI provider
  (Google Gemini, OpenAI, Anthropic, a local Ollama...) and pick it under
  **Configure -> Weekly AI summary**. Choose who it is written to: the
  parent or the student. Private messages and announcements are only sent
  to the AI if you turn that on (off by default). Only data the
  integration already has is used - no extra Librus requests. A week with
  no lessons and nothing coming up is skipped, so holidays cost nothing.
  Every date sent to the AI carries its weekday (the first live run showed
  the model getting weekdays wrong otherwise). Step-by-step setup in the
  README's *Weekly AI summary* chapter.
  - New entities, only while the feature is set up: **Weekly summary**
    sensor (headline as the state, sections/advice/warning in attributes),
    **Generate weekly summary** button and **Automatic weekly summary**
    switch.
  - New `librus_synergia_weekly_summary` event and **Weekly AI Summary
    Report** blueprint (short or full report, choose sections, only for
    weeks that need attention if you like).

### Fixed
- **Behaviour grade was blank for schools using the classic scale.** A real
  monthly "bdb" showed up as an empty Behaviour grade sensor: Librus sends
  that grade only as an id (1 wz ... 6 ng), which wasn't read. The sensor
  now shows "bdb" (or the points, for a points-based school), with the full
  name ("bardzo dobre") and the teacher's comment ("Ocena zachowania
  miesiąc za IX/26") in the `name`/`comment` attributes; every `recent`
  entry gets `grade` and `name`.

### Changed
- **Configure** now opens a menu: *Settings* (everything that was there
  before) and *Weekly AI summary*.
- Requires `librus-synergia` 0.3.1 (installed automatically).

## 0.9.2

### Added
- **Notification for new homework assignments.** A new
  `librus_synergia_new_homework_assignment` event fires for each new real
  homework assignment ("zadanie domowe", the Homework assignments feed)
  with its topic, text, due date, teacher and subject. Until now only the
  Agenda (tests, trips) had an event. New **New Homework Assignment
  Notification** blueprint.
- **Subject for homework assignments.** Librus doesn't say which subject an
  assignment belongs to, so it's now worked out from the teacher's lessons
  in the timetable - in the Homework assignments sensor's `recent`
  attribute and in the new event. Left empty when the teacher teaches more
  than one subject.
- **Teacher in grades.** The new-grade event, the subject sensors' `grades`
  attribute and the `get_grades` service now include the teacher who added
  the grade. The **New Grade Notification** blueprint shows it in its
  details line (re-import the blueprint to get it).
- **Test Tomorrow Reminder** blueprint: an evening reminder when a test or
  quiz is on the Agenda for the next day.
- **Your Lucky Number** blueprint: a notification when the published lucky
  number is your child's own number (set under **Configure**).

### Changed
- Requires `librus-synergia` 0.3.0 (Home Assistant installs it on its own).

## 0.9.1

### Fixed
- **Parent meetings no longer show up twice in the Agenda calendar.** The
  same meeting comes from both the agenda feed and the parent-teacher
  conferences endpoint (same date and time, different wording); the
  second copy is now skipped. Seen for the first time on live data.
- **Lowest subject attendance ignores subjects with almost no records.**
  Some teachers don't take attendance in Librus at all, so a subject could
  have just 2 records (both absences) after a month and pin the sensor at
  0%. A subject now needs at least 5 records to count toward the state,
  `subject` and `at_risk`; it still appears in `subjects`. New
  `min_records` attribute.
- **Longer homework text.** The Homework assignments sensor's `recent`
  attribute kept only the first 200 characters of each assignment, which
  cut longer instructions mid-sentence. It now keeps up to 1000.

## 0.9.0

Includes everything from the `0.8.1-beta.1` testing release.

### Added
- **Lowest subject attendance sensor.** Attendance percentage of the
  subject where it is lowest, with every subject's own figure in the
  `subjects` attribute and the ones already under 50% in `at_risk` - the
  mark below which a student can be left unclassified. Computed from
  attendance data the integration already fetches, with no extra Librus
  requests.
- **Low Subject Attendance** blueprint: runs your action when that sensor
  drops below a percentage you set (default 60%).
- **Absences To Justify Reminder** blueprint: at a set time on the days
  you pick, reminds you (count + dates) for as long as there are unexcused
  absences left.
- **Average mode option.** Under **Configure** you can now choose whether
  the Overall/Subject average sensors (and Rank) report the weighted
  average (default, unchanged) or the plain arithmetic one. Both are
  always available as attributes (`average_weighted`,
  `average_arithmetic`); the per-semester attributes follow the selected
  mode.
- **Grade details in the new-grade event and blueprint** ([#12](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/12)).
  `librus_synergia_new_grade` now also carries `category`, `weight`,
  `counts_to_average`, `comments`, `date`, `semester` and `kind` (normal
  grade, or a semester/final grade or its proposition). All of it comes
  from data the integration already fetches, with no extra Librus requests.
  The **New Grade Notification** blueprint has a new *Include details*
  option (on by default) that adds a second line, e.g.
  "Sprawdzian · waga 3 · 28.09" plus the teacher's comment, and names
  semester/final grades and their propositions as such. Re-import the
  blueprint to get the new option.

### Changed
- New-item detection (the `librus_synergia_new_*` and
  `librus_synergia_timetable_changed` events) now uses the `ChangeTracker`
  from the `librus-synergia` library (now `0.2.0`) instead of the
  integration's own copy of that logic. Events and their fields are
  unchanged.

## 0.8.0

Promoted from the `0.7.9-beta.1` and `0.8.0-beta.1` testing line.

### Changed
- **The Librus client now comes from the standalone
  [`librus-synergia`](https://pypi.org/project/librus-synergia/) library**
  ([repo](https://github.com/MichalZaniewicz/librus-synergia)) instead of a
  copy bundled inside the integration. It's the same code, extracted so
  other projects can use it, together with an
  [unofficial Librus API reference](https://michalzaniewicz.github.io/librus-synergia/).
  Home Assistant installs it automatically. Behaviour is unchanged, and
  entities, automations and blueprints keep working as before.

### Fixed
- **The long-lived `DeviceCookie` is now actually saved.** Librus sets it
  under the `/OAuth` path, and saving the session only looked at cookies
  for the site root, so it was always left out. The integration relies on
  that cookie to mark Home Assistant as a known device and keep logins
  free of captcha/2FA. It's picked up on the next login, with nothing to
  do on your side.

## 0.7.8

Promoted from the `0.7.8-beta.1`-`0.7.8-beta.2` testing line, plus PR #9.

### Added
- **Kindergarten (przedszkole) timetable** (issue #5, based on PR #8 by
  @Lucaspog). Kindergarten accounts get HTTP 403 from the regular
  `Timetables` endpoint; their timetable lives in a separate
  `/gateway/ms/kindergartens/...` API keyed by the child's own identifier.
  When `Timetables` is forbidden, the integration now looks for that
  identifier and, once found, fills the timetable calendar and
  current/next lesson sensors from the kindergarten API. Activity names
  ("Edukacja przedszkolna", "Religia"...), classrooms, teachers and the
  kindergarten group (shown as the class) are resolved too.
  - Regular student accounts are unaffected and make **no** extra
    requests. The lookup only runs after a `Timetables` 403, at most once
    a day if it finds nothing (e.g. a school that simply hasn't published
    its timetable yet, issue #4), and a failure in any of its requests
    can never fail the update or trigger re-authentication.
  - Diagnostics gained a `kindergarten` section (detected / where the
    identifier came from - never the identifier itself).
- Calendar lesson events list every teacher when a block has several.

### Fixed
- Kindergarten classrooms show their full name ("sala 1") instead of the
  bare symbol ("1"); a purely numeric room with no name gets a "sala"
  prefix, anything else ("s. 1", "12a") is kept as Librus returns it
  (PR #9 by @Lucaspog).

## 0.7.7

### Added
- **Absences broken down by subject** (user-requested feature: "widać
  który przedmiot jest najczęściej opuszczany") - the Attendance sensor
  gained a `by_subject` attribute, same excused/unexcused/late split
  already used by the existing `by_weekday` attribute, keyed by subject
  name instead of weekday. Resolved via a new `Lessons` reference
  endpoint (global lesson_id -> Subject/Teacher/Class lookup, distinct
  from `Timetables` - which only covers a rolling 2-week window and never
  exposes a lesson's own `Id`) - `Attendances[].Lesson.Id` correlates
  against it, confirmed live (2026-09-23) against 10 real records before
  writing any integration code. Fetched in the same 24h-cached
  reference-data batch as Subjects/Teachers/Classrooms. A record whose
  lesson_id doesn't resolve is skipped rather than bucketed under a
  fabricated "unknown" subject.

## 0.7.6

Promoted from the `0.7.6-beta.1`-`0.7.6-beta.3` testing line - a real,
live-reported Wiadomości reliability problem, confirmed fixed by direct
repeated observation on a real account throughout testing (empty ->
recovers on its own, message clicks load full content) rather than just
reasoning about it.

### Fixed
- **The Unread messages sensor could go permanently empty (and clicking
  a message to read it could fail outright) until a full Home Assistant
  restart.** The dedicated Wiadomości session (bootstrapped separately
  from the main Synergia one) turned out to die far more often than
  expected - repeatedly within an hour on a real account. Three related
  gaps, all fixed:
  - `_messages_bootstrapped` was only ever set `True`, never back - once
    either the bootstrap call or the primary fetch raised, every later
    poll cycle skipped the bootstrap step entirely and never tried again.
  - Recovering only on the *next* poll cycle still meant sitting empty
    for however long the poll interval is, every time it happened.
    Messages now gets the same immediate same-cycle retry the main
    session has had since `v0.4.2` - one extra bootstrap+fetch attempt
    right away, before ever surfacing a gap to the user.
  - The `get_message` service (clicking a message in a card) had its own,
    separate version of the same bug: its session-expiry recovery only
    ever refreshed the MAIN Synergia session, never the Wiadomości one -
    a retry reused the same stale Wiadomości cookies and failed again,
    this time uncaught. Now also forces a fresh Wiadomości bootstrap.
- Messages no longer runs in the same `asyncio.gather()` burst as the
  10-request reference-data refresh (`v0.7.4`'s own concurrency
  improvement) - a real, live-identified suspect for why the Wiadomości
  session specifically started dying more often than before: bundling a
  separate, more fragile session's bootstrap into that same ~15-request
  burst is cheap to avoid and removes a plausible contributing factor,
  even without certainty it was the sole cause.

## 0.7.5

Promoted from the `0.7.5-beta.1`-`0.7.5-beta.4` testing line - confirmed
live by the reporting user on both a full-access account (zero
regression) and the actual limited/restricted account the fix targets
(setup succeeds, exactly the right data comes through, everything else
degrades cleanly instead of failing).

### Fixed
- **A limited/restricted-access account (e.g. a preschool child's login,
  which only has the Wiadomości module enabled) could not be set up at
  all.** ([issue #5](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/5))
  `Attendances/Types` returning a CONFIRMED 403 for such an account (the
  attendance module genuinely doesn't apply, not a session problem - the
  reporter verified independently against the real Synergia web UI) used
  to fail the whole setup, exactly the same class of issue `Timetables`
  already got fixed for once (an unpublished class schedule, #4).
  Generalized that same "confirmed 403 = module unavailable, degrade
  gracefully" treatment to the whole core data tier (Grades, Notes,
  Attendances, Attendances/Types, HomeWorks, SchoolNotices) instead of
  just Timetables - a genuine 401 anywhere still triggers the normal
  forced-relogin-and-retry-once recovery, unchanged.

### Added
- **"Download diagnostics" now shows whether the last update actually
  succeeded, exactly which endpoints are currently degraded and since
  when (`degraded_endpoints` - covers every degradable fetch: the core
  tier, the supplementary tier, reference data, and Timetable/
  LuckyNumbers/Messages), any open repair issues, the integration's own
  version, the options-flow feature toggles, and session/reference-data
  freshness.** Built live while diagnosing issue #5's account - a
  toggled-off feature is never mistaken for a degraded/broken endpoint,
  and a confirmed-403-degraded endpoint is never confused with a
  genuinely broken one or an account that simply has no data for it (all
  three used to look identical - an empty field - in a bare data dump).

## 0.7.4

### Fixed
- **The actual semester/year grade (once Librus posts it, distinct from
  the already-excluded proposed one) would have been silently folded into
  the weighted average alongside the day-to-day grades it summarizes.**
  Found by reading the reference parser (`IsConstituent`, `IsSemester`,
  `IsFinal` alongside the already-handled `IsSemesterProposition`/
  `IsFinalProposition`) after a live investigation into an unrelated raw
  API field - not yet observable on any account until a semester actually
  ends, but confirmed via the reference source's own field names and
  fixed ahead of time.
- **A dead session could go undetected on a non-JSON 401/403 response.**
  `_async_request_url` used to JSON-parse the body before checking for a
  401/403 status - a plain-text/HTML error body raised the wrong exception
  first, silently skipping both the forced-relogin-and-retry-once recovery
  and the "timetable not published yet" (403) detection.
- **One failing reference-data endpoint could wipe out every other one in
  the same refresh.** Subjects/teachers/classrooms/school/class/homework
  categories/free days/note categories/behaviour-grade categories are now
  fetched independently, the same all-or-nothing `asyncio.gather()` class
  of bug already fixed once for the core data fetch.
- A grade category's `Weight: 0` was silently coerced to `1`; an explicit
  `CountToTheAverage: null` was silently coerced to "doesn't count" instead
  of defaulting to "counts".
- `Attendances[].Type.Id` is now defensively coerced the same way the
  sibling `Id` field already is, instead of assuming it's always numeric.
- The Agenda calendar now uses proper date-range overlap (not single-point
  containment) when filtering events, matching the Free Days calendar -
  currently unobservable (every Agenda event is single-day today) but
  fixed properly ahead of a future multi-day event.

### Changed
- The lucky number, reference-data and messages fetches now run
  concurrently each cycle instead of one after another.
- Next/Current lesson sensors expose a new `has_parallel_group` attribute
  when the picked period slot holds more than one lesson (split subject
  subgroups) - Librus doesn't expose which group a student is actually in,
  so this makes the ambiguity visible instead of silently guessing.
- Internal cleanup: the config flow's login-error-to-error-code mapping and
  the message sender-name resolution (both previously duplicated across
  3 and 2 call sites respectively) are now single shared helpers.

## 0.7.3

### Fixed
- **Timetable/agenda broke (HTTP 500 / "Coś poszło nie tak") right after the
  session was renewed, until a manual refresh.** Saving the fresh session
  cookies into the config entry after a re-login fired the entry's update
  listener, which reloaded the whole integration - closing its aiohttp
  session while the request that had just triggered the re-login was about
  to be retried on it (`RuntimeError: Session is closed`). Since 0.7.1
  actually releases the session on unload (before that, the close was a
  silent no-op, which masked this), it hit about once a day, when Librus
  expired the session. The entry now reloads only when its *options*
  change; reauth/reconfigure still reload themselves.
- **"Download diagnostics" returned HTTP 500.** The coordinator dump kept
  `date`/`int` dictionary keys, which Home Assistant's JSON encoder rejects;
  keys are now stringified.

## 0.7.2

### Added
- **`librus_synergia.get_grades` service** - every grade for a student in
  one response (subject, value, category, date, semester, comments),
  optionally filtered to one `subject_id`. Reads straight from
  already-fetched data (no extra Librus request), unlike `get_message` -
  the single-call equivalent of reading each subject average sensor's own
  `grades` attribute separately.
- **`get_message` now also returns `attachments`** (a list of `id`/
  `filename`) - confirmed live that the modern JSON API does expose the
  real filename, even though the file itself still can't be downloaded
  through this integration (see README's "Known limitations").
- **Homework Due Tomorrow blueprint** - at a set time each day, runs your
  action with a ready-made summary only when a real Homework assignment
  ("zadanie domowe", not the general agenda/test feed) is due the next
  calendar day - silent otherwise.

## 0.7.1

### Fixed
- **A school not having published the class's timetable yet made the whole
  integration fail with a reauth prompt** ([issue #4](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/4))
  - reported live: login succeeded fine, but Librus returns HTTP 403 on
  `Timetables` specifically when a class's schedule genuinely hasn't been
  published (Synergia's own web UI shows an explicit "not published"
  message for this exact case) - a real, permanent-until-the-school-acts
  condition that a fresh re-login can never fix. This was previously
  indistinguishable from a genuinely dead session (also a 401/403), so it
  forced a pointless relogin-and-retry that only ended in an incorrect
  `ConfigEntryAuthFailed`. `LibrusSessionExpiredError` now carries the real
  HTTP status code, and a 403 on `Timetables` specifically degrades to an
  empty timetable (both in the normal poll cycle and the calendar's
  on-demand week fetch) instead of ever triggering reauth. A genuine 401
  still recovers via the existing forced-relogin-and-retry-once path.
- **The integration logged a "closes the Home Assistant aiohttp session"
  deprecation report on every login/reload** (same issue #4 report) -
  `.close()` on a session from `async_create_clientsession` is silently
  replaced by Home Assistant's own frame helper with a no-op that only
  logs that warning; it never actually released anything. Switched both
  call sites (`LibrusApiClient.async_close`, the config flow's one-off
  login-validation session) to `.detach()` - the same mechanism Home
  Assistant's own internal auto-cleanup uses for exactly this case, and
  not neutered the way `.close()` is.
- **Notification blueprints gave no way to tell which child an event was
  about in a multi-child household** ([issue #3](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/3))
  - one blueprint instance's action runs for every config entry (student)
  that fires the event, but no event carried the student's own name.
  Every event this integration fires (`new_grade`/`new_note`/
  `new_announcement`/`new_message`/`new_homework`/`timetable_changed`/
  `new_absence`/`achievement_unlocked`) now includes a `student` field,
  and all 9 event-triggered blueprints prefix their ready-made summary
  text with it automatically.

## 0.7.0

### Added
- **Optional "student's number in the class register" option**
  (`CONF_STUDENT_NUMBER`, options flow) - Librus's API does not expose this
  anywhere at all (confirmed via szkolny-android's own reference source;
  even that app just asks the user to type it in once), so it's a fact the
  user enters by hand, not fetched data. When set, the Lucky number sensor
  gains `student_number`/`is_yours` attributes so a card can highlight
  whenever today's (or the next published) lucky number is the student's
  own. Left unset, `is_yours` stays `None` rather than falsely reporting
  `False`.

## 0.6.2

### Fixed
- **The integration failed to load at all (`setup_retry`, no entities/data)
  on any account with at least one non-numeric attendance record id.**
  `Attendances[].Id` was assumed to always be a plain numeric value and
  unconditionally `int()`-converted; a real record with a `t`-prefixed id
  (e.g. `"t41685"`) raised `ValueError` and crashed the whole coordinator
  update every cycle, immediately after upgrading. Now kept as a string
  when it isn't cleanly convertible to an int, instead of assuming every
  Attendances id has the same shape.

## 0.6.1

Promoted from the `0.6.1-beta.1`/`0.6.1-beta.2` testing line, with one more
small addition on top (the "quiz" keyword below) - both fixes were
confirmed live by the reporting user before this promotion.

### Fixed
- **Multi-child households (2+ config entries) could intermittently show
  one child's data on another child's sensors** ([issue #2](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/2))
  - reported live by a user running 3 config entries, one per student.
  Root cause: every entry's `LibrusApiClient` was built on Home
  Assistant's shared, hass-wide `async_get_clientsession(hass)`. This
  client's auth lives entirely in the session's cookie jar, and aiohttp's
  cookie jar is keyed only by domain (`synergia.librus.pl`) - not per
  account. With multiple entries sharing one jar, whichever entry logged
  in or re-imported its cookies most recently silently "won" that one
  `oauth_token` slot for every OTHER entry's next request too, however
  briefly, until the next login overwrote it again - and independent
  per-entry polling cycles racing on the event loop reproduced this
  exactly as reported (data crossing over between siblings, "fixed" only
  until the next background refresh from any entry re-triggered the race
  - matching why reloading the affected entry only ever helped
  temporarily). Fixed: each config entry now gets its own dedicated
  session (`async_create_clientsession`), closed on unload; the config
  flow's own one-off login-validation session was switched the same way,
  for the same reason.
- **Next exam sensor missed "kartkówka" entries filed under the generic
  "Inne" (Other) Agenda category** ([issue #1](https://github.com/MichalZaniewicz/ha-librus-synergia/issues/1))
  - some teachers only name the assessment type in the free-text
  description, not the category. `sensor.*_next_exam` now also matches the
  description against the same keyword list when the category itself
  doesn't match, instead of requiring the category alone to say
  "sprawdzian"/"kartkówka"/etc. Also added "quiz" to that keyword list, on
  the reporting user's follow-up request - another word some teachers use
  for a short/informal test.

## 0.6.0

### Added
- **Repair issues** - two new, deliberately conservative repairs: a fixable
  "school year end date looks out of date" issue (cached `end_school_year`
  more than a month in the past - normally self-heals within 24h, but a
  one-click fix reloads the entry to force an immediate re-check), and an
  informational "\<endpoint\> has not responded in over a week" issue for a
  supplementary endpoint (BehaviourGrades, DescriptiveGrades, etc.) that
  has failed on every attempt for 7 straight days - a single hiccup never
  raises it. Both clear themselves automatically on recovery, and are
  cleaned up for good if the config entry is deleted.
- **Four more options-flow toggles**, matching the existing "Fetch private
  messages" one: announcements, behaviour grade, descriptive grades, and
  the free days calendar can each be turned off individually. A disabled
  feature's sensor goes `unavailable` (the free days calendar entity isn't
  created at all) and its endpoint is never called - fewer requests to
  Librus for families that don't use a given module.
- **Subject teachers directory** - the School sensor gained a
  `subject_teachers` attribute (subject name -> sorted list of teacher
  names), derived client-side from the timetable already being fetched
  every cycle - no extra API calls. A subject taught by more than one
  teacher (parallel/split groups) lists all of them. Previously the
  homeroom teacher (Class sensor) was the only teacher surfaced anywhere.
- **Weekly Digest blueprint** - every Sunday at a set time, builds a
  `{{ digest_text }}` summary (tests due in the next 7 days from the Next
  exam sensor's own `upcoming` list, optionally homework due this week and
  any still-unexcused absence count) and runs your action.
- **Reconfigure support** - fix a typo'd login or an intentionally-changed
  password from the entry's own "Reconfigure" menu item, without deleting
  and re-adding the whole integration (which would lose entity ids,
  dashboard references and automations built on them). Refuses to
  silently repoint an entry at a genuinely different Librus account.
- **Quiet hours** - an off-by-default options-flow toggle + start/end time
  (wraps midnight; default 23:00 -> 06:00). While enabled and inside the
  window, the coordinator skips the network round-trip entirely and
  returns its last-known data unchanged - entities keep their last state,
  nothing goes stale/unavailable, and Librus gets no requests overnight.
- **Time to Leave blueprint** - fires once, timed from the Next lesson
  sensor's own `start` time minus a travel time you set, re-checked every
  minute against the real clock so the timing is accurate regardless of
  your poll interval.
- **Gamification** - three new "passa" (streak) sensors (days without an
  absence, days without a negative behaviour note, consecutive good
  grades in a row) and a cosmetic Bronze/Silver/Gold/Diamond Rank sensor
  derived from your overall average. Plus a new
  `librus_synergia_achievement_unlocked` event and matching Achievement
  Unlocked blueprint, firing at most once each for a handful of objective
  milestones (first six, grade/attendance/behaviour streaks reaching
  5/10/20 grades or 7/30/90 days) - deliberately not an invented points
  system, every number here is a plain fact derived from data already
  being fetched.

## 0.5.1

Small fix + a blueprint, both from live use.

### Fixed
- **Message bodies rendered Librus's link-converter tag soup** - Librus
  rewrites every link in a message into
  `<a href="https://liblink.pl/..." title="Link został skonwertowany...">`,
  and the list endpoint's `content` can carry other light HTML (`<br>`,
  `<p>`). The Wiadomości card showed it verbatim. `decode_message_content`
  now flattens it: keeps the link (its visible text, or the bare URL),
  turns `<br>`/`</p>` into newlines, drops the rest, unescapes entities.

### Added
- **Subject Average Dropped blueprint** - `numeric_state` trigger on one
  or more subject-average sensors crossing below a threshold you set
  (default 3.5). Fires once on the way down, again only after the average
  recovers above the threshold. Optional "stays below for" guard.

## 0.5.0

A big round of "surface more from data already fetched" - six new sensors,
three new bus events, four new blueprints, an options toggle and a
`refresh` service. Everything client-side over the existing poll data, so
no extra load on Librus. All of it also feeds a matching batch of
companion cards.

### Added
- **`librus_synergia.refresh` service** - force an immediate data refresh
  (e.g. right before a morning-briefing automation). Optional `device_id`;
  omit to refresh all students.
- **Low Grade Alert blueprint** - runs your action only for a new grade
  at or below a threshold (default 2), ignoring a trailing +/- and any
  non-numeric mark.
- **Morning Briefing blueprint** - at a set time on school days, builds a
  one-line briefing (first lesson + room, today's lucky number, any test
  within 3 days) from the Next lesson / Lucky number / Next exam sensors
  and runs your action (speak it on a media player, or notify).
- **"Fetch private messages" option** - a toggle in the integration's
  Configure dialog. Off = the coordinator skips the whole Wiadomości
  subsystem (its separate session bootstrap + the per-cycle unread-count
  / list calls) and the Unread messages sensor reports `unavailable`,
  for schools without the module or anyone wanting fewer requests.
- **`id` on each Homework assignments `recent` entry** - so a companion
  card can track per-item state (e.g. a done/undone checklist).
- **Unexcused absences sensor** (`sensor.*_unexcused_absences`) - just
  the count of real absences that still need a justification (the
  Attendance sensor blends excused and unexcused into its state).
  `recent_dates` in attributes lists the days involved. Pairs with a new
  **`librus_synergia_new_absence`** event (fires for any newly-seen
  absence record, with an `excused` flag) and an **Unexcused Absence
  Notification** blueprint (only pings for still-open ones).
- **Next exam sensor** (`sensor.*_next_exam`) - date of the soonest
  future Agenda entry whose category looks like a graded assessment
  ("Sprawdzian", "praca klasowa", "kartkówka", "egzamin", "diagnoza" -
  matched on the category name, deliberately conservative). State is a
  date (`device_class: date`); attributes carry `days_until`, subject,
  category, description and an `upcoming` list.
- **Per-semester and arithmetic grade averages** - the Overall grade
  average and each subject average sensor now expose
  `average_arithmetic` (plain mean of the same counted grades) and
  `average_semester_1` / `average_semester_2` (weighted, scoped to that
  semester) as attributes. The state is unchanged - still the weighted
  all-time average.
- **`librus_synergia_new_homework` event** - fires for a new Agenda
  ("HomeWorks") entry (tests, trips, events), carrying the resolved
  subject and category name so an automation can filter e.g.
  `category == "Sprawdzian"`. New **New Agenda Entry Notification**
  blueprint wraps it, with an optional category filter.
- **Next lesson / Current lesson sensors** - state is the subject name;
  attributes carry the start/end time, `minutes_until` / `minutes_left`,
  teacher, classroom, period number and whether it's a substitution.
  Cancelled slots are skipped. All client-side over the existing
  current+next-week timetable - no extra API calls - so a "leaving for
  school" TTS or a countdown card doesn't have to re-derive it from the
  Timetable calendar.
- **`bell_schedule` attribute on the School sensor** - period number ->
  start/end time, derived from the times that actually appear in the
  student's timetable (most common pair per period wins, so an odd
  shortened day can't redefine the normal bell times).
- **`librus_synergia_timetable_changed` event** - fires when a lesson on
  today or a later date newly turns up cancelled or as a substitution vs.
  the previous poll. Seeded silently on the first sync, same as the other
  `*_new_*` events, and signature-keyed on date+period+kind so a known
  disruption isn't re-announced every cycle. Carries the resolved subject
  name, date, period number, kind and start time. A new **Lesson Change
  Notification** blueprint wraps it.

## 0.4.21

Built for the new companion "Absences by weekday" chart card.

### Added
- **`by_weekday` attribute on the Attendance sensor** - excused/unexcused/
  late record counts grouped by ISO weekday (1=Monday..7=Sunday), for a
  "which day of the week is this happening on" chart. Distinct from
  `by_date`: that attribute holds one blended status per calendar date and
  folds "late" into plain "good"; this one counts every matching record
  per weekday across all three categories. "Late" ("Spóźnienie") is a
  presence-kind type just like plain "Obecność" and has no dedicated API
  flag either - identified the same best-effort way as excused absences,
  by matching "późn" in the type's own name.

## 0.4.20

Built for the new companion "Attendance heatmap" card (a GitHub-
contributions-style calendar of the school year so far).

### Added
- **`by_date` attribute on the Attendance sensor** - one status
  ("good"/"warn"/"bad") per calendar date, not per record. A single day
  can carry several period-level attendance records; when it does, the
  day takes its WORST status (one unexcused-absence period outweighs an
  otherwise-present day), reusing the same status classification the
  companion cards already compute client-side.

## 0.4.19

**Real bug found live**: an excused absence ("Nieobecność uspr.") kept
showing identically to a still-open unexcused one in every summary/tile
view - only the full Attendance card's own per-type legend distinguished
them at all, and even there both rendered in the same "bad" red color
(Librus has no separate "is this excused" API flag - `IsPresenceKind`
only says present/not, so both correctly count as "not present").

The Attendance sensor now exposes `excused_count` and `unexcused_count`
alongside the existing blended total, splitting on the type name
containing "uspr." (skrót od "usprawiedliwiona") - the best signal
available without a real API flag, same best-effort class as this
codebase's other name-based heuristics. The sensor's own state is
unchanged (still the blended total - both kinds of absence genuinely mean
the student wasn't there).

## 0.4.18

User request: "czy usprawiedliwienia można jakoś pobrać i pokazać?" (can
justifications be fetched and shown?), asked right after submitting a
real absence excuse still awaiting acceptance.

**"Usprawiedliwienia" (justifications) now get full content, not just an
unread count.** Same architecture already proven for "Zastępstwa"
(substitutions) and "Alerty" (alerts) in 0.4.13 - all these mailboxes are
sibling keys in the same unread-count response and share the identical
`{mailbox}/messages` list endpoint, so this extends a pattern already
live-verified rather than guessing at a new one. Exposed as a new
`justifications_recent` attribute on the Unread messages sensor,
following the exact `substitutions_recent`/`alerts_recent` shape.

UNVERIFIED: whether a submitted justification's accept/reject status is
actually visible in this mailbox's message content, or only the school's
own free-text response - the user's real pending justification will
confirm this on the next real update.

## 0.4.17

Two real bugs, both found live by the user.

**"ogłoszeń nie można odczytywać?" (announcements can't be read)**: the
Unread announcements sensor's `recent` attribute truncated `content` to
200 characters for no real reason - unlike the Wiadomości mailboxes,
Librus does NOT truncate this endpoint's content server-side, so this was
this integration's own doing. Now exposes the full content (plus an `id`
field, for the companion card's click-to-expand). No extra API call and
no read-marking side effect either - this data was already being fetched
in full every cycle.

**"co to za bug z treścią wiadomości?" (message content bug)**: a card's
expanded full-message view showed the literal `<Message><Content>` `
<![CDATA[` prefix leaking into the display. The single-message endpoint's
`Message` field, once base64-decoded, isn't plain text - it's a tiny XML
wrapper around the real content in a CDATA section. `decode_message_content`
now strips this wrapper (falls back gracefully if the closing `]]>` is
ever missing). The list endpoint's `content` field is unaffected -
confirmed plain text, no wrapper.

## 0.4.16

**Real bug, found live**: the Attendance sensor's `breakdown` attribute
only ever exposed a name → count map, with no indication of which names
count as a presence. The companion cards guessed from the name text
(`/obecno/i`), which also matches *inside* "Nieobecność" (absence) since
it literally contains "obecność" as a substring - "Obecność" (present)
and "Nieobecność" (absent) rendered as the SAME color on the Attendance
card. Now exposes a `presence_by_type` map (name → bool, sourced from the
school's own `AttendanceTypes[].IsPresenceKind` - the same authoritative
source the sensor's own state/percentage already use) so consumers don't
have to guess from Polish text at all.

Code-review pass (no new user-visible features) closing three real
resilience gaps plus one data-normalization hardening:

- **`_async_fetch_core_payloads` no longer fails all-or-nothing.** All 16
  core+supplementary endpoints used to sit in ONE `asyncio.gather()` -
  exactly the same failure class already fixed once for the Wiadomości
  mailboxes in 0.4.14 (`asyncio.gather()` discards every already-succeeded
  result the moment any ONE awaitable raises). A single flaky/newer
  endpoint (e.g. `DescriptiveGrades`, `ParentTeacherConferences`) could
  wipe grades/attendance/timetable/notices for the whole cycle. Split into
  two tiers: the original core sensors stay in one gather (still fatal on
  failure, still drives the forced-relogin-and-retry-once recovery), the
  newer supplementary endpoints are now fetched with
  `return_exceptions=True` so one failing only degrades that one entity to
  empty, never the rest.
- **Bare-JSON-array normalization is no longer endpoint-blind.** 0.4.14
  fixed a real bug (a secondary Wiadomości mailbox returning a bare array)
  by having `_async_read_json` wrap ANY bare array under a hardcoded
  `"data"` key - correct for Wiadomości, but silently wrong for any other
  endpoint that might someday do the same (e.g. `Grades/Comments`, which
  uses a `"Comments"` key). Now opt-in per call site
  (`array_envelope_key=...`) - only the one endpoint that has actually been
  observed doing this gets normalized; anything else still fails loudly.
- **Timetable week cache now expires.** `LibrusTimetableCalendar` caches
  on-demand-fetched weeks (for date ranges outside the coordinator's own
  current+next-week poll window) forever for the entity's lifetime -
  correct once, then silently stale if a substitution changed later. Now
  refetches after 24h, and falls back to the stale cached data (rather than
  nothing) if a refresh attempt fails.

Companion cards (`ha-librus-synergia-cards` 0.2.3):
- **Cards no longer rescan the entity registry on every unrelated state
  change.** Home Assistant hands every card a new `hass` object on ANY
  state change anywhere in the instance, and every card's device/entity
  resolution ran a full linear scan of `hass.entities` on every single
  render as a result. `LibrusBaseCard._resolveEntities()` now memoizes its
  result against the specific `hass.entities` reference it was computed
  from - that reference only actually changes when the entity registry
  itself changes (a rename, a reload, a device added/removed), not on
  every state update.
- **"What's new" feed's sort fixed for same-day items.** Grades/notes/
  announcements carry a bare `YYYY-MM-DD` date, messages a full
  `YYYY-MM-DDTHH:MM:SS` timestamp - sorting the two directly always sorted
  a same-day bare date as "later" than any specific time that day (a grade
  added at 07:00 could show up above a message from 20:00 the same day).
  Bare dates are now padded to midnight before comparing, so same-day items
  interleave in a defined, sensible order.
- **Attendance card: "Obecność" and "Nieobecność" no longer share a color**
  (see the backend `presence_by_type` fix above - the card now reads that
  instead of guessing from the name).
- **Announcements/Behaviour notices tile cards now say what the number
  means.** Both used to show a bare count with no label at all (`1`, `0`)
  - now read `1 announcements`/`0 behaviour notices` (translated), matching
  the Attendance/Messages tiles, which already did this correctly.

## 0.4.15

**Real bug, found live**: the Lucky number sensor always presented its
value as "today's" number without ever checking Librus's own
`LuckyNumberDay` field against the actual current date. Confirmed live
(cross-checked against the real Librus app on a Sunday) that Librus can
publish the *next* school day's number a day ahead - the sensor was
showing that value as if it were for today regardless.

The state is still the most recently published number (unchanged), but
the sensor now also exposes:
- `day` - the actual date (YYYY-MM-DD) the number applies to.
- `is_today` - whether that date is really today.

Companion cards updated to use this: the Lucky number card now shows
"For {date}" instead of "Today" when the number isn't actually for
today, and the Today summary card omits the lucky-number tile entirely
in that case (its whole premise is "what matters today").

## 0.4.14

**Real regression from 0.4.13, found live within hours of shipping**: the
Unread messages sensor's `mailbox_breakdown`/`recent` went from real data
to completely empty (`{}`/`[]`) - not just the new `substitutions_recent`/
`alerts_recent` failing, but the previously-solid inbox unread-count and
message list too.

Root cause: one of the "substitutions"/"alerts" mailboxes' list endpoint
returns a bare JSON array instead of the `{"data": [...]}` envelope every
other endpoint in this client uses, raising `LibrusUnexpectedResponseError`.
0.4.13 fetched all four calls (unread-count, inbox, substitutions, alerts)
in a single `asyncio.gather()` - which fails as a whole the moment any ONE
of its awaitables raises, so this one shape mismatch silently wiped out
the otherwise-working inbox data too.

Fixed at both levels:
- `_async_read_json` now normalizes a bare JSON array into `{"data": [...]}`
  instead of raising - substitutions/alerts should now actually populate,
  not just fail gracefully.
- Belt-and-suspenders: the coordinator now fetches inbox/unread-count and
  substitutions/alerts as two separate, independently-failing steps, so a
  problem with the bonus mailboxes can never take the core inbox data
  down with it again.

## 0.4.13

Two additions:

- **Attendance sensor**: new `percentage` (independently computed - works
  even if your school disables Librus's own average display) and
  `by_semester` (per-semester count + percentage) attributes.
  `AttendanceData.semester` was already parsed but never actually used
  until now.
- **Unread messages sensor**: full content (not just an unread count) for
  the two secondary mailboxes most worth actually reading -
  `substitutions_recent` and `alerts_recent`, same shape as the existing
  `recent` (inbox) attribute, each message tagged with its own `mailbox`.
  The `get_message` service gained a matching optional `mailbox` field
  (defaults to `inbox`) so a card can fetch full content for one of these
  too, not just an inbox message.

## 0.4.12

**Real bug, found live**: any calendar query ending exactly at local
midnight (which is what "today", "this week", and every other card in
this project's own companion cards repo actually requests) wrongly
included the ENTIRE next day too. Confirmed live on a real Sunday: asking
the Timetable calendar for "today" (no lessons - the school week hadn't
started) returned Monday's full 6-lesson day instead of nothing.

Root cause: `calendar.py`'s `async_get_events` filtered by comparing bare
calendar dates (`event.start.date()` vs. `end_date.date()`), but a
half-open `[start, end)` window's `end` at exactly midnight belongs to
the *next* calendar date - so the date-only filter treated that whole
next day as included. Fixed in all three calendars (Timetable, Agenda,
Free days) - the Timetable calendar now compares lessons' actual
start/end datetimes against the real window instead of reducing either
side to a bare date; Agenda and Free days use a new `_inclusive_end_date`
helper that correctly resolves the last date actually inside the window.

## 0.4.11

New `librus_synergia.get_message` service: fetches ONE message's full,
untruncated content (the Unread messages sensor's `recent` attribute only
ever carries Librus's own truncated preview). **Confirmed live that this
marks the message read on Librus's servers**, exactly like opening it in
the Librus app - so it is deliberately a service, never wired into the
coordinator's routine polling, and only ever meant to run on someone's own
explicit action (e.g. clicking a message in a dashboard card). The Unread
messages sensor's `recent` attribute now also carries each message's `id`,
needed to call the new service. See the README's new "Services" section.

## 0.4.10

Two real bugs found live while building the new "Szkoła" HA dashboard with
every companion card installed:

- **Wiadomości card showing an unbroken base64 blob (horizontal scroll)**:
  Librus's message-list endpoint truncates the base64-encoded `content`
  field to a fixed byte length, which can land mid a multi-byte UTF-8
  character (e.g. a Polish "ą"/"ę"/"ń"). Decoding that then raised
  `UnicodeDecodeError`, and the integration fell all the way back to the
  raw, still-base64-encoded string - rendered by the card as one long
  unbroken blob. Now decodes the readable prefix instead (drops only the
  incomplete trailing bytes), matching how every other truncated message
  already reads.
- **Week-timetable card showing "Coś poszło nie tak"**: `LibrusTimetable
  Calendar.async_get_events` (used by any dashboard asking for a date
  range outside the coordinator's own current+next-week cache) called the
  API client directly, with none of the coordinator's forced-relogin-and-
  retry-once recovery for a session that expired mid-cycle. A live session
  expiry crashed the whole `/api/calendars/<entity>` request with an
  unhandled 500. The coordinator now exposes a reusable
  `async_fetch_timetable_week` that applies the same one-retry recovery
  outside the normal poll cycle too; if that retry also fails, the
  calendar degrades to "no lessons known for that week" instead of
  crashing the request.

## 0.4.9

- Fixed the automation blueprints table: all four "Import Blueprint" badges
  looked identical and sat in an unlabeled row below the table, with no
  visual way to tell which button imported which blueprint. Each badge now
  sits inline in its own row, next to that blueprint's name and
  description.
- Split the Entities table's `sensor`/`calendar` type tag into its own
  column instead of prefixing the entity name - the mixed tag+name text
  was wrapping awkwardly on narrower screens.
- Documented the companion **[Librus Synergia Cards](https://github.com/MichalZaniewicz/ha-librus-synergia-cards)**
  repo (22 cards, shipped this session) in the README - see the "Custom
  Lovelace cards" section.

## 0.4.8

Two more attributes needed by the new `ha-librus-synergia-cards` repo's
card designs:

- The *Subject average* sensor now exposes a full `grades` attribute (the
  complete per-grade log for that subject - value/category/date/comments,
  newest first), not just the latest one - needed for a "grade log" style
  card, per-subject or across every subject at once.
- The *Attendance* sensor now exposes `last_absence_date`, for an
  absence-free-streak style card.

## 0.4.7

- The *Subject average* sensor now exposes a plain `subject` attribute
  (the resolved subject name, e.g. "Matematyka") - needed by the new
  companion `ha-librus-synergia-cards` repo to group per-subject data,
  since the only place the name previously appeared was baked into
  `friendly_name` via a per-language translation string, which is fragile
  to parse back apart in JavaScript.

## 0.4.6

- Fixed an oversight from v0.4.5: the *Subject average* sensor's latest-
  grade info never actually exposed the resolved `Grades/Comments` text,
  even though the correlation fix that round computed it correctly. New
  `latest_grade_comments` attribute.

## 0.4.5

Closed most of the remaining feature-parity gaps using exact field names
read from szkolny-eu/szkolny-android's own reference parser (not guessed) -
even without any real populated example on the test account yet.

- **Resolved a long-standing unverified detail**: `Notes[].Positive` is now
  confirmed - `0` = negative, `1` = positive, anything else = neutral. The
  Behaviour notices sensor's `recent` attribute now shows this as
  `sentiment` instead of the bare number.
- **Fixed a real bug**: grade comments were assumed to be embedded inside
  each `/Grades` item - they're actually a separate `Grades/Comments`
  endpoint, with each grade's own `Comments` field holding ids into it.
  Fixed the correlation (handles both a bare-id list and an object-id
  list defensively).
- **New:** Homework assignments sensor - real "zadania domowe", distinct
  from the Agenda calendar's general feed.
- **New:** Behaviour grade sensor - the formal "ocena zachowania", distinct
  from the free-text Behaviour notices ("uwagi") sensor.
- **New:** Descriptive grades sensor - this school has descriptive grades
  enabled (confirmed via the `Units` endpoint) instead of point-scale
  grades.
- Parent-teacher conferences (`ParentTeacherConferences`) are now merged
  into the Agenda calendar as a defensive extra - live-verified redundant
  with the general agenda feed for this account, but costs nothing to add.
- None of the three new sensors have ever shown real data - their
  endpoints have been empty every time this account has been checked.
  `PointGrades` (confirmed disabled for this school) and `TextGrades`
  (enablement unknown) remain deliberately unwired.

## 0.4.4

Deeper pass over szkolny-eu/szkolny-android's raw endpoint list (every
`LibrusApi*.kt` file, not just the higher-level feature-flag list used for
the 0.4.0 round), live-probed against the real account.

- **Behaviour notices** sensor's `recent` attribute now resolves each
  note's category id to its real name (e.g. "Praca na lekcji") via the
  `Notes/Categories` endpoint - confirmed live with real data.
- New client methods for endpoints confirmed real+reachable but empty on
  the test account, not yet wired into any entity (same treatment as
  `VirtualClasses`/`ParentTeacherConferences` before them):
  `BehaviourGrades/Points` (+ Categories) - a formal "ocena zachowania"
  behaviour grade, distinct from Notes/"uwagi"; `PointGrades`,
  `DescriptiveGrades`, `TextGrades` - alternate grading systems (this
  account's school has descriptive grades enabled, not point grades, per
  the new `Units` endpoint); `Grades/Comments`.
- **Flagged, not yet fixed**: `Grades/Comments` turned out to be a
  *separate* endpoint from `/Grades`, casting real doubt on this
  integration's assumption that grade comments arrive nested inside each
  `/Grades` item. Unconfirmed either way - no real grade with a comment
  exists yet to check against.

## 0.4.3

- **Unread announcements** sensor's `recent` attribute now carries a content
  preview and start/end/creation dates for each announcement, not just a
  bare subject list (`titles`) - matching the Behaviour notices and Unread
  messages sensors' existing pattern. No extra API calls - this data was
  already fetched and parsed, just not surfaced.

## 0.4.2

- **Fixed:** a session that expired mid-cycle (Librus rejecting a data
  request with HTTP 401/403) no longer immediately asks you to reauthenticate.
  Librus's real session lifetime can apparently run shorter than this
  integration's own conservative ~20h estimate - the coordinator now forces
  one silent re-login with the already-stored password and retries before
  ever surfacing Home Assistant's "reauthenticate" prompt. Reauth is only
  shown if that forced re-login itself fails (genuinely wrong password,
  captcha, or an account action required on Librus's own site) - something
  that really does need your attention. Confirmed live: this previously
  showed as "Autoryzacja wygasła" ("Authorization expired") in Home
  Assistant's repairs list even though the stored password was still
  correct.

## 0.4.1

- The unread-messages sensor's `mailbox_breakdown` attribute now shows the
  per-mailbox unread count (inbox/notes/alerts/substitutions/absences/
  justifications/trash) - the Wiadomości unread-count call already returns
  all of these, so this is exposed at zero extra API cost.

## 0.4.0

Pulled the complete feature list from szkolny.eu's own open-sourced app
(`LibrusFeatures.kt`) and live-probed every plausible gap against the real
account to close as many of them as possible without guessing at unseen
response shapes.

- **New:** School sensor (name, address, head teacher, contact details).
- **New:** Class sensor (class name, homeroom teacher, semester/school-year
  boundary dates).
- **New:** Free days calendar - the whole school year's holidays/breaks
  (`SchoolFreeDays` + `ClassFreeDays`).
- Agenda calendar events are now prefixed with their category when known
  (e.g. "[Sprawdzian] Matematyka: ...", via `HomeWorks/Categories`).
- Confirmed live and closed: the `Grades/Types` reference endpoint verifies
  every non-numeric grade mark Librus uses is correctly excluded from
  averages (see README's "Known limitations").
- `VirtualClasses` and `ParentTeacherConferences` client methods added but
  not wired into any entity yet - both confirmed real, both empty on the
  test account so far.

## 0.3.0

- **New:** an original inline brand icon (a generic notebook design, not
  Librus's own logo) - the integration page no longer shows HA's generic
  fallback placeholder.
- **New:** four ready-to-import automation blueprints (new grade, new
  behaviour notice, new announcement, new message notifications) under
  `blueprints/automation/librus_synergia/`.
- `librus_synergia_new_grade` and `librus_synergia_new_note` events now
  include the resolved subject/teacher name alongside the raw id, so an
  automation doesn't need its own lookup.

## 0.2.0

- **New:** Wiadomości (private messages) support - an unread-inbox-count
  sensor with sender/topic/preview for recent messages, and a
  `librus_synergia_new_message` event. Reading it never marks anything read
  in real Librus - only the message list/count endpoints are ever called,
  never the per-message detail one.
- **Changed:** the Attendance sensor now counts real absences instead of
  every attendance record (which was mostly just ordinary "present" marks) -
  the full breakdown, including presence marks, is still in its attributes.
- Fixed the device/entry title showing the login owner's name instead of the
  student's, for accounts where those differ (e.g. a parent-managed login).
- Fixed HACS/hassfest validation issues from the initial release (an invalid
  manifest key, missing repo topics).

## 0.1.0

- Initial release. Login via the same cookie/session flow Librus's own
  website uses (reverse-engineered from `emsi/librus_pyapi`), avoiding the
  reCAPTCHA-prone flow other Librus integrations use. Grades, attendance,
  behaviour notices, timetable, agenda, announcements and lucky-number
  sensors/calendar entities.
