# ENV-01 dependency policy

The priority profile uses the hash-pinned wheels in [the ENV-01 locks](../../.github/locks/env01/). It covers CPython x64 on Windows 3.10 and 3.11, and Linux 3.11 on a manylinux-compatible host. Each profile includes Chronicle, DOCX, test, and their transitive dependencies. The editable-build backend is separately locked. The Linux artifact build also has a separate build-tool lock. Python 3.12–3.14 and optional AI dependencies are outside this profile.

## Install and verify

Start from a clean checkout and a clean interpreter environment. Hosted qualification uses the interpreter selected by setup-python on each disposable runner. This avoids rewriting child launches and lets bare `python` use the same interpreter as the pytest parent. For local use, an activated isolated environment must pass the same child-origin check. If bare child resolution fails, use a different isolated interpreter environment rather than bypassing the origin checks.

From the checkout root, choose one of `win310`, `win311`, or `linux311` for the lock filename below. Clear inherited `PYTHONPATH` before installing and testing.

```text
python -m pip install --only-binary=:all: --require-hashes -r .github/locks/env01/<target>-requirements.txt -r .github/locks/env01/editable-build-backend.txt
python -m pip install --no-index --no-deps --no-build-isolation -e .
python -m pip check
python -m tools.check_env01_origins
python -m pytest "@.github/locks/env01/priority-tests.txt" -q --wordpipe-origin=source
```

The origin preflight checks the parent and bare-python child interpreter, WHS checkout, YAML, and four CLI help paths. The paired wheel replay uses the same dependency lock and a separate installed-wheel environment. On Windows, the ordinary hosted suite reports the skip reason for the collected direct-chain native Ctrl+C case when native admission is absent. Its qualification is mandatory and remains on HOLD. Linux retains its existing test selection.

## Update or roll back

Update only after documenting the authorized scope and platform wheel hashes. Keep runtime, test, and build-lock changes reviewable. The published Chronicle and full extras bound dateutil below 4, while the priority locks select 3.0.0 exactly.

Roll back by selecting the previously accepted source revision and its matching locks, then rebuilding a fresh isolated environment. Do not reuse an environment containing newer wheels or combine old locks with a different checkout. Recheck package origins and the authorized test inventory before treating the restored environment as qualified.
