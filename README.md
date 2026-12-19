# Days Without Bugs for InkyPi

A plugin for [InkyPi](https://github.com/fatihak/InkyPi), the Raspberry Pi e-ink display project. It shows how many days have passed since the last bug was fixed in your issue tracker, in the spirit of the classic "N days without accidents" sign. It works with **YouTrack** and **Jira**.

| Full mode | Minimal mode |
|---|---|
| ![Full mode](docs/preview-full.png) | ![Minimal mode](docs/preview-minimal.png) |

## How it works

1. The plugin finds the issues of one developer: issues whose **Developer** field equals the given login. It uses a dedicated field instead of Assignee on purpose, because by the time a task is tested the assignee is often the tester.
2. It looks at the **sub-bugs** of those issues: subtasks whose type is `Bug` and whose state is `Fixed`.
3. For the most recently changed ones, it reads the issue history to find the moment the state became `Fixed` (falling back to the resolved date).
4. The counter shows the days since the latest such fix. A newly fixed sub-bug resets it to 0.

Field names, link types, bug types and fixed states are all configurable in the settings form. Several values can be given separated by commas.

## Installation

InkyPi installs third-party plugins with its own CLI. On the Raspberry Pi run:

```bash
inkypi plugin install days_without_bugs https://github.com/pushax/inkypi-days-without-bugs
```

The command copies the `days_without_bugs` folder from this repository into `InkyPi/src/plugins/` and restarts the InkyPi service. Then:

1. Add your tracker credentials to `InkyPi/.env` (see [Tracker setup](#tracker-setup)) and restart once more: `sudo systemctl restart inkypi.service`.
2. Open the InkyPi web UI, pick **Days Without Bugs**, fill in the tracker URL and the developer login, and add it to a playlist.

To update the plugin, run the same `install` command again. To remove it: `inkypi plugin uninstall days_without_bugs`. `inkypi plugin list` shows installed plugins.

The plugin needs no extra Python packages beyond what InkyPi already ships.

## Tracker setup

### YouTrack

Create a permanent token (Profile → Account Security → New token, scope YouTrack) and add it to `.env`:

```
YOUTRACK_TOKEN=perm:...
```

In the form choose **Tracker → YouTrack** and enter your YouTrack URL, for example `https://yourcompany.youtrack.cloud`. By default sub-bugs are issues linked with the `Subtask` link type. The **Extra query** field takes YouTrack search syntax, for example `project: ABC`.

### Jira

In the form choose **Tracker → Jira**, enter the URL and pick the deployment type.

- **Jira Cloud**: create an API token at id.atlassian.com → Security → API tokens and add:
  ```
  JIRA_EMAIL=you@company.com
  JIRA_TOKEN=your-api-token
  ```
  Enter the developer's **account ID** as the login: JQL on Jira Cloud matches users by account ID.
- **Jira Server / Data Center**: create a personal access token and add:
  ```
  JIRA_TOKEN=your-personal-access-token
  ```
  Use the developer's regular username as the login.

In Jira, sub-bugs are the **sub-tasks** of the developer's issues. The **Extra query** field takes JQL, for example `project = ABC`.

## Starting value

The **Days without bugs so far** field sets where the count starts. Enter, say, `100` if you already know you have gone 100 days without bugs. It is stored as a "no bugs since" date, so the counter keeps growing on its own: tomorrow it shows 101. A sub-bug fixed after that date resets the counter as usual.

If you leave the field empty, the first check fills it in with the date of the latest fixed sub-bug, so the form shows the real number of days. Clear the field to fill it again. The value is saved on regular playlist refreshes; a manual "Update now" does not save plugin settings.

## Display options

- **Display mode**: *Full* shows the title, subtitle, number, label, last fixed bug and record. *Minimal* shows only the big number and the label.
- **Title / Subtitle**: optional text above the number.
- **Label**: the text under the number. Give one phrase, or several forms separated by `|` so the word agrees with the number, for example `day without bugs | days without bugs` (two forms, also for Greek) or the three Russian forms `день без багов | дня без багов | дней без багов`.
- **Last bug line**: a template with `{id}`, `{date}` and `{summary}`.
- **Record line**: a template with `{days}` ("42 days") or `{n}` (just the number). Turn it on with **Show record streak**.
- **No bugs text**: shown when no fixed sub-bugs are found.
- **Colour of 0**: *Red* (default) draws the number in pure red when the counter is 0, so three-colour black/white/red panels use their red ink. *Same as text* turns this off.
- **Default text language**: English (default), Russian or Greek, used for any text field left empty. Greek uses a system font (DejaVu Sans or Noto Sans), because Jost has no Greek letters.

InkyPi's standard style settings (background, text color, margins, frame) apply as well.

## APIs used

- YouTrack REST API ([docs](https://www.jetbrains.com/help/youtrack/devportal/youtrack-rest-api.html)): needs a permanent token, no extra cost.
- Jira REST API ([Cloud](https://developer.atlassian.com/cloud/jira/platform/rest/v3/), [Server / Data Center](https://developer.atlassian.com/server/jira/platform/rest/)): needs an API token or a personal access token, subject to your Jira instance's rate limits.

The plugin makes a few requests per refresh, so a normal playlist interval stays well within the limits.

## Status

Work in progress: tested against mock YouTrack and Jira servers, feedback from real instances is welcome.

## Repository layout

```
days_without_bugs/
├── days_without_bugs.py   # plugin class, YouTrack client, counting logic
├── jira_client.py         # Jira Cloud and Server/Data Center client
├── settings.html          # settings form in the InkyPi web UI
├── plugin-info.json
├── icon.png
└── render/                # HTML and CSS templates rendered to the display
```

## License

MIT, see [LICENSE](LICENSE).
