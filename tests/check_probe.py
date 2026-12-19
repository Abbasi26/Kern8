"""Exercise the actual Linux probe against a disposable mock CUDA library."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as work:
    subprocess.run([*shlex.split(os.environ.get("CC", "cc")), "-std=c17", "-shared", "-fPIC",
                    str(root / "tests/cuda_mock.c"), "-o", str(Path(work) / "libcuda.so.1")],
                   check=True)
    env = {**os.environ, "LD_LIBRARY_PATH": work}
    env.pop("K8_FAIL_CLEAR", None)
    env.pop("K8_FAIL_MEASURE", None)
    clean = subprocess.run([str(root / "k8probe")], env=env, capture_output=True, text=True)
    assert clean.returncode == 0 and "MOCK" in clean.stdout, clean
    failed = subprocess.run([str(root / "k8probe")],
                            env={**env, "K8_FAIL_MEASURE": "1", "K8_FAIL_CLEAR": "1"},
                            capture_output=True, text=True)
    assert failed.returncode == 2 and not failed.stdout, failed
    assert "mock release called" in failed.stderr, failed
    assert "cuMemGetInfo_v2: CUDA error 19" in failed.stderr, failed
    assert "Cannot clear CUDA context: CUDA error 17" in failed.stderr, failed
print("Probe reports measurement/cleanup failures and releases retained context")
