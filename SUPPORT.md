# Getting help

Cloudfree Studio is a small open-source project without paid support. Help happens in public on GitHub, so that the next person with the same question finds the answer.

## First look here

- **Installation, storage location, updating, uninstalling:** [docs/INSTALL.md](docs/INSTALL.md), including its [troubleshooting section](docs/INSTALL.md#troubleshooting).
- **What runs on which computer:** [docs/HARDWARE.md](docs/HARDWARE.md).
- **Using Studio:** [docs/MANUAL.md](docs/MANUAL.md).
- **Offline and Enterprise mode:** [docs/MODES.md](docs/MODES.md).
- **The local OpenAI-compatible API:** [docs/LOCAL-API.md](docs/LOCAL-API.md).
- **Known problems and fixed bugs:** [open issues](https://github.com/jkaem33/cloudfree-studio/issues) and the [changelog](CHANGELOG.md).

Studio can also help you itself: "Operations" under "Status" at the bottom of the sidebar opens the diagnostics (status, versions, recent errors). If the Mac app or the desktop app cannot start the server, its recovery screen shows the last log lines and can run a check and copy the details.

## Ask or report

| What | Where |
|---|---|
| Something does not work | [Bug report](https://github.com/jkaem33/cloudfree-studio/issues/new?template=bug.yml) |
| It ran, well or badly, on your computer | [It ran on my computer](https://github.com/jkaem33/cloudfree-studio/issues/new?template=worked.yml) |
| An idea or a wish | [Idea](https://github.com/jkaem33/cloudfree-studio/issues/new?template=idea.yml) |
| A security problem | **Not** as an issue: GitHub's private reporting, see [SECURITY.md](SECURITY.md) |
| Behavior that breaks the [code of conduct](CODE_OF_CONDUCT.md) | as described there (private reporting or an issue) |

A good report contains:

- the computer: Mac, Windows PC or Linux, chip or graphics card, memory, system version;
- the version (Settings › About & updates, or `git rev-parse --short HEAD`);
- what you did, what you expected and what happened;
- the diagnostics or the last lines of the log (`data/logs/` in your Studio folder; older installs: `daten/logs/`).

Before you post diagnostics or logs, read them: they contain no chat texts or prompts, but they do contain folder names, which can include your user name.

## What to expect

Answers come when the maintainers have time. Windows and Linux have not yet been tested on real PC hardware with a graphics card (see [docs/HARDWARE.md](docs/HARDWARE.md)); [reports from such computers](https://github.com/jkaem33/cloudfree-studio/issues/new?template=worked.yml) are especially welcome.

Studio sends no usage data, so the project cannot see your installation. Everything we know comes from what you write in the report.
