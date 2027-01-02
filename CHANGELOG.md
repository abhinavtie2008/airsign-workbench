# Changelog

Notable changes, newest first, in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format. There are no releases yet, so entries sit under *Unreleased*.

## Unreleased

### Added

- Report each `airsign test-fixture` sandbox prerequisite as present or missing in `airsign doctor` text and JSON output (#68).

### Changed

- Require a claim comment before assignment and link it in each PR (#91).
- Start every contribution with an issue and use the new setup, ownership and architecture guide (#81).
- The protected-read experiment can now check a single Claude Messages proposal with explicit opt-in. Offline runs use a synthetic response (#55).
- Clarified independent code-review requirements, including for maintainer-authored pull requests (#97).

### Fixed

- Require TLS 1.2 or newer explicitly on the local trial HTTPS servers.
- Run the Linux trials with a private procfs so nested bubblewrap can enforce its user namespace limit (#48).
- A signed fixture edit that fails after writing is no longer recorded as `failed`. History shows what is on disk.
- A signed approval that arrives during recovery now waits for it instead of being used up.

### Added

- Harden code-owner reminders, claims, agent evidence, sync and emergency revocation (#122).
- Verify isolated bot installs and recover a private cache with active agent access disabled (#120).
- Add a private maintainer dashboard and opt-in local CLI traces (#118).
- Coordinate scoped local MCP agents and compare their task handoffs (#116).
- Explain maintainer action policy and test single-use approvals with an offline simulator (#114).
- Prepare local inbox reports, issue and PR checks, and Discussion drafts (#109).
- Add read-only Workbench sync, local source search and relationship lookup (#107).
- Validate the maintainer tool in CI and add an internal local event ledger (#105).
- Add an optional offline maintainer diagnostic under `tools/airsign-bot` (#103).
- Map CLI and offline trial controls to their evidence and limits (#83).
- Build searchable documentation, report supplemental security findings and prepare release drafts (#92).
- Run a fixed whitespace test in a read-only Linux sandbox and report the child exit status with `airsign test-fixture` (#63).
- Add `session review --apply-scratch` for one approved edit to a disposable copy and report verification separately from the skipped workspace write (#61).
- Preview a text replacement and optionally record a one-time simulated decision on the controlling terminal (#59).
- Copy individually authorized files into disposable scratch storage and check original versions before handoff (#57).
- Connect the scripted broker to the packaged session daemon and exercise the decision and result sequence from the installed wheel (#53).
- Withhold both tools when a scripted response pairs a permitted read with an unsupported command in either order (#45).
- Withhold an unsupported scripted Bash request before delivery and verify its redacted history on restart (#43).
- Require the five scripted gate scenarios in readiness, including policy denial of an unattended edit (#41).
- Inspect recorded gate sessions from a fresh process after broker exit (#37).
- Read-only reconciliation of scripted decisions and audit events after service loss (#35).
- Session-bound local process for scripted gate decisions and correlated audit events (#33).
- Filter recent actions for blocked requests, errors and uncertain outcomes (#31).
- Recent fixture actions with full IDs, UTC times and the latest recorded evidence (#29).
- Plain-language summaries of recorded fixture actions, including incomplete outcomes (#27).
- Read-only lookup of a recorded fixture timeline by action or signed request ID (#25).
- Redacted reasons for withheld scripted actions in review history (#23).
- Interactive terminal review of one scripted scratch edit before the sandbox receives it (#21).
- Independent checks of fixture working files after each scripted tool report (#19).
- Optional persistent audit history for scripted tool decisions, broker delivery and reported results (#17).
- Scripted HTTPS trial that checks policy and signed review before releasing a tool request (#15).
- Workspace registration and versioned session mandates (#1).
- File permission previews with allow, review and deny decisions (#2).
- Redacted session receipts with replay (#3).
- Linux experiments for signed, one-use fixture approvals with reviewer history and recovery (#4 to #9).
- A workflow that runs the Linux sandbox trials on main and retains the original readiness report.
- Contributor CI checks, review rules, templates, security policy and the Apache 2.0 license (#11).
- Integration tests and a Linux trial covering CLI policy receipts, signed fixture edits and recovery together (#10).
- A roadmap in four parts and first-contribution steps for new contributors.
