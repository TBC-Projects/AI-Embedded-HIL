"""Shared run history: one folder per run, committed to git so the team can share it.

A "run" is one dashboard conversation. Starting one asks for the person's name and
a short description, and creates:

    runs/<name>_<YYYYMMDD-HHMM>_<short-description>/
        run.json            who, when, what, status, model, code version, continued_from
        conversation.jsonl  one line per finished turn: prompt, outcome, answer, activity log
        session.json        the agent's memory (ADK session events), so another
                            computer can continue the conversation
        workspace/          the files the agent writes (each run has its own)
        build/<project>/    copies of kernel.elf, kernel.bin, build.log from each compile
        test/               QEMU UART logs, one file per run_qemu call
        results/            plots and experiment outputs (added by people)

Why this merges without conflicts on any branch: every run has its own folder with
a unique name, there is no shared index file (the run list is read from each
run.json), and only the run's creator ever changes a run. Continuing someone else's
run creates a NEW run folder that points back with continued_from.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNS_ROOT = REPO_ROOT / "runs"

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
MAX_DESCRIPTION_WORDS = 6
MAX_DESCRIPTION_CHARS = 48
MAX_FILE_BYTES = 5 * 1024 * 1024     # a single file larger than this is not pushed
MAX_RUN_BYTES = 20 * 1024 * 1024     # a whole run larger than this is not pushed
SECRET_PATTERN = re.compile(r"(?:AIza|AQ\.)[A-Za-z0-9_.-]{20,}")
GIT_TIMEOUT_S = 120


class RunError(ValueError):
    """A problem the user can fix (bad name, unknown run, refused push)."""


# --- names -------------------------------------------------------------------

def clean_creator(creator: str) -> str:
    """'Adeline Xiao' -> 'adeline-xiao'. Letters, digits and '-' only."""
    name = re.sub(r"[^a-z0-9]+", "-", creator.strip().lower()).strip("-")
    if not NAME_PATTERN.match(name):
        raise RunError("Enter your name (letters, numbers or '-', up to 30 characters).")
    return name


def clean_description(description: str) -> str:
    """'Distributed System!' -> 'distributed-system'. 1 to 6 words."""
    words = re.sub(r"[^a-z0-9]+", " ", description.strip().lower()).split()
    if not words:
        raise RunError("Enter a short description of the run (1 to 6 words).")
    if len(words) > MAX_DESCRIPTION_WORDS:
        raise RunError(f"Keep the description short: at most {MAX_DESCRIPTION_WORDS} words.")
    slug = "-".join(words)
    if len(slug) > MAX_DESCRIPTION_CHARS:
        raise RunError(f"Keep the description short: at most {MAX_DESCRIPTION_CHARS} characters.")
    return slug


def run_name(creator: str, description: str, when: datetime) -> str:
    """name_YYYYMMDD-HHMM_short-description, e.g. adeline_20261130-1405_distributed-system."""
    return f"{clean_creator(creator)}_{when:%Y%m%d-%H%M}_{clean_description(description)}"


def run_dir(name: str, root: Path | None = None) -> Path:
    """The folder of an existing run. Rejects anything that is not a plain run name."""
    root = root or RUNS_ROOT
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name or ""):
        raise RunError("Unknown run.")
    folder = root / name
    if not (folder / "run.json").is_file():
        raise RunError(f"Run {name} was not found. Pull from GitHub if someone else created it.")
    return folder


# --- creating and reading runs -------------------------------------------------

def code_version() -> str:
    """The git commit the code was on when the run started, for reproducibility."""
    try:
        result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
                                capture_output=True, text=True, timeout=10)
        return result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def create_run(creator: str, description: str, *, chat_id: str, model: str,
               continued_from: str | None = None, root: Path | None = None,
               when: datetime | None = None) -> dict:
    """Create the run folder and its run.json. Returns the run.json contents."""
    root = root or RUNS_ROOT
    when = (when or datetime.now()).astimezone()   # local time, with the timezone kept
    base = run_name(creator, description, when)
    name, number = base, 2
    while (root / name).exists():                   # same person, same minute, same description
        name = f"{base}-{number}"
        number += 1
    folder = root / name
    for sub in ("workspace", "build", "test", "results"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (folder / "results" / ".gitkeep").touch()
    info = {
        "run_id": name,
        "creator": clean_creator(creator),
        "description": description.strip(),
        "created_at": when.isoformat(timespec="seconds"),
        "updated_at": when.isoformat(timespec="seconds"),
        "status": "new",
        "turns": 0,
        "model": model,
        "code_version": code_version(),
        "continued_from": continued_from,
        "chat_id": chat_id,
    }
    write_json(folder / "run.json", info)
    return info


def read_run(name: str, root: Path | None = None) -> dict:
    return json.loads((run_dir(name, root) / "run.json").read_text())


def update_run(name: str, root: Path | None = None, **fields) -> dict:
    folder = run_dir(name, root)
    info = json.loads((folder / "run.json").read_text())
    info.update(fields, updated_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    write_json(folder / "run.json", info)
    return info


def list_runs(root: Path | None = None) -> list[dict]:
    """Every run on this computer (yours and pulled ones), newest first."""
    root = root or RUNS_ROOT
    runs = []
    for path in root.glob("*/run.json") if root.is_dir() else []:
        try:
            runs.append(json.loads(path.read_text()))
        except (OSError, json.JSONDecodeError):
            continue          # a half-written or broken run.json should not hide the others
    return sorted(runs, key=lambda run: run.get("created_at", ""), reverse=True)


def read_turns(name: str, root: Path | None = None) -> list[dict]:
    path = run_dir(name, root) / "conversation.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_json(path: Path, data) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)   # never leave a half-written file behind


# --- saving what happens during a run -----------------------------------------

def append_turn(name: str, turn: dict, root: Path | None = None) -> None:
    """Add one finished turn to conversation.jsonl (append-only)."""
    with (run_dir(name, root) / "conversation.jsonl").open("a") as file:
        file.write(json.dumps(turn) + "\n")


def save_session(name: str, events: list[dict], root: Path | None = None) -> None:
    write_json(run_dir(name, root) / "session.json", events)


def load_session(name: str, root: Path | None = None) -> list[dict]:
    path = run_dir(name, root) / "session.json"
    return json.loads(path.read_text()) if path.is_file() else []


def save_build(run_folder: Path, project: Path, workspace: Path) -> None:
    """Copy the latest build outputs of one project into build/<project>/."""
    relative = project.resolve().relative_to(workspace.resolve()).as_posix()
    target = run_folder / "build" / ("workspace" if relative == "." else relative.replace("/", "_"))
    target.mkdir(parents=True, exist_ok=True)
    for file_name in ("kernel.elf", "kernel.bin", "build.log"):
        source = project / file_name
        if source.is_file():
            shutil.copyfile(source, target / file_name)
        elif (target / file_name).exists():
            (target / file_name).unlink()     # a failed build must not leave an old binary


def save_qemu_log(run_folder: Path, text: str) -> Path:
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    path, number = run_folder / "test" / f"qemu_{stamp}.log", 2
    while path.exists():
        path, number = run_folder / "test" / f"qemu_{stamp}-{number}.log", number + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def copy_workspace(source: str, target: str, root: Path | None = None) -> None:
    """Start a continued run from the files of the run it continues."""
    source_dir, target_dir = run_dir(source, root) / "workspace", run_dir(target, root) / "workspace"
    if source_dir.is_dir():
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=True, symlinks=True)


# --- pushing to GitHub ---------------------------------------------------------

def check_pushable(name: str, creator: str, root: Path | None = None) -> Path:
    """Refuse pushes that could leak a key, bloat the repo, or edit someone else's run."""
    folder = run_dir(name, root)
    info = json.loads((folder / "run.json").read_text())
    if clean_creator(creator) != info.get("creator"):
        raise RunError(f"Only {info.get('creator')} can push this run. Use Continue to make your own copy.")
    secrets = {os.environ.get(key, "") for key in ("GOOGLE_API_KEY", "GEMINI_API_KEY")} - {""}
    total = 0
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise RunError(f"{path.relative_to(folder)} is a link; remove it before pushing.")
        if not path.is_file():
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            raise RunError(f"{path.relative_to(folder)} is {size // 1024} KB; files over "
                           f"{MAX_FILE_BYTES // (1024 * 1024)} MB are not pushed.")
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if SECRET_PATTERN.search(text) or any(secret in text for secret in secrets):
            raise RunError(f"{path.relative_to(folder)} looks like it contains an API key; not pushed.")
    if total > MAX_RUN_BYTES:
        raise RunError(f"This run is {total // (1024 * 1024)} MB; runs over "
                       f"{MAX_RUN_BYTES // (1024 * 1024)} MB are not pushed.")
    return folder


