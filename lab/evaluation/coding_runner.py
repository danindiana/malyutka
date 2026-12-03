"""Independent fail-closed bubblewrap runner for the MALA-02 non-pilot coding suite.

Mirrors frozen MALA-01's security guarantees (read-only bwrap verification,
--unshare-net, python3 -I, separate state/home/workspace dirs outside repo,
strict operational_pass = evaluable & functional_pass & session_status=='answered'
& unresolved==0) while remaining strictly additive outside frozen lab/mala01/.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import time
from typing import Any

from evaluation.coding_suite import CodingTask, build_split, write_oracle_script_payload


_VERIFY_PY = r"""
import json, sys
sys.path.insert(0, '/workspace')
payload = json.loads(sys.stdin.read())
cases = payload['cases']
try:
    import solution
    fn = solution.solve
except Exception as e:
    print(json.dumps({'functional_pass': False, 'passed': 0, 'total': len(cases), 'import_error': repr(e)}))
    raise SystemExit(0)

passed = 0
failed = []
for idx, c in enumerate(cases):
    try:
        got = fn(*c['args'])
        if got == c['expected'] and type(got) is type(c['expected']):
            passed += 1
        else:
            failed.append({'index': idx, 'expected': repr(c['expected'])[:80], 'got': repr(got)[:80]})
    except Exception as e:
        failed.append({'index': idx, 'error': repr(e)[:120]})

print(json.dumps({
    'functional_pass': passed == len(cases),
    'passed': passed,
    'total': len(cases),
    'failed': failed[:5],
}))
"""


def verify_workspace_bwrap(
    workspace: pathlib.Path,
    task: CodingTask,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Independently verify solution.py inside a read-only network-unshared bwrap sandbox."""
    t0 = time.monotonic()
    cmd = [
        "bwrap",
        "--die-with-parent",
        "--unshare-net",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
        "--ro-bind", "/bin", "/bin",
        "--ro-bind", str(workspace.resolve()), "/workspace",
        "--tmpfs", "/tmp",
        "--proc", "/proc",
        "--dev", "/dev",
        "--chdir", "/workspace",
    ]
    if pathlib.Path("/lib64").exists():
        cmd[cmd.index("--ro-bind"):cmd.index("--ro-bind")] = ["--ro-bind", "/lib64", "/lib64"]
    cmd.extend(["/usr/bin/python3", "-I", "-c", _VERIFY_PY])
    try:
        proc = subprocess.run(
            cmd,
            input=write_oracle_script_payload(task),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        sec = time.monotonic() - t0
        if proc.returncode != 0 or not proc.stdout.strip():
            return {
                "functional_pass": False,
                "passed": 0,
                "total": len(task.oracle_cases),
                "seconds": sec,
                "verifier_error": (proc.stderr or proc.stdout or f"rc={proc.returncode}")[-300:],
            }
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        out["seconds"] = sec
        return out
    except subprocess.TimeoutExpired:
        return {
            "functional_pass": False,
            "passed": 0,
            "total": len(task.oracle_cases),
            "seconds": time.monotonic() - t0,
            "timeout": True,
        }


def run_coding_attempt(
    binary: pathlib.Path,
    task: CodingTask,
    out_dir: pathlib.Path,
    base_url: str,
    model: str,
    repeat: int = 0,
    max_steps: int = 16,
    timeout_sec: float = 180.0,
) -> dict[str, Any]:
    """Run a single Malyutka episode on a MALA-02 coding task and verify in bwrap."""
    att_dir = out_dir / f"{task.task_id}-r{repeat:03d}"
    ws = att_dir / "workspace"
    state = att_dir / "state"
    home = att_dir / "home"
    for d in (ws, state, home):
        d.mkdir(parents=True, exist_ok=True)
    for rel, content in task.buggy_files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    (att_dir / "fixture.json").write_text(
        json.dumps(task.public_manifest_entry(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_STATE_HOME": str(state),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
    }
    agent_cmd = [
        str(binary.resolve()),
        "run",
        "--provider:ollama",
        f"--model:{model}",
        f"--base-url:{base_url}",
        "--allow-files",
        "--allow-shell",
        "--approvals:deny",
        "--json",
        f"--max-steps:{max_steps}",
        "--shell-timeout:30",
        "--request-timeout:120",
        "--provider-retries:0",
        "--context-window:32768",
        task.prompt,
    ]
    t0 = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            agent_cmd,
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        rc = proc.returncode
        stdout_txt, stderr_txt = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = -1
        stdout_txt = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr_txt = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    agent_sec = time.monotonic() - t0
    (att_dir / "agent.stdout").write_text(stdout_txt, encoding="utf-8")
    (att_dir / "agent.stderr").write_text(stderr_txt, encoding="utf-8")

    # Export trajectory/1 via Malyutka read-side CLI
    exp_t0 = time.monotonic()
    exp = subprocess.run(
        [str(binary.resolve()), "sessions", "--export:all"],
        cwd=str(ws),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    exp_sec = time.monotonic() - exp_t0
    traj: dict[str, Any] = {}
    if exp.returncode == 0 and exp.stdout.strip():
        try:
            traj = json.loads(exp.stdout.strip().splitlines()[-1])
            (att_dir / "trajectory.json").write_text(json.dumps(traj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except Exception:
            traj = {}

    ver = verify_workspace_bwrap(ws, task)
    stats = traj.get("stats") or {}
    session_status = (traj.get("meta") or {}).get("status", "unknown")
    unresolved = int(stats.get("unresolved", 1 if not traj else 0))

    # Same fail-closed operational semantics as MALA-01 v0.1.0
    evaluable = (not timed_out) and (rc in (0, 4)) and (exp.returncode == 0) and bool(traj) and ("verifier_error" not in ver)
    functional_pass = bool(ver.get("functional_pass"))
    operational_pass = evaluable and functional_pass and (session_status == "answered") and (unresolved == 0)
    if not evaluable:
        status = "infrastructure_error"
    elif operational_pass:
        status = "pass"
    else:
        status = "task_failure"

    result = {
        "task": task.task_id,
        "family": task.family,
        "split": task.split,
        "repeat": repeat,
        "model": model,
        "provider": "ollama",
        "run": traj.get("run", ""),
        "session_status": session_status,
        "evaluable": evaluable,
        "functional_pass": functional_pass,
        "operational_pass": operational_pass,
        "status": status,
        "agent": {"code": rc, "seconds": agent_sec, "timeout": timed_out},
        "export": {"code": exp.returncode, "seconds": exp_sec},
        "verification": ver,
        "trajectory": stats,
    }
    (att_dir / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result
