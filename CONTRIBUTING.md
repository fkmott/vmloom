# Contributing

Thanks for helping. Issues and pull requests are welcome, in English or French.

## Setup and tests

```bash
python -m pip install -e ".[dev]"
python -m pytest -q          # a few minutes; no test touches a real VM
```

## Principles

- Providers **build** commands; a single executor runs, simulates, records or replays them. New hypervisor = one provider class and one registry line.
- A fix that comes from a real machine comes with a test (replaying an anonymized recording whenever possible).
- Nothing hard-coded for a specific lab; no unsigned binary to deploy on third-party PCs.
- Be explicit about what is **verified on real hardware** and what is only **simulated**. No claim of “zero defects”.
- PowerShell and .bat code cannot be run in CI on Linux: say so in the pull request and describe how it was checked.

## Helping verify more hypervisors

Run the collection kit or `vmloom validate --live` on your machines and share the anonymized `envoi` archive — see [`docs/validation.md`](docs/validation.md). Never share a `prive` folder or `correspondance.json`.

## Reporting security issues

See [`SECURITY.md`](SECURITY.md); do not use public issues for vulnerabilities.

## License

By contributing you agree that your contribution is licensed under the Apache License 2.0.
