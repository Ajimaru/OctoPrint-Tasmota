<!-- markdownlint-disable MD033 MD041 -->
<p align="center">
  <img src="assets/img/tasmota.svg" alt="OctoPrint‑Tasmota icon" width="96" />
</p>
<h1 align="center">OctoPrint‑Tasmota</h1>
<!-- markdownlint-enable MD033 MD041 -->

[![License](https://img.shields.io/github/license/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=gnu&logoColor=white)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9--3.15-blue?style=flat-square&logo=python&logoColor=white)](https://www.python.org)
[![OctoPrint](https://img.shields.io/badge/OctoPrint-1.10.0%2B-blue?style=flat-square&logo=octoprint&logoColor=white)](https://octoprint.org)
[![Release](https://img.shields.io/github/v/release/Ajimaru/OctoPrint-Tasmota?sort=semver&style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/releases/latest)
[![Pre-release](https://img.shields.io/github/v/release/Ajimaru/OctoPrint-Tasmota?include_prereleases&sort=semver&label=pre-release&style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/releases)
[![Downloads](https://img.shields.io/github/downloads/Ajimaru/OctoPrint-Tasmota/total?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/releases)
[![Made with Love](https://img.shields.io/badge/made_with-%E2%9D%A4%EF%B8%8F-ff69b4?style=flat-square)](https://github.com/Ajimaru/OctoPrint-Tasmota)

**Switches Tasmota smart plugs and relays from OctoPrint, by hand or automatically around your prints.**\
**Records the energy use of power-monitoring plugs and powers off when the printer is idle.**

<!-- markdownlint-disable MD033 -->
<p align="center">
  <img src="assets/img/energy.png" width="440" alt="Energy graph with total energy, current, power and cost">
  <br>
  <em>Energy graph – consumption and cost of power-monitoring plugs over time</em>
</p>

<br>

<p align="center">
  <img src="assets/img/device-editor.png" width="560" alt="Tasmota Editor with the options of one device">
  <br>
  <em>Device editor – what each plug does on connect, upload, idle, error and more</em>
</p>

<!-- markdownlint-enable MD033 -->

## Highlights

- 🔌 **Navbar switches** – one icon per device, coloured by its state
- 🤖 **Automation** – on with connect or upload, off on idle, error, disconnect or thermal runaway
- 💤 **Power off on idle** – waits for cool-down and the timelapse, with a cancel countdown
- 📈 **Energy graph** – power, energy and cost of plugs with power monitoring, plus sensor values
- 🧾 **G-code and @-commands** – `M80`/`M81` and `@TASMOTAON`/`@TASMOTAOFF` from print files
- 🛡️ **Safe shutdown** – Tasmota countdown timers and system commands for a clean Pi shutdown

## About this fork

Forked from [jneilliii/OctoPrint-Tasmota](https://github.com/jneilliii/OctoPrint-Tasmota) by **jneilliii**.

> [!NOTE]
> I maintain this fork for my own printer setup with the help of
> AI, and if it helps others, even better. I have tested my changes to the best of my
> knowledge and ability; every change runs through CI and security scanning
> (CodeQL, secret scanning). Disclosed here per the OctoPrint plugin guidelines. Issues
> and discussions are welcome.

## Installation

In OctoPrint, open **Settings → Plugin Manager → Get More…**, paste this URL
under **… from URL**, click **Install** and restart OctoPrint:

```text
https://github.com/Ajimaru/OctoPrint-Tasmota/releases/latest/download/OctoPrint-Tasmota-latest.zip
```

The link always installs the newest stable release; updates then arrive through
OctoPrint's Software Update. Pre-releases and older versions are on the
[releases page](https://github.com/Ajimaru/OctoPrint-Tasmota/releases).

## Documentation

Configuration, usage and development notes live in the **[wiki](https://github.com/Ajimaru/OctoPrint-Tasmota/wiki)**:

- [Configuration](https://github.com/Ajimaru/OctoPrint-Tasmota/wiki/Configuration) – general options and every device option
- [User Guide](https://github.com/Ajimaru/OctoPrint-Tasmota/wiki/User-Guide) – switching, automation, energy graph and examples
- [Development Guide](https://github.com/Ajimaru/OctoPrint-Tasmota/wiki/Development-Guide) – hooks, API and code reference

## Code of Conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md).

## License

AGPL-3.0-or-later, like the original project – see [LICENSE](LICENSE). The original
repository declares the license only in its package metadata; this fork adds the license text.

## Support

- 🐛 [Issues](https://github.com/Ajimaru/OctoPrint-Tasmota/issues) – bug reports and feature requests
- 💬 [Discussions](https://github.com/Ajimaru/OctoPrint-Tasmota/discussions) – questions, ideas and show-and-tell

## 100% Badge Coverage

Every status and quality badge of this project, grouped by topic.

<!-- markdownlint-disable MD033 -->
<details>
<summary>Show all badges</summary>

### 🏗️ Build & Test

[![CI](https://img.shields.io/github/actions/workflow/status/Ajimaru/OctoPrint-Tasmota/ci.yml?branch=master&style=flat-square&label=CI&logo=githubactions&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/actions/workflows/ci.yml?query=branch%3Amaster)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/Ajimaru/OctoPrint-Tasmota/codeql.yml?branch=master&style=flat-square&label=CodeQL&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/actions/workflows/codeql.yml?query=branch%3Amaster)
[![Release](https://img.shields.io/github/actions/workflow/status/Ajimaru/OctoPrint-Tasmota/release.yaml?style=flat-square&label=release&logo=githubactions&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/actions/workflows/release.yaml)
[![Wiki sync](https://img.shields.io/github/actions/workflow/status/Ajimaru/OctoPrint-Tasmota/wiki-sync.yml?branch=master&style=flat-square&label=wiki&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/actions/workflows/wiki-sync.yml?query=branch%3Amaster)

### 🧪 Code Quality

[![Code style: Ruff](https://img.shields.io/badge/code%20style-ruff-261230?style=flat-square&logo=ruff&logoColor=D7FF64)](https://github.com/astral-sh/ruff)
[![Imports: isort](https://img.shields.io/badge/%20imports-isort-%231674b1?style=flat-square&labelColor=ef8336&logo=python&logoColor=white)](https://pycqa.github.io/isort/)
[![Code style: prettier](https://img.shields.io/badge/code_style-prettier-ff69b4?style=flat-square&logo=prettier&logoColor=white)](https://github.com/prettier/prettier)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?style=flat-square&logo=pre-commit&logoColor=white)](https://pre-commit.com/)
[![Codacy](https://img.shields.io/codacy/grade/c01c33d278084d7391b11ad18d2819cc/master?style=flat-square&logo=codacy&logoColor=white)](https://app.codacy.com/gh/Ajimaru/OctoPrint-Tasmota/dashboard?branch=master)
[![Coverage](https://img.shields.io/codecov/c/github/Ajimaru/OctoPrint-Tasmota/master?style=flat-square&logo=codecov&logoColor=white)](https://app.codecov.io/gh/Ajimaru/OctoPrint-Tasmota/tree/master)

### 🔄 Release

[![Versioning: PEP 440](https://img.shields.io/badge/versioning-PEP%20440-blue?style=flat-square&logo=python&logoColor=white)](https://peps.python.org/pep-0440/)
[![Release date](https://img.shields.io/github/release-date/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/releases)
[![Maintenance](https://img.shields.io/maintenance/yes/2026?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/graphs/commit-activity)

### 📊 Activity

[![Open issues](https://img.shields.io/github/issues/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/issues?q=is%3Aissue%20state%3Aopen)
[![Closed issues](https://img.shields.io/github/issues-closed-raw/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/issues?q=is%3Aissue%20state%3Aclosed)
[![Open PRs](https://img.shields.io/github/issues-pr/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/pulls?q=is%3Apr%20is%3Aopen)
[![Closed PRs](https://img.shields.io/github/issues-pr-closed/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/pulls?q=is%3Apr%20is%3Aclosed)
[![Last commit](https://img.shields.io/github/last-commit/Ajimaru/OctoPrint-Tasmota/master?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/commits/master)
[![Commit activity](https://img.shields.io/github/commit-activity/y/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/graphs/commit-activity)
[![Contributors](https://img.shields.io/github/contributors/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)](https://github.com/Ajimaru/OctoPrint-Tasmota/graphs/contributors)

### 🧾 Metadata

![Code size](https://img.shields.io/github/languages/code-size/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)
[![Security policy](https://img.shields.io/badge/security-policy-blue?style=flat-square&logo=github&logoColor=white)](SECURITY.md)
![Languages](https://img.shields.io/github/languages/count/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)
![Top language](https://img.shields.io/github/languages/top/Ajimaru/OctoPrint-Tasmota?style=flat-square&logo=github&logoColor=white)

</details>
<!-- markdownlint-enable MD033 -->

---

![Stars](https://img.shields.io/github/stars/Ajimaru/OctoPrint-Tasmota?style=social&logo=github)
![Forks](https://img.shields.io/github/forks/Ajimaru/OctoPrint-Tasmota?style=social&logo=github)
![Watchers](https://img.shields.io/github/watchers/Ajimaru/OctoPrint-Tasmota?style=social&logo=github)

**Like this plugin?** ⭐ Star the repo and share it with the OctoPrint community!
