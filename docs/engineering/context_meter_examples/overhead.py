"""Time five fresh synthetic stores. Run from the repository root."""
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

example = Path(__file__).resolve().parent
cli = example.parents[2] / "tools" / "context_meter.py"
samples = {}
for _ in range(5):
    with TemporaryDirectory() as store:
        base = [str(cli), "--store", store]
        commands = {
            "startup": ["-c", "pass"],
            "inventory": base + ["inventory", str(example / "guidance.txt")],
            "record": base + ["record", str(example / "receipt.json")],
            "report": base + ["report"],
        }
        for name, args in commands.items():
            start = perf_counter()
            subprocess.run([sys.executable, *args], stdout=subprocess.DEVNULL, check=True)
            samples.setdefault(name, []).append(round((perf_counter()-start)*1000, 2))
print(platform.system(), platform.python_version())
for name, values in samples.items():
    print(name, "ms", values, "median", statistics.median(values))
