"""Verify ENV-01 parent and real bare-python child origins before pytest."""

from __future__ import annotations

import json
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

import yaml

from pipeline._import_origin import verify


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    modules = ("wordpipe.chronicle", "pipeline", "tools")
    verify("source", root, modules=modules)
    expected_libraries = {Path(sysconfig.get_path(kind)).resolve() for kind in ("purelib", "platlib")}
    if not any(Path(yaml.__file__).resolve().is_relative_to(path) for path in expected_libraries):
        raise SystemExit("ENV-01 parent YAML is outside the installed library roots")
    if yaml.__version__ != "6.0.4":
        raise SystemExit("ENV-01 parent YAML does not match the lock")

    child_probe = (
        "import json,sys,wordpipe,yaml; from pathlib import Path; "
        "print(json.dumps([str(Path(sys.executable).resolve()),str(Path(sys.prefix).resolve()),"
        "str(Path(wordpipe.__file__).resolve()),str(Path(yaml.__file__).resolve()),yaml.__version__]))"
    )
    expected = [
        str(Path(sys.executable).resolve()),
        str(Path(sys.prefix).resolve()),
        str((root / "wordpipe/__init__.py").resolve()),
        str(Path(yaml.__file__).resolve()),
        yaml.__version__,
    ]
    with tempfile.TemporaryDirectory(prefix="whs-env01-origin-") as unrelated:
        for cwd in (root, Path(unrelated)):
            output = subprocess.check_output(
                ["python", "-c", child_probe], cwd=cwd, text=True, timeout=20,
            )
            if json.loads(output) != expected:
                raise SystemExit(f"ENV-01 bare-python child differs from the locked parent at {cwd.name}")

    subprocess.run(
        ["python", "-c", "from pathlib import Path; from pipeline._import_origin import verify; "
         "verify('source', Path.cwd(), modules=('wordpipe.chronicle', 'pipeline', 'tools'))"],
        cwd=root, check=True, timeout=20,
    )
    for wrapper in ("ingest", "merge", "categorize", "verify_ingest"):
        subprocess.run(
            ["python", str(root / "tools/pipeline-chronicle" / f"{wrapper}.py"), "--help"],
            cwd=root, check=True, capture_output=True, timeout=20,
        )
    print("ENV-01 origin preflight passed for checkout, unrelated cwd and four CLI wrappers")


if __name__ == "__main__":
    main()
