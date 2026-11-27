"""Experiment executor (design v0.2 §5.3.4, §9): one-shot rootless containers by default — only the
experiment folder mounted (read-write) and the data folder (read-only), no network at run time, CPU,
memory and process limits, a hard timeout — with a restricted local fallback for tier-A CPU work when no
container runtime exists. Secrets never reach the child: the environment is rebuilt from an allow-list.

    RC_EXP_EXECUTOR = auto (default) | podman | docker | local
    RC_EXP_IMAGE    = default image (python:3.11-slim)"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import shlex
import subprocess
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..resilience import INPUT, RESOURCE, RCError

SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.I)
PASS_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "PYTHONHASHSEED", "CUDA_VISIBLE_DEVICES", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
            "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
DEFAULT_IMAGE = "python:3.11-slim"


@dataclass
class ExecResult:
    exit_code: Optional[int]
    stdout: Path
    stderr: Path
    ms: int
    timed_out: bool = False
    runtime: str = "local"
    cmd: str = ""
    killed: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.killed

    def tail(self, n: int = 2000) -> str:
        try:
            out = self.stderr.read_text(encoding="utf-8", errors="replace")[-n:]
            return out or self.stdout.read_text(encoding="utf-8", errors="replace")[-n:]
        except OSError:
            return ""


@dataclass
class Limits:
    timeout_s: float = 600.0
    cpus: float = 2.0
    memory: str = "4g"
    pids: int = 512
    network: bool = False


@dataclass
class Executor:
    runtime: str = "local"           # podman | docker | local
    image: str = DEFAULT_IMAGE
    extra_env: dict[str, str] = field(default_factory=dict)

    @classmethod
    def detect(cls, prefer: str = "", image: str = "") -> "Executor":
        want = (prefer or os.environ.get("RC_EXP_EXECUTOR") or "auto").lower()
        img = image or os.environ.get("RC_EXP_IMAGE") or DEFAULT_IMAGE
        if want in ("podman", "docker"):
            if not shutil.which(want):
                raise RCError(RESOURCE, "%s is not installed" % want, field_name="RC_EXP_EXECUTOR")
            return cls(want, img)
        if want == "auto":
            for rt in ("podman", "docker"):
                # The CLI can exist while its daemon does not answer; recording such a runtime
                # yields exit-127 runs and a blocked stage. Only an answering daemon is chosen.
                if shutil.which(rt) and cls._daemon_answers(rt):
                    return cls(rt, img)
        return cls("local", img)

    @staticmethod
    def _daemon_answers(runtime: str) -> bool:
        """Whether the container daemon behind this CLI responds, within a short bound."""
        try:
            probe = subprocess.run([runtime, "info", "--format", "{{.ServerVersion}}"],
                                   capture_output=True, timeout=5)
            return probe.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def describe(self) -> dict:
        return {"runtime": self.runtime, "image": self.image if self.runtime != "local" else "",
                "isolation": "container: no network, limited cpu/memory/pids" if self.runtime != "local" else "local subprocess (restricted fallback, tier A only)"}

    def child_env(self, workdir: Path, out_dir: Optional[Path] = None) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k in PASS_ENV and not SECRET.search(k)}
        env.update({k: v for k, v in self.extra_env.items() if not SECRET.search(k)})
        env.setdefault("PYTHONHASHSEED", "0")
        env["RC_EXP_DIR"] = str(workdir) if self.runtime == "local" else "/work"
        if out_dir is not None:  # where the run may write metrics.json and artifacts
            try:
                env["RC_RUN_DIR"] = str(out_dir) if self.runtime == "local" else "/work/" + out_dir.relative_to(workdir).as_posix()
            except ValueError:
                pass
        return env

    def command(self, cmd: str, workdir: Path, data: Optional[Path], limits: Limits, out_dir: Optional[Path] = None,
                readonly: Optional[list[Path]] = None) -> list[str]:
        if self.runtime == "local":
            if os.name == "nt":
                parts = shlex.split(cmd, posix=False)
                if parts:
                    executable = parts[0].strip('"')
                    if os.path.exists(executable) or shutil.which(executable):
                        return [part[1:-1] if part.startswith('"') and part.endswith('"') else part for part in parts]
                raise RCError(INPUT, "Windows local experiments require an executable and arguments; put shell logic in a script", field_name="command")
            return ["/bin/sh", "-c", cmd]
        args = [self.runtime, "run", "--rm", "-i", "-w", "/work", "-v", "%s:/work:rw" % workdir,
                "--cpus", str(limits.cpus), "--memory", limits.memory, "--pids-limit", str(limits.pids)]
        for ro in readonly or []:   # e.g. the locked evaluation code: mounted read-only over the writable work folder
            try:
                args += ["-v", "%s:/work/%s:ro" % (ro, ro.relative_to(workdir))]
            except ValueError:
                continue
        if not limits.network:
            args += ["--network", "none"]
        if data is not None:
            args += ["-v", "%s:/data:ro" % data]
        if self.runtime == "podman":
            args += ["--userns", "keep-id"]
        for k, v in self.child_env(workdir, out_dir).items():
            if k not in ("PATH", "HOME"):
                args += ["-e", "%s=%s" % (k, v)]
        return args + [self.image, "/bin/sh", "-c", cmd]

    async def run(self, cmd: str, workdir: Path, out_dir: Path, *, data: Optional[Path] = None, limits: Optional[Limits] = None,
                  compute_tier: str = "A", cancel: Optional[asyncio.Event] = None, readonly: Optional[list[Path]] = None) -> ExecResult:
        limits = limits or Limits()
        if not cmd.strip():
            raise RCError(INPUT, "empty command", field_name="command")
        if self.runtime == "local" and compute_tier not in ("A", "B"):
            raise RCError(RESOURCE, "no container runtime: only tier A/B CPU experiments may run locally (tier %s)" % compute_tier,
                          field_name="compute_tier")
        out_dir.mkdir(parents=True, exist_ok=True)
        so, se = out_dir / "stdout.log", out_dir / "stderr.log"
        argv = self.command(cmd, workdir, data, limits, out_dir, readonly=readonly)
        t0 = time.time()
        with so.open("wb") as fo, se.open("wb") as fe:
            proc = await asyncio.create_subprocess_exec(*argv, cwd=str(workdir), stdout=fo, stderr=fe, stdin=asyncio.subprocess.DEVNULL,
                                                        env=self.child_env(workdir, out_dir) if self.runtime == "local" else None,
                                                         start_new_session=os.name != "nt")
            timed_out = killed = False
            waiter = asyncio.ensure_future(proc.wait())
            stopper = asyncio.ensure_future(cancel.wait()) if cancel is not None else None
            done, _ = await asyncio.wait([w for w in (waiter, stopper) if w is not None], timeout=limits.timeout_s,
                                         return_when=asyncio.FIRST_COMPLETED)
            if waiter not in done:
                timed_out = stopper is None or stopper not in done
                killed = not timed_out
                try:
                    if os.name == "nt":
                        killer = await asyncio.create_subprocess_exec("taskkill", "/PID", str(proc.pid), "/T", "/F",
                                                                     stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                        await killer.wait()
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
                await proc.wait()
            if stopper is not None and not stopper.done():
                stopper.cancel()
        return ExecResult(exit_code=proc.returncode, stdout=so, stderr=se, ms=int((time.time() - t0) * 1000), timed_out=timed_out,
                          runtime=self.runtime, cmd=cmd, killed=killed)
