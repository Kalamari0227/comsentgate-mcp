# CI

`github-actions-tests.yml` is the pytest matrix (Python 3.10 and 3.12 on `ubuntu-latest`).

It is parked here instead of `.github/workflows/tests.yml` because the automation account that
pushed this repository has `contents` write access but not the `workflows` scope, which GitHub
requires for any change under `.github/workflows/`. The file itself is unchanged and ready to run.

To enable it, either

- add it through the GitHub web UI (Add file → Create new file →
  `.github/workflows/tests.yml`, paste the contents), or
- move it there from a machine with the `workflow` scope:
  `mkdir -p .github/workflows && git mv ci/github-actions-tests.yml .github/workflows/tests.yml`

The same tests run locally with `python -m pytest -q`.
