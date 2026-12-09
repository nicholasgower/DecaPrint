# Nightly builds

`.github/workflows/nightly-build.yml` builds the head of `dev` once a day and
publishes it as the [`nightly` pre-release](https://github.com/nicholasgower/DecaPrint/releases/tag/nightly).
It runs at 03:23 UTC and can also be started by hand; a manual run still builds
`dev`, not the branch the workflow file was dispatched from.

The workflow uses the same `OctoPrint/actions/build-dist` step as `build.yml`, so
the release has the same four assets as a regular release, named after the
version `_version.py` derives from the checkout (`2.1.0.devNN+g<short>` on
`dev`):

| Asset | Contents |
| --- | --- |
| `octoprint-<version>-py3-none-any.whl` | wheel |
| `octoprint-<version>.tar.gz` | sdist |
| `octoprint-<version>.source.tar.gz` | `git archive` of the built commit |
| `sha512sums.txt` | SHA-512 sums of the three above |

Only the assets of the latest run are kept. The `nightly` tag is force-updated
to the built commit each night, so the release's source links match its
artifacts.

The workflow does not repeat the test matrix: every push to `dev` already runs
the full Build matrix, and the nightly only proves that the current head can
still be packaged. A nightly is therefore a pre-release and can be broken. Do
not use it as a supported release; published releases are built by `build.yml`
from a release tag.
