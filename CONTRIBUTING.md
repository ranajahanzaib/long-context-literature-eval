# Contributing

Contributions that improve the software, data provenance, benchmark methodology, or documentation are welcome. For substantial changes, open an issue first to discuss scope and research implications.

## Development setup

Install the toolchains listed in the [README](README.md), then run:

```bash
make setup
make test
make lint
```

Use `make build` to verify production builds. Do not commit downloaded corpus files, generated outputs, credentials, or machine-specific configuration. Keep source text, annotations, and derived-data provenance explicit; consult the [dataset card](docs/dataset-card.md) before adding data.

## Pull requests

Describe the problem and the change, link related issues, and include the checks run. Add or update tests when behavior changes. Update documentation when commands, data handling, or research methods change. Call out data licensing, privacy, security, or benchmark-contamination implications when relevant.

The [Code of Conduct](CODE_OF_CONDUCT.md) applies to all project spaces. Report security concerns using the process in [SECURITY.md](.github/SECURITY.md), not a public issue.
