"""Optional whole-device NVIDIA observations. Unknown values stay unknown."""
import math
import os
from pathlib import Path
import subprocess
import time


def parse_sample(line):
    fields = line.strip().split(",")
    if len(fields) != 4:
        raise ValueError("invalid GPU response")
    total, used, free = map(int, fields[:3])
    if not 0 < total or not 0 <= free <= total or not 0 <= used <= total:
        raise ValueError("invalid memory reading")
    try:
        watts = float(fields[3])
        if not math.isfinite(watts) or watts < 0:
            watts = None
    except ValueError:
        watts = None
    return dict(total_mib=total, used_mib=used, free_mib=free, watts=watts)


class Monitor:
    def __init__(self, index, reserve):
        self.index, self.reserve = index, reserve
        self.last = None
        self.peak = 0
        self.last_at = 0
        self.joules = 0.0
        self.seconds = 0.0
        self.samples = 0
        if os.name == "nt":
            self.exe = Path(os.environ["SystemRoot"]) / "System32/nvidia-smi.exe"
        else:
            self.exe = Path("/usr/bin/nvidia-smi")

    def read(self):
        env = {k:v for k,v in os.environ.items() if k.upper()!="KERN8_TOKEN"}
        try:
            out = subprocess.check_output([str(self.exe),"-i",str(self.index),
                 "--query-gpu=memory.total,memory.used,memory.free,power.draw",
                 "--format=csv,noheader,nounits"],env=env,stderr=subprocess.DEVNULL,
                 text=True,timeout=2,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            return parse_sample(out)
        except (OSError,ValueError,subprocess.SubprocessError):
            return None

    def update(self, sample, now):
        dt = now-self.last_at
        if sample:
            self.peak = max(self.peak,sample["used_mib"])
            self.samples += 1
            if (self.last and 0 < dt < 5 and self.last["watts"] is not None
                    and sample["watts"] is not None):
                self.joules += (self.last["watts"]+sample["watts"])*dt/2
                self.seconds += dt
        self.last, self.last_at = sample, now

    def view(self):
        ok = bool(self.last and time.monotonic()-self.last_at < 5)
        return dict(index=self.index, available=ok, reserve_mib=self.reserve,
                    pressure=ok and self.last["free_mib"]<self.reserve,
                    peak_used_mib=self.peak if self.samples else None, samples=self.samples,
                    joules=round(self.joules,2) if self.seconds else None,
                    energy_seconds=round(self.seconds,2), **(self.last if ok else {}))
