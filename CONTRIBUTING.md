# Contributing to Pythia

Thanks for your interest in improving Pythia! Contributions of all kinds are
welcome — bug reports, fixes, docs, and features.

## Development setup

Pythia has no dependencies, not even for development. [uv](https://docs.astral.sh/uv/) runs
the Python and fetches the checking tools on the fly; none of them is a project dependency.

```bash
git clone https://github.com/Pareo-AI/pythia-edc.git
cd pythia-edc
uv sync    # only installs this package, editable
```

## Checks

Before opening a pull request, make sure the standard checks pass:

```bash
uvx ruff@0.17.8 check .       # lint
uvx mypy@2.5.0 src        # type-check
uv run --with pytest==9.2.0 python -m pytest   # tests (no plugins)
```

The local end-to-end demo (requires Docker and an `eclipse-edc/Samples`
checkout) can be exercised with:

```bash
./demo verify
```

## Pull requests

- Keep changes focused; one logical change per PR.
- Add or update tests for behaviour changes.
- Follow the existing code style (enforced by `ruff`).
- Describe the motivation and any user-facing impact in the PR description.

## Reporting issues

Please open issues at https://github.com/Pareo-AI/pythia-edc/issues with steps
to reproduce, expected vs. actual behaviour, and your environment (OS, Python
version).
