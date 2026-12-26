"""scripts/push_nse_state.sh: a push that hangs is stopped, and the next run delivers the same state."""

import os
import shutil
import subprocess
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/push_nse_state.sh"


def test_hung_push_is_stopped_and_the_next_run_delivers(tmp_path):
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    env = {**os.environ, "PUSH_LIMIT": "2", "GIT_CONFIG_GLOBAL": os.devnull,
           **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"))}}

    def git(*args):
        return subprocess.run(["git", "-C", repo, *args], env=env, check=True, capture_output=True, text=True).stdout

    def push():
        return subprocess.run(["sh", repo / "scripts/push_nse_state.sh"], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode

    subprocess.run(["git", "init", "-q", "--bare", remote], env=env, check=True)
    subprocess.run(["git", "init", "-q", repo], env=env, check=True)
    git("remote", "add", "origin", str(remote))
    git("commit", "-q", "--allow-empty", "-m", "start")
    git("push", "-q", "origin", "HEAD:nse-state")
    (repo / "scripts").mkdir()
    shutil.copy(SCRIPT, repo / "scripts")
    report = repo / "runs/momentum-trial/report.md"
    report.parent.mkdir(parents=True)
    report.write_text("tonight\n")
    hook = repo / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexec sleep 30\n")
    hook.chmod(0o755)

    start = time.monotonic()
    assert push() != 0
    assert time.monotonic() - start < 20
    assert len(git("worktree", "list").splitlines()) == 1   # the temporary checkout is gone

    hook.unlink()
    assert push() == 0
    git("fetch", "-q", "origin", "nse-state")
    assert git("show", "FETCH_HEAD:runs/momentum-trial/report.md") == "tonight\n"
