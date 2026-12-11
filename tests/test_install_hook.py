import subprocess
import sys

from typer.testing import CliRunner

from reviewbench.__main__ import app
from reviewbench.config import ROOT


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    return repo


def test_install_hook_writes_a_pre_commit_hook_that_runs_review_diff(tmp_path):
    repo = _repo(tmp_path)
    result = CliRunner().invoke(app, ["install-hook", str(repo), "--no-review"])
    assert result.exit_code == 0, result.output
    hook = (repo / ".git/hooks/pre-commit").read_text(encoding="utf-8")
    assert hook.startswith("#!/bin/sh\n")
    assert f'PYTHONPATH="{ROOT.as_posix()}"' in hook
    assert f'"{sys.executable.replace(chr(92), "/")}" -m reviewbench review-diff --no-review' in hook


def test_install_hook_refuses_to_overwrite_an_existing_hook(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".git/hooks/pre-commit").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["install-hook", str(repo)])
    assert result.exit_code == 1 and "already has a pre-commit hook" in result.output
    assert "echo mine" in (repo / ".git/hooks/pre-commit").read_text(encoding="utf-8")


def test_install_hook_refuses_a_folder_that_is_not_a_git_repository(tmp_path):
    result = CliRunner().invoke(app, ["install-hook", str(tmp_path)])
    assert result.exit_code == 1 and "not a git repository" in result.output


def test_the_installed_hook_routes_a_staged_function_on_commit(tmp_path):
    repo = _repo(tmp_path)
    assert CliRunner().invoke(app, ["install-hook", str(repo), "--no-review"]).exit_code == 0
    (repo / "gap.py").write_text("def max_gap(xs):\n    return max(xs[i + 1] - xs[i] for i in range(len(xs) - 2))\n",
                                 encoding="utf-8")
    _git(repo, "add", "gap.py")
    commit = _git(repo, "commit", "-m", "add max_gap")
    assert commit.returncode == 0, commit.stderr
    assert "max_gap" in commit.stdout + commit.stderr  # review-diff's table, printed by the hook
