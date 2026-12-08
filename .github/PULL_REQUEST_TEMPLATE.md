<!--
Thank you for your interest in contributing, it's highly appreciated!

Please make sure you have read the "guidelines for contributing" as
linked just above this form, there's a section on Pull Requests in there
as well which contains important information, including the reasons why
pull requests keep getting turned down.

As a summary, please make sure you have ticked all points on this
checklist:
-->

- [ ] You have read through `CONTRIBUTING.md`
- [ ] Your changes are not possible to do through a plugin and relevant
  to a large audience (ideally all users)
- [ ] If your changes are large or otherwise disruptive: You have
  made sure your changes don't interfere with current development by
  talking it through with the maintainers first
- [ ] Your PR targets the `dev` branch (or `bugfix`/`next` if it is meant
  for one of those; purely documentation, metadata and CI changes may also
  target `main`)
- [ ] Your PR was opened from a custom branch on your repository
  (no PRs from your version of `main`, `bugfix`, `next` or `dev`
  please), e.g. `wip/my_new_feature` or `wip/my_bugfix`
- [ ] Your PR only contains relevant changes: no unrelated files,
  no dead code, no reformatting of lines you didn't otherwise touch
- [ ] You have left "Allow edits by maintainers" enabled
- [ ] If your change touches the plugin API, hooks, events, permissions or
  the JS client: You have extended `tests/plugin/_plugin_api_snapshot.json`
  additively and `tests/plugin/test_api_compatibility.py` passes
- [ ] If your change adds a route, parser, upload, socket, subprocess call,
  outbound request, setting or dependency: it has a row in `docs/security.md`
  (a finding with a fix and a regression test, or a `no findings` row naming
  the surfaces and the sources you consulted)
- [ ] If your change alters settings, printer profiles or stored UI state:
  You have included a migration for existing installations, with a test
- [ ] If your changes include style sheets: You have modified the
  `.less` source files, not the `.css` files (those are generated
  with `lessc`)
- [ ] If your changes include user visible strings: You have changed them
  in the source and run the babel tasks, not just the translation files
- [ ] You have tested your changes (please state how!) - ideally you
  have added unit tests
- [ ] You have run the existing unit tests against your changes and
  nothing broke (`task test-unit`)
- [ ] You have run the included `pre-commit` suite against your changes
  and nothing broke (`task pre-commit`)
- [ ] You have added yourself to the `AUTHORS.md` file :)

<!--
Describe your PR further using the template provided below. The more
details the better!
-->

#### What does this PR do and why is it necessary?

#### How was it tested? How can it be tested by the reviewer?

#### Any background context you want to provide?

#### What are the relevant tickets if any?

#### Screenshots (if appropriate)

#### Further notes

<!--
Anything you deliberately left out of scope, known limitations, or follow-ups
you'd expect in a separate PR - please say so here rather than leave it unsaid.

Be advised that your PR will be checked automatically by CI. Should any of the CI
checks fail, you will be expected to fix them before your PR will be reviewed, so
keep an eye on it!
-->
