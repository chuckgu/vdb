# VDB research archive

The [product](../README.md) is the Rust engine and CLI. This directory holds the experiments that informed it. The production executable does not depend on these scripts or the Python runtime.

| Area | Contents |
| --- | --- |
| [Rust benchmarks](benchmarks/README.md) | Test harnesses, environment details, reports and raw measurements |
| [Per-key proof retention](benchmarks/KEYS.md) | Four access phases over one million business rows per domain |
| [Python pilot](pilot/README.md) | Earlier designs, reference interpreter, simulations and historical test suite |

The Python interpreter is also a differential test oracle for the five shared [models](../examples/domains). Features in historical experiments may have no Rust equivalent. See [the current CLI](../docs/cli.md) for supported commands.

## Run the archived Python suite

From the repository root, use Python 3.12 and a local environment. Some historical concurrency experiments also require a C++ compiler.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r research/pilot/requirements.txt
(cd research/pilot && ../../.venv/bin/python -B -m unittest discover -s tests)
```

Run the historical scripts from `research/pilot`. The shared VDL models are under `../../examples/domains`. The Rust benchmarks have their own [reproduction instructions](benchmarks/README.md).
