# Librus Synergia (unofficial) for Home Assistant

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/hero.svg" alt="Your child's school day, inside Home Assistant" width="100%">
</p>

<p align="center">
  <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/releases"><img alt="Release" src="https://img.shields.io/github/v/release/MichalZaniewicz/ha-librus-synergia?style=for-the-badge&label=release&labelColor=2a2470&color=7c6cff"></a>
  <a href="https://hacs.xyz"><img alt="HACS" src="https://img.shields.io/badge/HACS-custom-f6b14a?style=for-the-badge&labelColor=2a2470"></a>
  <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/actions/workflows/test.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/MichalZaniewicz/ha-librus-synergia/test.yml?branch=main&style=for-the-badge&label=tests&labelColor=2a2470&color=5fc98a"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/github/license/MichalZaniewicz/ha-librus-synergia?style=for-the-badge&labelColor=2a2470&color=948cf2"></a>
</p>

Your child's [Librus Synergia](https://synergia.librus.pl/) e-register, inside Home Assistant. Grades, attendance, the timetable, tests, homework, messages and the lucky number become sensors and calendars, with notifications and automations that actually help a family's school week.

> [!TIP]
> ⭐ **Enjoying this integration?** Every star is real motivation to keep building new features :)
>
> ☕ Want to say thanks another way? You can [buy me a coffee](https://buymeacoffee.com/zanula).

<!-- The badge lives OUTSIDE the alert on purpose: Home Assistant/HACS rewrites a GitHub alert
into <ha-alert> and drops every child whose textContent is empty, which silently removes any
<img> placed inside it. -->

[![Star this repo](https://img.shields.io/github/stars/MichalZaniewicz/ha-librus-synergia?style=for-the-badge&logo=github&label=STAR%20THIS%20REPO&labelColor=555555&color=ffc107)](https://github.com/MichalZaniewicz/ha-librus-synergia) [![Buy me a coffee](https://img.shields.io/badge/BUY%20ME%20A%20COFFEE-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/zanula)

<p align="center">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=MichalZaniewicz&repository=ha-librus-synergia&category=integration"><img alt="Open your Home Assistant instance and open a repository inside the Home Assistant Community Store." src="https://my.home-assistant.io/badges/hacs_repository.svg"></a>
</p>

<p align="center">
  <b><a href="https://github.com/MichalZaniewicz/ha-librus-synergia/wiki">Documentation (wiki)</a></b> · <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Installation">Installation</a> · <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Configuration">Configuration</a> · <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Entities">Entities</a> · <a href="https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Blueprints">Blueprints</a> · <a href="https://github.com/MichalZaniewicz/ha-librus-synergia-cards">Cards</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/trailer.webp" alt="Librus Synergia for Home Assistant - the 45-second trailer" width="100%">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/stats.svg" alt="37 sensors, 18 event entities, 42 blueprints, 77 cards, no captcha" width="100%">
</p>

## What it does

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/features.svg" alt="Everything from the e-register, report card forecast, 30 ready-made notifications, the school day at home, weekly AI summary, Ask Assist" width="100%">
</p>

<details>
<summary><b>Every feature, in detail</b></summary>

- 📚 **Everything from the e-register.** Grades with comments and categories, averages per subject, attendance, behaviour notes and grade, the timetable, tests and homework, messages, announcements, the lucky number - and what was actually taught in each lesson.
- 📝 **Know what to revise.** For every upcoming test, the topics taught in that subject since the previous test, with the lessons your child missed marked - on a card, in a reminder a few days before, and in Assist's answers.
- 📚 **Catch up after an absence.** On the day your child is back, the topics of the missed lessons and the homework given meanwhile, per subject - as a notification and a card to tick off.
- 🎯 **Know the report card before it's written.** A forecast of every subject's report-card grade from its average and your school's thresholds, how many 6s lift it and how many 1s drop it, and an alarm when a subject heads for a 1.
- 🔔 **Notifications that matter.** A new grade, a cancelled lesson or a room change, a test tomorrow, a test moved to another day, a school trip, an unexcused absence - 42 ready-made blueprints, one click to import. Or build your own in the automation editor: Librus triggers (*New grade*, *Timetable change*, ...) and conditions (*School day*, *Test within 24 hours*, ...) are in its list, with filters such as "only a 1 or a 2".
- 🏠 **The school day in your home.** *School day today/tomorrow* and *At school* sensors, school start and end times: wake the house before the first lesson, skip the alarm on a day off, remind you when to leave for pick-up. A sensor shows how this week differs from the usual timetable.
- 🤖 **A weekly summary written by AI.** Once a week, your own AI model in Home Assistant sums up grades, attendance, behaviour and the week ahead, with 2-4 concrete to-dos.
- 🗣️ **Ask Assist.** *"What does Ola have tomorrow?"* *"When is the next maths test?"* - by voice or in the chat.
- 📎 **Message and homework attachments,** straight to your device, without marking the message read in Librus.
- 🛟 **Keeps working when Librus doesn't.** The last good data stays up through an outage, the session renews itself, and a normal login needs no captcha.
- 👨‍👩‍👧 **Several children.** One entry per child; every notification says whose news it is.

</details>

<p align="center">
  <a href="https://github.com/user-attachments/assets/da3ab933-a071-472a-8dac-2e60d9a624ff"><img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/video-header.svg" alt="Don't want to read? Watch the 3-minute tour" width="100%"></a>
</p>

<p align="center">🔊 <b>The video starts muted</b> - click the speaker icon in the player to hear the voice-over.</p>

https://github.com/user-attachments/assets/da3ab933-a071-472a-8dac-2e60d9a624ff

## Ideas for your automations

<p align="center">
  <a href="https://github.com/user-attachments/assets/23d96479-4d19-40b7-97f9-d6cc70f4e341"><img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/ideas-header.svg" alt="16 ideas for your automations: watch the 4-minute film" width="100%"></a>
</p>

<p align="center">🔊 <b>The video starts muted</b> - click the speaker icon in the player to hear the voice-over.</p>

https://github.com/user-attachments/assets/23d96479-4d19-40b7-97f9-d6cc70f4e341

Sixteen things your home can do with school data, from a wake-up light that follows the timetable to a reminder to leave for the parent-teacher meeting. Half of them come as ready-made blueprints, and the code for the rest is on the **[Automation ideas](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Automation-ideas)** page in the wiki.

## Weekly AI summary

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/ai-summary.webp" alt="Weekly AI summary: every Sunday, the week in a minute" width="100%">
</p>

Once a week, the AI model you already use in Home Assistant (Gemini, OpenAI, Claude, or a local Ollama) sums up the school week: the grades and how the averages moved, attendance, behaviour, what's coming next week and, if you want, the important points from the school's messages. Read it on the dashboard, get it as a phone notification with a blueprint, or press *Generate* any time. **[Setting it up](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Weekly-AI-summary)**

## A dashboard in minutes

<p align="center">
  <a href="https://github.com/MichalZaniewicz/ha-librus-synergia-cards"><img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/cards-wall.webp" alt="75 cards, one school dashboard" width="100%"></a>
</p>

**[Librus Synergia Cards](https://github.com/MichalZaniewicz/ha-librus-synergia-cards)** is a companion repo with 77 cards made for this integration - add it in HACS as a *Dashboard*. Then pick **Szkoła (Librus)** under Settings → Dashboards → Add dashboard for a [ready-made dashboard](https://github.com/MichalZaniewicz/ha-librus-synergia-cards#ready-made-dashboard) with a tab for every child.

<details>
<summary><b>See all 77 cards</b></summary>

![Librus Synergia Cards preview](https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia-cards/main/docs/screenshots/cards-overview-dark.png)

</details>

## Get started

<p align="center">
  <img src="https://raw.githubusercontent.com/MichalZaniewicz/ha-librus-synergia/main/docs/readme/steps.svg" alt="Get started: download in HACS, restart, add the integration, log in" width="100%">
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=MichalZaniewicz&repository=ha-librus-synergia&category=integration"><img alt="Open this repository in HACS" src="https://my.home-assistant.io/badges/hacs_repository.svg" height="32"></a>
  &nbsp;
  <a href="https://my.home-assistant.io/redirect/config_flow_start/?domain=librus_synergia"><img alt="Add the Librus Synergia integration to Home Assistant" src="https://my.home-assistant.io/badges/config_flow_start.svg" height="32"></a>
</p>

1. **Download** *Librus Synergia (unofficial)* in HACS - the first button opens it (or add this repository in HACS as an *Integration*).
2. **Restart** Home Assistant.
3. **Add the integration** - the second button, or Settings → Devices & services → **Add integration** → **Librus Synergia**.
4. **Log in** with your child's Librus login (e.g. `1234567u`) and password. One entry per child.

Then pick the [blueprints](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Blueprints) you want and add [the cards](https://github.com/MichalZaniewicz/ha-librus-synergia-cards). Full instructions, every option and every entity are in the **[wiki](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki)**.

> [!NOTE]
> This is an unofficial integration using Librus's private API, and it may violate Librus's Terms of Service. Use your own account at your own risk. Your password is stored in Home Assistant (never sent anywhere but Librus) so the integration can log in again on its own when a session lapses - [why](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Installation#your-password-and-the-session).

## Documentation

Everything else is in the **[wiki](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki)**:

- **Getting started:** [Installation](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Installation) · [Configuration](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Configuration) - setting it up, every option with its default.
- **Features:** [Weekly AI summary](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Weekly-AI-summary) · [Ask Assist](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Ask-Assist) · [Blueprints](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Blueprints) (all 30, with import buttons).
- **Reference:** [Entities](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Entities) · [Events](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Events) · [Services](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Services) - every sensor and its attributes, every event and its data, the actions.
- **Background:** [How it works](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/How-it-works) · [Known limitations](https://github.com/MichalZaniewicz/ha-librus-synergia/wiki/Known-limitations) - the login, outages, the year-long grade history, what's still unverified.

## Related projects

- **[Librus Synergia Cards](https://github.com/MichalZaniewicz/ha-librus-synergia-cards)**: 71 Lovelace cards for this integration.
- **[librus-synergia](https://github.com/MichalZaniewicz/librus-synergia)**: the Python library this integration is built on (`pip install librus-synergia`). Use it in your own scripts, or from the command line.
- **[Unofficial Librus API notes](https://michalzaniewicz.github.io/librus-synergia/)**: the login flow and every endpoint's response shape.

## Contributors

Thanks to everyone who sent code to this project:

- <img src="https://github.com/keysim86.png?size=40" width="20" height="20" alt=""> [@keysim86](https://github.com/keysim86): point-graded subjects in the forecast, the new-grade event, the badges, the streak and the rank (and a fair weight for point-graded subjects in it); only the student's own class free days; events that arrive while Home Assistant restarts; edited and deleted grades; the weekly AI summary made up after a failed run; teachers' comments on point grades; the honours badge progress with point grades and praise / reprimand counts on behaviour notices; the semester of each grade
- <img src="https://github.com/Lucaspog.png?size=40" width="20" height="20" alt=""> [@Lucaspog](https://github.com/Lucaspog): kindergarten timetable and classroom names
- <img src="https://github.com/snooppoland-cpu.png?size=40" width="20" height="20" alt=""> [@snooppoland-cpu](https://github.com/snooppoland-cpu): Russian translation; Assist reading a whole message

## Supporters

Thanks to everyone who [bought me a coffee](https://buymeacoffee.com/zanula) for the Librus projects:

- **Anonymous supporter**
- **Anonymous supporter**
- **Anonymous supporter**
- **Kacpi**
- **Anonymous supporter**
- **Maciej Kozień**
- **Mateusz**
- **Paweł**
- **devNull**
- **M4hSzyna**

## Acknowledgments

- [`emsi/librus_pyapi`](https://github.com/emsi/librus_pyapi) (MIT): the current login flow is based on this project's implementation.
- [`szkolny-eu/szkolny-android`](https://github.com/szkolny-eu/szkolny-android) (GPL-3.0): an independent, open-source e-register app. Its source helped identify Librus's endpoint and field names. No code was taken from it.
- [`RustySnek/librus-apix`](https://github.com/RustySnek/librus-apix): referenced for grade-value conventions.

## License

MIT - see [LICENSE](LICENSE).
