# Contribution Guidelines

This document outlines what you need to know before **[creating tickets](#issues-tickets-however-you-may-call-them)**
or **[creating pull requests](#pull-requests)**.

## Contents

  * [Issues, Tickets, however you may call them](#issues-tickets-however-you-may-call-them)
  * [Linking to OctoPrint issues and pull requests](#linking-to-octoprint-issues-and-pull-requests)
  * [How to file a bug report](#how-to-file-a-bug-report)
    * [What should I do before submitting a bug report?](#what-should-i-do-before-submitting-a-bug-report)
    * [What should I include in a bug report?](#what-should-i-include-in-a-bug-report)
    * [Where can I find which version and branch I'm on?](#where-can-i-find-which-version-and-branch-im-on)
    * [Where can I find those log files you keep talking about?](#where-can-i-find-those-log-files-you-keep-talking-about)
    * [Where can I find my browser's error console?](#where-can-i-find-my-browsers-error-console)
  * [How to report a vulnerability?](#how-to-report-a-vulnerability)
  * [Setting up a development environment](#setting-up-a-development-environment)
  * [Pull requests](#pull-requests)
    * [Before you write code](#before-you-write-code)
    * [Branch and repository](#branch-and-repository)
    * [One change, nothing else](#one-change-nothing-else)
    * [Writing the change](#writing-the-change)
    * [Testing](#testing)
    * [Generated files and docs](#generated-files-and-docs)
    * [The pull request description](#the-pull-request-description)
    * [After you open it](#after-you-open-it)
    * [Compilation pull requests](#compilation-pull-requests)
  * [How is OctoPrint versioned](#how-is-octoprint-versioned)
  * [What do the branches mean?](#what-do-the-branches-mean)
  * [How should I format my commit messages?](#how-should-i-format-my-commit-messages)
  * [On AI use](#on-ai-use)
  * [Footnotes](#footnotes)

## Issues, Tickets, however you may call them

Please read the following instructions fully and follow them. You can
help the project tremendously this way: not only do you help the maintainers
to **address problems in a timely manner** but also keep it possible for them
to **fix bugs, add new and improve on existing functionality** instead of doing
nothing but ticket management.

```mermaid
flowchart TD
    Choice{What's up?} -->|I need help/support/have questions or anything else| Community["`Please use the Community Forum or Discord, see help.octoprint.org`"]
    Choice -->|I want to report a bug| ReadBug("`Read and follow **How to file a bug report** below`")
    ReadBug --> Checklist("`**Checklist**:
    - Right location? Octo**Print**, not OctoPi, no wifi/cam issues, no third party plugins, no forks
    - Does the problem appear on the current version?
    - Does the problem appear in safe mode?
    - Is there no bug report yet for this problem?
    `")
    Checklist -->|This is a new bug| NewBug[Create a new bug report on GitHub using the corresponding form]
    Checklist -->|There already is an issue for this bug| AddMeToo[Add a comment with a systeminfo bundle and reproduction steps]
    Choice -->|I have a request for a feature, documentation, ...| NewFR[Create a new feature request on GitHub using the corresponding form]
    Choice -->|I want to brainstorm a pull request or other possible changes| Community
    style Community stroke:red
    style NewBug stroke:green
    style AddMeToo stroke:green
    style NewFR stroke:green
    style Checklist stroke:yellow
```

- **[Read the FAQ](https://faq.octoprint.org)**
- If you want to report a **bug**, [read "How to file a bug report" below](#how-to-file-a-bug-report)
  and *[use the provided bug reporting form](#what-should-i-include-in-a-ticket)*.
  You do not need to do anything else with your ticket.
- If you want to post a **feature request** or a **documentation request**, add `[Request]`
  to your issue's title (e.g. `[Request] Awesome new feature`). A question on how to run/change/setup
  something is **not** what qualifies as a request here, use the
  [community forum at community.octoprint.org](https://community.octoprint.org) for
  such support issues.
- If you are a **developer** that wants to brainstorm a pull request or possible
  changes to the plugin system, please get in touch on the
  [community forum at community.octoprint.org](https://community.octoprint.org/c/development).
- If you need **support**, have a **question** or some **other reason** that
  doesn't fit any of the above categories, the issue tracker is not the right place.
  Consult the [community forum at community.octoprint.org](https://community.octoprint.org/c/support) instead.

No matter what kind of ticket you create, never mix two or more "ticket reasons"
into one ticket: One ticket per bug, request, brainstorming thread please.

> [!NOTE]
> A bot is in place that monitors new tickets, automatically
> categorizes them and checks new bug reports for usage of the provided template.
> That bot will only bother you if you open a ticket that appears to be a bug (no
> `[Request]` in the title) without the complete template, and it
> will do that only to ensure that all information needed to solve the issue is
> available for the maintainers to directly start tackling that problem.

## Linking to OctoPrint issues and pull requests

DecaPrint is a fork of OctoPrint. A link from one of our issues, pull requests or
comments to an OctoPrint issue or pull request makes GitHub add a backlink to the
upstream tracker, and upstream maintainers asked us to stop doing that.

Point the link at `redirect.github.com` instead of `github.com`. It redirects to the
same page without creating a backlink:

```text
https://redirect.github.com/OctoPrint/OctoPrint/issues/1234
https://redirect.github.com/OctoPrint/OctoPrint/pull/5678
```

A bare cross-reference such as `OctoPrint/OctoPrint#1234` also creates a backlink and
cannot carry the redirect host. Write it as the full redirect URL instead.

A bot rewrites these links in an issue, pull request, comment or review and leaves a
comment with the corrected addresses. For a bare reference it keeps the visible
`OctoPrint#1234` text and only changes the hyperlink target, so the text reads as it did
before.

## How to file a bug report

If you encounter an issue with OctoPrint, you are welcome to
[submit a bug report](https://github.com/OctoPrint/OctoPrint/issues/new?template=01_bug_report.yml).

Before you do that for the first time though please take a moment to read the
following section *completely* and also follow the instructions in the
"new issue" form. Thank you! :)

### What should I do before submitting a bug report?

1. **Make sure you are at the right location**. This is the bug tracker
   of the official version of OctoPrint, which is the 3D print server and
   corresponding web interface itself.

   **OctoPrint doesn't manage your network connection or your webcam nor
   can it fix your printer not getting detected as a serial interface** -
   if you have any kinds of problems with that, get in touch on the
   [community forum](https://community.octoprint.org).

   **This is not the bug tracker of OctoPi**, which is the preconfigured
   Raspberry Pi image including OctoPrint among other things - that one can be found
   [here](https://github.com/guysoft/OctoPi). If you have any kind of specific
   issue with how the OctoPi system is setup, go there please.

   **This is also not the bug tracker of any OctoPrint Plugins you
   might have installed**. Report any issues with those in their corresponding
   bug tracker (probably linked to from the plugin's homepage).

   Finally, **this is also not the right bug tracker if you are running a
   forked version of OctoPrint**. Seek help for such unofficial versions from
   the people maintaining them instead.

2. Please make sure to **test out the current version** of OctoPrint to see
   whether the problem you are encountering still exists, and **test without
   any third-party plugins enabled** to make sure it's not a misbehaving
   plugin causing the issue at hand. For that please restart OctoPrint in
   **safe mode**, either by selecting "Restart OctoPrint in safe mode" from
   the "System" menu, or by starting OctoPrint from the command line with
   `octoprint serve --safe`. Then try to reproduce your issue. Find out
   more about safe mode in the [docs](https://docs.octoprint.org/en/main/features/safemode.html).

   You might also want to try the current development version of OctoPrint
   (if you aren't already). Refer to the [FAQ](https://faq.octoprint.org)
   for information on how to do this.

3. The problem still exists? Then please **look through the
   [existing tickets](https://github.com/OctoPrint/OctoPrint/issues?state=open)
   (use the [search](https://github.com/OctoPrint/OctoPrint/search?q=&ref=cmdform&type=Issues))**
   to check if there already exists a report of the issue you are encountering.
   Sorting through duplicates of the same issue sometimes causes more work than
   fixing it. Take the time to filter through possible duplicates and be really
   sure that your problem definitely is a new one. Try more than one search query
   (e.g. do not only search for "timelapse" if you happen to run into an issue
   with your webcam, also search for "recording" etc). Do not only read the subject lines
   of tickets that look like they might be related, but also read the ticket itself!

   **Very important:** Please make absolutely sure that if you find a bug that looks like
   it is the same as your's, it actually behaves the same as your's. E.g. if someone gives steps
   to reproduce his bug that looks like your's, reproduce the bug like that if possible,
   and only add a "me too" if you actually can reproduce the same
   issue. Also **provide all information like Systeminfo Bundle, additional logs & versions, different reproduction steps**
   and whatever was additionally requested over the course of the ticket
   even if you "only" add to an existing ticket. The more information available regarding a bug, the higher
   the chances of reproducing and solving it. But "me too" on an actually unrelated ticket
   makes it more difficult due to on top of having to figure out the original problem
   there's now also a [red herring](https://en.wikipedia.org/wiki/Red_herring) interfering - so please be
   very diligent here!

If in doubt about any of the above - get in touch on the [community forums](https://community.octoprint.org)
instead of opening a ticket here. If you are actually running into a bug, we'll figure it out together
there.

### What should I include in a bug report?

First of all make sure your use **a descriptive title**. "It doesn't work"
and similar unspecific complaints are NOT descriptive titles.

**Always use the [bug reporting form](https://github.com/OctoPrint/OctoPrint/issues/new?template=01_bug_report.yml)** for new bug reports.

When adding a "me too" to an existing bug report, *always* include a system info bundle as well, and provide
your reproduction steps.

### Where can I find the System Info Bundle?

Please refer to [this FAQ entry](https://community.octoprint.org/t/what-is-a-systeminfo-bundle-and-how-can-i-obtain-one/29887).

### Where can I find which version and branch I'm on?

Please refer to [this FAQ entry](https://community.octoprint.org/t/how-can-i-find-out-the-version-of-octoprint-or-octopi-i-am-running/204/1).

### Where can I find those log files you keep talking about?

Please refer to [this FAQ entry](https://community.octoprint.org/t/where-can-i-find-octoprints-and-octopis-log-files/299/1).

### Where can I find my browser's error console?

See [How to open the Javascript Console in different browsers](https://webmasters.stackexchange.com/questions/8525/how-to-open-the-javascript-console-in-different-browsers)

## How to report a vulnerability?

Please refer to [the security policy](SECURITY.md). Never publish a vulnerability, or a fix
for one, in a public issue or pull request.

## Security audits for changes

Every change gets a security audit, the same way it gets tests. The rule, the risk register
and the findings log are in [`docs/security.md`](docs/security.md): read §1.1 before you
write the change, and add a row to §6 in the same pull request — a finding with its CWE,
fix and regression test, or a `no findings` row naming the surfaces and the sources you
consulted. `task security` runs the dependency and static-analysis scans, and
`task security-audit` regenerates the surface inventory. Neither replaces the audit.

A security fix may not break the plugin API: additions are welcome, removals, renames and
tightened signatures are not, and a fix that changes plugin-visible behaviour keeps a
compatibility shim instead.

## Setting up a development environment

See [the corresponding chapter in the documentation](https://docs.octoprint.org/en/dev/development/environment.html).
This also includes information on how to run the test suite and how to build
the documentation, the bundled virtual printer plugin and OctoPrint's versioning
and branching strategy, plus the commit message formatting guidelines.

## Pull requests

The rules below are not bureaucracy. They were derived from the pull requests that were
closed without being merged in [OctoPrint upstream](https://github.com/OctoPrint/OctoPrint),
which this project is a fork of. Each rule exists because a real contribution was turned
down over it, most of them many times over; where a single precedent is instructive it is
cited as `upstream #1234` so you can go and read the reasoning yourself.

Two things worth knowing before you read on:

* **"Closed" does not always mean "bad".** About a third of the upstream rejections we
  looked at were closed because the change was cherry-picked, merged in a reworked form,
  or reimplemented by the maintainer. A pull request is a proposal, not a contract.
* **The mechanical rules are checked for you.** [`.github/pr-validation.yml`](.github/pr-validation.yml)
  flags a forbidden base or source branch automatically. Everything else here is a human
  reading your diff, which is why it is written down.

### Before you write code

* **Start from a problem, not from a patch.** Describe the user-visible failure and how to
  reproduce it *before* the fix. `upstream #4697` was closed with "this is a solution to a
  problem that has not been fully explained yet", `upstream #2258` with "I don't understand
  the motivation behind this at all".
* **Decide whether it belongs in core at all.** As a general rule of thumb, anything only
  interesting to a small subgroup belongs in a plugin. Vendor specific G-code, firmware
  workarounds, personal layout preferences and "wouldn't it be cool" features are plugin
  material — `upstream #2999`, `#1283` and `#4758` were all declined on exactly this
  ground, with an explicit invitation to publish a plugin instead. If the plugin system
  doesn't let you do it, that gap *is* the pull request you are looking for.
* **Talk to a human first if the change is large or disruptive.** A refactor of a central
  module, a redesign of the UI, a new abstraction over settings: all of these need a
  conversation before the code exists. `upstream #3561`, `#591` and `#1741` died because
  they were opened unannounced and the approach or the timing didn't fit. A pull request
  is a bad place to negotiate a design.
* **Check that nobody is already on it.** Search open *and* recently merged pull requests
  and the commit log on `dev`, not only the issues. Duplicates and supersedings are the
  most common reason a good pull request gets closed without a merge.

### Branch and repository

* **Branch off `upstream/dev`, not off your own `dev`.** From your fork's `dev`, every
  unrelated commit you have ever made rides along —
  `upstream #830`, `#840`, `#1244` and `#383` were all closed over that, one of them after
  dragging a whole Python virtual environment into the diff.

  ```bash
  git fetch origin
  git switch -c feat/my-new-feature origin/dev
  ```

* **Open the pull request from that dedicated branch**, never from `main`, `bugfix`, `next`
  or `dev` — those are tracked branches and nothing but their own content belongs in them[^1].
* **Target `dev`.** [`.github/pr-validation.yml`](.github/pr-validation.yml) allows `dev`,
  `bugfix` and `next`; changes that are purely documentation, repository metadata or CI may
  also target `main`. If you are unsure, `dev` is the answer.
* **Leave "Allow edits by maintainers" enabled.** `pr-validation.yml` checks for it, and it
  is the difference between a maintainer fixing a typo in your branch and closing the PR.
* **Open it against this fork with the repository named explicitly.** This repository has
  an `upstream` remote that exists for fetching and diffing only; `gh` picks it when both
  remotes are present:

  ```bash
  gh pr create --repo nicholasgower/DecaPrint --base dev --head feat/my-new-feature
  ```

### One change, nothing else

* **One logical change per pull request, and complete.** Not "the smallest possible diff":
  `upstream #5276` shipped half a feature because the companion change was in a second PR.
  If a change needs JavaScript, a template and an API together, that is one pull request.
* **No unrelated files.** Stray `package-lock.json`s, editor and OS droppings, backups such
  as `BACKUP_ORIGINAL`, a committed virtualenv, or "while I was in there" refactorings all
  get the whole pull request rejected, because a merge is all-or-nothing.
* **No whitespace or reformatting churn inside a functional change.** `upstream #1396` and
  `#3561` were both refused because they destroyed `git blame`. Run the formatters, but let
  them touch only the lines your change actually touches.
* **No dead code.** No commented-out experiments, no unused imports, no debug prints.
* **Every commit must stand on its own.** This is where we differ from upstream: upstream
  squashes on merge, we merge branches with merge commits, so your commit history is
  permanent. Write one commit per coherent step, make each of them green, and squash
  fixups into the commit they belong to before you push. Messages follow
  [the conventional commit format](https://docs.octoprint.org/en/dev/development/commits.html)
  (`fix(files): …`, `feat: …`, with a body and a `Closes #1234` reference where it applies).

### Writing the change

* **Fix the root cause, not the symptom.** `upstream #4029` made an ETag comparison "work"
  around a malformed header; the maintainer fixed the header instead and closed the PR.
  `upstream #5294` worked around a wrong upload path and lost subfolders doing so. If your
  fix needs a workaround to hold, you have probably found the wrong layer.
* **No vendor special-casing in core.** A single printer vendor breaking a standard is not
  a reason to add `if`/`else` branches for that vendor — rewrite the firmware response in a
  plugin through the existing hooks instead.
* **Wire the change through completely.** A new option that only the backend honours, a
  renamed logger that settings still reference, a new endpoint no client calls: all of
  these came up in review. `upstream #4229` was told it "would then also need a switch to
  `io.open`" everywhere else too.
* **Ship the migration.** Anything that changes settings, profiles or stored UI state needs
  a migration for existing installations, plus a test for it. `upstream #5492` was replaced
  by a version that added the missing migration step and kept the old behaviour
  backwards compatible.
* **Never break the plugin API, the REST API or the event names.** The OctoPrint plugin API
  is a hard compatibility contract here — a plugin written against OctoPrint has to run
  unmodified on this fork, so additions are welcome and removals, renames and tightened
  signatures are not. Touching `src/octoprint/plugin/`, hooks, events, permissions or the
  JS client means running the compatibility suite and extending
  `tests/plugin/_plugin_api_snapshot.json` additively:

  ```bash
  pytest tests/plugin/test_api_compatibility.py
  python tests/plugin/test_api_compatibility.py --update   # additive only
  ```

  The same goes for API payload shapes: `upstream #4079` and `#3246` were declined because
  they would have changed what existing clients and plugins already rely on.
* **Reuse what the core already provides.** Import core constants rather than repeating
  their values, and put shared logic in one place instead of in two modified copies —
  both were explicit review comments on `upstream #4372` and `#4478`.
* **Prefer the simpler design, and say why.** `upstream #4513` proposed a list of filters;
  the review asked for one regex instead, because it is cheaper to compile and match and
  easier to reason about. Fewer moving parts wins.
* **Justify new dependencies.** A new runtime or build dependency needs a reason and a
  stable target — `upstream #4870` was closed because the relevant spec was still a draft,
  `upstream #494` because the dependency wasn't cross-platform.

### Testing

* **Run the gate and keep it green:**

  ```bash
  task test-unit                      # pytest, includes doctests
  task pre-commit                     # prek over all files: ruff, prettier, djlint, ...
  task test-qunit                     # JS unit tests, when you touched the frontend
  task test-e2e                       # Playwright, for UI behaviour
  ```

  Note that every rewriting hook (`ruff --fix`, `ruff-format`, `prettier`, `djlint`,
  `pyupgrade`, `trailing-whitespace`, `end-of-file-fixer`) exits non-zero when it changes a
  file, even when the change is purely cosmetic. A green run therefore means the formatting
  is already committed, not that it looked fine before. `upstream #4148` and `#4425` were
  both told to run it before asking for a review.
* **Test the path you don't normally use.** If you only tested against your printer, test
  against the virtual printer, and vice versa. Your development setup is not the only setup.
* **Add tests for new logic, and specifically for migrations and edge cases.** A pull
  request with tests gets reviewed faster and survives refactorings; a bug fix without a
  regression test tends to come back.
* **State how you tested it,** including what you could not test and why. "Works for me" is
  not a test report.
* **Green CI is a precondition, not a step.** Watch the checks, fix them, then ask for a
  review.

### Generated files and docs

* **Edit the sources, never the generated output.** Stylesheets are authored in `.less`
  (`task update-assets` compiles them), translations are authored in `translations/` and
  bundled into `src/octoprint/translations/` (`task babel-refresh`, `babel-compile`,
  `babel-bundle`), and vendored code is not to be touched by hand. `upstream #5244` changed
  only the generated `.po` template and therefore changed nothing the user would see;
  `upstream #4600` ran `pyupgrade` over files whose headers explicitly exclude it.
* **Change the string, not the catalogue.** New or reworded UI text goes into the
  template or JavaScript as `_("…")` / `gettext`, then through the babel tasks. Translation
  source files are regenerated on release.
* **Document behaviour changes where the documentation lives:** `docs/`, the field
  docstrings in `src/octoprint/schema/config/` for new configuration options, and
  `docs/plugins/hooks.rst` for anything a plugin author can hook into.
* **Label DecaPrint-exclusive API.** Every documented API feature that DecaPrint adds and
  OctoPrint does not have carries the bold label **DecaPrint exclusive**; where exactly it
  goes is described in
  [`docs/development/documentation.rst`](docs/development/documentation.rst).
* **Don't send typo-only pull requests.** `codespell`, `prettier` and `djlint` already run
  over the repository, and `upstream #4603` and `#4608` were closed because of exactly that.
  If a tool is missing a case, improve the tool's configuration instead.
* **Add yourself to [AUTHORS](./AUTHORS.md).**

### The pull request description

* **Fill in the [template](.github/PULL_REQUEST_TEMPLATE.md), every section.** What it does
  and why it is necessary, how it was tested and how a reviewer can test it, background,
  the tickets it closes, screenshots for anything visible. `upstream #5391` was closed
  partly for leaving it empty.
* **Say what you deliberately left out.** Known limitations and out-of-scope follow-ups read
  as confidence. Silence about a gap reads as an oversight, and reviewers will assume the
  worst.
* **Screenshots for anything a user can see,** including the empty, error and long-content
  cases. `upstream #1741` was a layout change whose alignment problems were visible in the
  first screenshot.
* **Security fixes do not go into a public pull request.** Report them privately per
  [SECURITY.md](SECURITY.md); `upstream #5169` was closed for publishing one.

### After you open it

* **Answer the review.** Every one of `upstream #3561`, `#2258`, `#2257`, `#1868` and
  `#4517` was closed on silence, not on technical merit. If you need time, say so; if you
  need help, ask for it — `upstream #4383` explicitly asked "do you need assistance?" and
  got no answer. Don't let a pull request go quiet.
* **Take scope changes to an issue.** A pull request thread is for the change that is in
  it. When the design starts moving, open an issue and discuss it there, then come back
  with the agreed change.
* **Expect the change to be rewritten, and don't take it personally.** Several upstream
  ideas were accepted while the patch was not, and the author was credited for the idea.
  That is a success for the project.
* **Keep the branch current** by rebasing on `dev`. Stale branches accumulate conflicts and
  eventually get closed along with the rest.

### Compilation pull requests

A compilation pull request combines several smaller pull requests into one integration pull
request against `dev`. Each constituent must already be reviewed and approved on its own; the
compilation pull request is not a substitute for reviewing them. Name its branch
`compilation/...` (or `compile/...`, `chore/merge-prs-...`, or open it with the `compilation`
label): CI recognizes it and runs the full mainline test matrix (unit, E2E, HTTP/API and installation
tests on Python 3.11-3.15, every native wheel platform, and performance smoke) instead of the
reduced pull-request matrix. Merge each constituent with its own merge commit, list them in the
description with any conflict resolutions, wait for the full matrix to pass, and merge the
compilation pull request with a merge commit. The complete procedure is in
[`docs/development/agent-workflows.md`](docs/development/agent-workflows.md#compilation-pull-requests).

## How is OctoPrint versioned?

See [the corresponding chapter in the documentation](https://docs.octoprint.org/en/dev/development/versioning.html).

## What do the branches mean?

See [the corresponding chapter in the documentation](https://docs.octoprint.org/en/dev/development/branches.html).

## How should I format my commit messages?

See [the corresponding chapter in the documentation](https://docs.octoprint.org/en/dev/development/commits.html)

## On AI use

**This fork has no restrictions on AI use.** OctoPrint upstream does not accept pull
requests that are predominantly AI-generated; that is their policy and it does not apply
here. Much of this code base is written together with AI agents, and contributions produced
the same way are welcome — including generated code, generated documentation, and a
generated pull request description.

What we ask instead is that you stay accountable for what you submit:

* **Be able to explain it.** However it was produced, you are the author of the pull
  request. If a reviewer asks why a line looks the way it does, "the model wrote it" is not
  an answer — read the file, understand it, then reply.
* **Review the output before you submit it.** Everything the models are good at is also
  what review punishes: unrequested scope, invented APIs, vendor special-casing for one
  user's printer, dead code and an over-long diff. Those are the failure modes in
  ["Writing the change"](#writing-the-change) above, and they are the reason a generated
  diff gets closed. Read it as if someone else had written it.
* **Test it yourself.** CI and the unit tests tell you whether the code runs; they don't
  tell you whether the change is right. Exercise the feature the way a user would.
* **Tell us what you used, if you feel like it.** Naming the tool and what it did — "agent
  wrote the serializer and the tests, I reviewed them and fixed the migration" — helps a
  reviewer calibrate and usually speeds the review up. It is a courtesy, not a
  requirement, and using AI will never be a reason to close a pull request here.
* **Keep a human in the thread.** Pasted model output in a review discussion tends to cost
  more time than it saves. Answer where you can, in your own words, and hand over to the
  assistant only for things it does better, like summarising a long diff.

---

*Last changed on December 7th 2026.*

[^1]: If you are wondering why, the problem is that anything that you add to your PR's branch will also become part of your PR, so if you create a PR from your version of `dev` chances are high you'll add changes to the PR that do not belong to the PR.
