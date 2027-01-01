# Contributing

The most useful reports show where an installation, quota handoff or model selection went differently than expected.

- For an installation, routing or handoff issue, include the client and version, preset, the smallest prompt that reproduces it, and the expected and observed result. Use the [workflow feedback template](https://github.com/ahmedkececi/ultimate-orchestration-skills/issues/new?template=workflow-feedback.md).
- For a script bug, broken link or schema validation failure, use the [bug report template](https://github.com/ahmedkececi/ultimate-orchestration-skills/issues/new?template=bug-report.md).
- For a benchmark correction, name the exact model, effort, test edition and date. Link the original result and mention the harness if known. Leave missing measurements unfilled.
- For a new preset or provider integration, include the supported client or runner, setup steps, and a small example that other contributors can reproduce. Explain where it uses existing policy and where it needs a change.

## Local validation

Edit coordinator text in `tools/presets/`. Shared blocks live in `common.md`, with manager differences in the five preset files. A block or field can list the presets it applies to. Run `python3 -B tools/presets/build.py` and include the generated files under `skills/` with your changes. Use `--check` to check for drift. Installation needs no build.

While working, run `python3 -B tests/run_parallel.py --changed` from the repository root. It lists and runs tests affected by changes since the merge base with `origin/main`, including untracked files. Pass a base such as `--changed HEAD` to check just your local edits.

The runner follows Python imports and looks for file names in tests and data file names in scripts. It can miss names built at runtime. If a change cannot be matched, it runs the full suite.

Before opening a pull request, run the full zero-dependency test suite and the offline preview smoke check from the repository root (Python 3.9+):

```sh
python3 -B tests/run_parallel.py
python3 -B skills/uos-benchmarks/scripts/refresh.py \
  --workspace . --input examples/measurements.json --preview > /dev/null
```

The runner finds `test*.py` files with valid Python module names in `tests/` and its subpackages. Each subpackage needs an `__init__.py`.
Pass `-j N` to `tests/run_parallel.py` to set the worker count or `--shard K/N` to run one of N parts, or run a single module with `python3 -B -m unittest tests.<module>`.

Keep examples free of credentials, account identifiers and private source material. Check that any change to user-facing instructions includes matching updates in English and Turkish: [README.md](README.md) with [README.tr.md](README.tr.md), and both sections of the files under `examples/`.
