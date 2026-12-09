# Nightly builds

`.github/workflows/nightly-build.yml` builds the head of `dev` once a day and
publishes it as the [`nightly` pre-release](https://github.com/nicholasgower/DecaPrint/releases/tag/nightly).
It runs at 03:23 UTC and can also be started by hand; a manual run still builds
`dev`, not the branch the workflow file was dispatched from.

The workflow uses the same `OctoPrint/actions/build-dist` step as `build.yml` and
the same native wheel workflow, so the release has the same assets as a regular
release, named after the version `_version.py` derives from the checkout
(`2.1.0.devNN+g<short>` on `dev`):

- `octoprint-<version>-py3-none-any.whl`, the universal wheel (Python backend);
- `octoprint-<version>-cp311-abi3-<platform>.whl`, eight native wheels: manylinux
  x86-64, ARM64 and ARMv7, musllinux x86-64 and ARM64, and Windows x86-64, x86 and
  ARM64;
- `octoprint-<version>.tar.gz`, the sdist;
- `octoprint-<version>.source.tar.gz`, a `git archive` of the built commit;
- `sha512sums.txt`, SHA-512 sums of every asset above. The publish job verifies the
  build's own sums first, then extends the file over the platform wheels, so every
  asset can be checked after download.

Only the assets of the latest run are kept. The `nightly` tag is force-updated
to the built commit each night, so the release's source links match its
artifacts. It is not a version tag: `_version.py` only considers tags that
start with a digit (or `v` and a digit), so the presence of `nightly` does not
change the version a checkout derives.

An installation can follow this release through the bundled Software Update
plugin. Set `plugins.softwareupdate.checks.octoprint.source: nightly` in
`config.yaml`; the new `github_nightly` check reads the version from the wheel
assets, installs the best wheel for the running platform, and reports the
release page as release notes. The default comparison is `unequal`, so
selecting the channel installs the current nightly even when `dev` has already
moved past its commit. Because only the latest assets survive, force a check
before updating if the nightly has just rotated.

The workflow does not repeat the test matrix: every push to `dev` already runs
the full Build matrix, and the nightly only proves that the current head can
still be packaged, including every native wheel. A nightly is therefore a
pre-release and can be broken. Do not use it as a
supported release; published releases are built by `build.yml` from a release
tag.