def _git(args: list[str], repo: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}     # never hang waiting for a password
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True,
                          timeout=GIT_TIMEOUT_S, env=env)


def push_run(name: str, creator: str, root: Path | None = None, repo: Path | None = None) -> dict:
    """Commit only this run's folder on the current branch and push it to GitHub."""
    root = root or RUNS_ROOT
    repo = repo or REPO_ROOT
    folder = check_pushable(name, creator, root)
    relative = folder.resolve().relative_to(repo.resolve()).as_posix()
    steps = []

    def run(args, allow_fail=False):
        result = _git(args, repo)
        steps.append({"command": "git " + " ".join(args), "ok": result.returncode == 0,
                      "output": (result.stdout + result.stderr).strip()[-2000:]})
        if result.returncode != 0 and not allow_fail:
            raise RunError(f"git {args[0]} failed: {steps[-1]['output'] or 'no output'}")
        return result

    branch = run(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    if branch == "HEAD":
        raise RunError("Git is not on a branch (detached HEAD); switch to a branch first.")
    run(["add", "--", relative])
    changed = run(["diff", "--cached", "--quiet", "--", relative], allow_fail=True).returncode != 0
    if changed:
        # --only commits just this folder, even if other files are staged.
        run(["commit", "--only", "-m", f"run: {name}", "--", relative])
    pushed = run(["push", "origin", f"HEAD:refs/heads/{branch}"], allow_fail=True)
    if pushed.returncode != 0:
        # Someone pushed first: put our run commit on top of theirs, then push again.
        # Run folders never overlap, so this cannot conflict.
        run(["pull", "--rebase", "--autostash", "origin", branch])
        run(["push", "origin", f"HEAD:refs/heads/{branch}"])
    return {"run_id": name, "branch": branch, "committed": changed, "steps": steps}
