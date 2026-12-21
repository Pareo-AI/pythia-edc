# Third-party material in pythia-edc

pythia-edc is MIT licensed and its source was written for this project. This
file records what came from elsewhere and what that requires.

## Dependencies

None. The package imports only the Python standard library and calls the `openssl`
command line for Ed25519 verification (a system tool, not a package). The tests and
demo sign with the same `openssl`. `pytest`, `ruff` and `mypy` are run through `uv`
on demand and are not project dependencies.

## Vocabularies and protocol identifiers

The SDK speaks the Eclipse Dataspace Components management API and the Dataspace
Protocol, so it carries their identifiers: `https://w3id.org/edc/v0.0.1/ns/*`
and `https://w3id.org/dspace/2024/1/*`, plus the JSON member names those
specifications define.

These are the names of things in a published protocol. Using them is what
interoperating means, and it is what specifications are written for. No source
from [eclipse-edc](https://github.com/eclipse-edc) (Apache-2.0) is copied into
this repository. Eclipse, EDC and Gaia-X are trademarks of their respective
holders, used to say which protocol this speaks.

## Demo fixtures

`scripts/demo/` builds a local dataspace from fixtures written for this
repository. Issuer keys are generated from fixed seeds in that code so the demo
is reproducible. They are throwaway test keys and secure nothing.

## Assets

`assets/` holds the Pareo and pythia marks, made for this project.

## Reviewed and cleared

Nothing yet. Findings from `scripts/provenance-check.py` that turn out to be
convergent output rather than copying belong here, with the date and the
reasoning.
