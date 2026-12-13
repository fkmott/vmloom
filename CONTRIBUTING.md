# Contributing

Thanks for helping. Issues and pull requests are welcome, in English or French.

## Setup and tests

```bash
python -m pip install -e ".[dev]"
python -m pytest -q          # a few minutes; no test touches a real VM
```

## Maintainer release process

1. Update the version in `pyproject.toml` and add release notes to `CHANGELOG.md`.
2. Push the matching `vX.Y.Z` tag, then run **Publish to PyPI** from GitHub Actions with that tag and target `testpypi`.
3. Verify the TestPyPI package and confirm CI is green before publishing the GitHub release from the same tag.
4. Approve the `pypi` environment deployment to publish the release to PyPI.

Publishing uses trusted publishing; no PyPI API token is stored in GitHub.
For a release that predates this workflow, run it again with target `pypi` after the TestPyPI check. Future releases publish from the GitHub release event.

## Principles

- Providers **build** commands; a single executor runs or simulates them. New hypervisor = one provider class and one registry line.
- A behavior fix comes with a focused regression test.
- Nothing hard-coded for a specific lab; no unsigned binary to deploy on third-party PCs.
- Be explicit about what is **verified on real hardware** and what is only **simulated**. No claim of “zero defects”.
- PowerShell and .bat code cannot be run in CI on Linux: say so in the pull request and describe how it was checked.

## Helping verify more hypervisors

Run `vmloom validate --live` on your machines and share the anonymized report if useful — see [`docs/validation.md`](docs/validation.md).

## Reporting security issues

See [`SECURITY.md`](SECURITY.md); do not use public issues for vulnerabilities.

## License

By contributing you agree that your contribution is licensed under the Apache License 2.0.
