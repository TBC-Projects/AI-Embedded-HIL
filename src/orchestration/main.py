"""One Gemini agent with local files, ARM builds, bounded QEMU runs, and simulated flashing."""

import asyncio
from contextlib import suppress
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig
from google.adk.environment import LocalEnvironment
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.adk.tools.environment import EnvironmentToolset
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel, Field, field_validator

from . import compiler as firmware_build
from . import qemu as firmware_qemu
from . import runs as run_history
from .history import ChatStore

# This demo uses the Gemini API with GOOGLE_API_KEY, rather than Vertex AI.
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "FALSE"

app = FastAPI(title="Embedded AI HIL orchestration", version="0.1.0")
# ADK's model registry expects the bare Gemini ID, without the API's models/ prefix.
#MODEL = "gemini-3.8-flash"
#MODEL = "gemini-3.7-flash"
MODEL = "gemini-3.5-flash-lite"
APP_NAME = "firmware_mvp"
PROGRESS_INTERVAL_SECONDS = 10
WORKSPACE_ROOT = Path(__file__).resolve().parent / "workspaces"
BUILD_SUPPORT_DIR = Path(__file__).resolve().parent / "firmware"
DATA_DIR = Path(__file__).resolve().parent / "data"
chat_store: ChatStore | None = None
active_run: asyncio.Task | None = None
active_run_id: str | None = None
active_chat_id: str | None = None


def get_store() -> ChatStore:
    global chat_store
    path = DATA_DIR / "conversations.db"
    if chat_store is None or chat_store.path != path:
        chat_store = ChatStore(path)
        chat_store.recover_interrupted()
    return chat_store


def session_service() -> SqliteSessionService:
    return SqliteSessionService(db_path=str(get_store().path))


# --- shared run folders (see runs.py) -------------------------------------------

def new_run_chat(creator: str, description: str, continued_from: str | None = None) -> dict:
    """Create a run folder (runs/<name>_<time>_<description>/) and its local conversation."""
    chat_id = str(uuid4())
    try:
        info = run_history.create_run(creator, description, chat_id=chat_id, model=MODEL,
                                      continued_from=continued_from)
    except run_history.RunError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {**get_store().create_chat(title=description.strip(), run_name=info["run_id"],
                                       chat_id=chat_id), "run": info}


def run_folder_of(chat_id: str) -> Path | None:
    """The run folder of a conversation, or None for older chats made before run folders."""
    chat = get_store().get_chat(chat_id)
    if not chat or not chat.get("run_name"):
        return None
    try:
        return run_history.run_dir(chat["run_name"])
    except run_history.RunError:
        return None


async def save_turn_to_run(chat_id: str, turn_id: str) -> None:
    """After every turn: add it to conversation.jsonl, save the agent's memory, update run.json."""
    folder = run_folder_of(chat_id)
    if folder is None:
        return
    chat = get_store().get_chat(chat_id)
    turn = next((run for run in chat["runs"] if run["run_id"] == turn_id), None)
    if turn is None:
        return
    run_history.append_turn(folder.name, {
        "turn_id": turn_id, "task": turn["task"], "created_at": turn["created_at"],
        "outcome": turn["outcome"], "result": turn["result"], "logs": turn["logs"],
    })
    await export_session(chat_id, folder.name)
    run_history.update_run(folder.name, status=turn["outcome"], turns=len(chat["runs"]))


async def export_session(chat_id: str, run_name: str) -> None:
    """Save the agent's memory for this chat into the run folder's session.json."""
    session = await session_service().get_session(
        app_name=APP_NAME, user_id="local_user", session_id=chat_id)
    if session is not None:
        run_history.save_session(run_name, [
            json.loads(redact(event.model_dump_json(exclude_none=True))) for event in session.events])


async def restore_session(chat_id: str, run_name: str) -> None:
    """Replace this computer's agent memory for a chat with the run folder's session.json."""
    service = session_service()
    if await service.get_session(app_name=APP_NAME, user_id="local_user", session_id=chat_id):
        await service.delete_session(app_name=APP_NAME, user_id="local_user", session_id=chat_id)
    session = await service.create_session(app_name=APP_NAME, user_id="local_user", session_id=chat_id)
    for data in run_history.load_session(run_name):
        await service.append_event(session, Event.model_validate(data))


async def sync_with_runs() -> None:
    """Make this computer's chat list match runs/, which is the source of truth.

    - A run folder that is gone (deleted, or removed by git pull): its chat is removed.
    - A run folder with no chat here (pulled from GitHub): added as a read-only chat
      with its full history and the agent's memory. Continue it to make your own copy.
    - A run folder with turns this computer hasn't seen (e.g. you continued it on
      another computer and pushed): the new turns and the agent's memory are imported.
    The conversation that is running right now is never touched.
    """
    store = get_store()
    busy = active_chat_id if active_run is not None and not active_run.done() else None
    folders = {info["run_id"]: info for info in run_history.list_runs()}
    linked = {}
    for chat in store.list_chats():
        name = chat.get("run_name")
        if not name:
            continue                      # older chats made before run folders
        if name in folders:
            linked[name] = chat
        elif chat["id"] != busy:
            await session_service().delete_session(app_name=APP_NAME, user_id="local_user", session_id=chat["id"])
            store.delete_chat(chat["id"])
    for name, info in folders.items():
        chat = linked.get(name)
        try:
            if chat is None:
                chat = store.create_chat(title=info.get("description") or name, run_name=name,
                                         origin="pulled", created_at=info.get("created_at"))
                known, fresh = set(), True
            elif chat["id"] == busy:
                continue
            else:
                known, fresh = store.turn_ids(chat["id"]), False
                if info.get("turns", 0) <= len(known):
                    continue              # nothing new in this folder
            new_turns = [turn for turn in run_history.read_turns(name) if turn["turn_id"] not in known]
            for turn in new_turns:
                store.import_turn(chat["id"], turn)
            if fresh or new_turns:
                await restore_session(chat["id"], name)
        except Exception as error:  # noqa: BLE001  one broken folder must not hide the others
            print(f"Could not sync run {name} ({type(error).__name__}: {error}).", flush=True)


def pulled_run_error(chat: dict) -> HTTPException:
    return HTTPException(status_code=409, detail=(
        f"This run came from GitHub ({chat.get('run_name')}). Continue it in Shared runs "
        "to make your own copy; the original stays unchanged."))


def redact(text: str) -> str:
    for name in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
        secret = os.environ.get(name)
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return re.sub(r"(?:AIza|AQ\.)[A-Za-z0-9_.-]+", "[REDACTED]", text)


def error_detail(error: Exception) -> str:
    print(f"Agent run failed ({type(error).__name__}).", flush=True)
    if isinstance(error, APIError):
        diagnostic = redact(json.dumps({
            "google_http_code": error.code, "google_status": error.status,
            "message": error.message,
        }))
        print(f"Google API diagnostic: {diagnostic}", flush=True)
        return f"Google API error: {diagnostic}"
    return "Agent run failed. See the backend terminal for diagnostics."


def start_run(request, run_id, emit=None):
    """One active run per backend process, including cleanup after cancellation."""
    global active_run, active_run_id, active_chat_id
    if not os.environ.get("GOOGLE_API_KEY", "").strip():
        raise HTTPException(status_code=503, detail="Set GOOGLE_API_KEY before submitting a task.")
    if active_run is not None and not active_run.done():
        raise HTTPException(status_code=409, detail="Another run is active. Stop it or wait for it to finish.")
    store = get_store()
    if request.chat_id:
        chat_id = str(request.chat_id)
    elif request.creator and request.description:
        chat_id = new_run_chat(request.creator, request.description)["id"]
    else:
        raise HTTPException(status_code=422, detail="Enter your name and a short description to start a new run.")
    chat = store.get_chat(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if chat.get("origin") == "pulled":
        raise pulled_run_error(chat)
    request = request.model_copy(update={"chat_id": UUID(chat_id), "task": redact(request.task)})
    store.start_run(chat_id, run_id, request.task)
    folder = run_folder_of(chat_id)
    if folder is not None:
        run_history.update_run(folder.name, status="running")

    def record(event):
        event = json.loads(redact(json.dumps({**event, "chat_id": chat_id})))
        saved = store.append_log(event)
        if emit:
            emit(saved)

    async def save_to_run_folder():
        # Never let a problem writing the run folder hide the turn's real outcome.
        try:
            await save_turn_to_run(chat_id, run_id)
        except Exception as error:  # noqa: BLE001
            print(f"Could not update the run folder ({type(error).__name__}: {error}).", flush=True)

    async def execute():
        try:
            result = await run_agent_loop(request, emit=record, run_id=run_id)
            result = json.loads(redact(json.dumps({**result, "chat_id": chat_id, "run_id": run_id})))
            store.finish_run(run_id, "completed", result)
            await save_to_run_folder()
            return result
        except asyncio.CancelledError:
            record({"type": "log", "run_id": run_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(), "source": "Backend",
                    "message": "Run stopped; resources released."})
            store.finish_run(run_id, "stopped")
            with CancelScope(shield=True):
                await save_to_run_folder()
            raise
        except Exception as error:
            record({"type": "log", "run_id": run_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(), "source": "Error",
                    "message": error_detail(error)})
            store.finish_run(run_id, "failed")
            await save_to_run_folder()
            raise

    active_run_id = run_id
    active_chat_id = chat_id
    active_run = asyncio.create_task(execute())
    return active_run


class TaskRequest(BaseModel):
    task: str = Field(min_length=1, max_length=10000)
    chat_id: UUID | None = None
    # Needed only when this request starts a new run (no chat_id).
    creator: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=200)

    @field_validator("task")
    @classmethod
    def nonblank_task(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Task must contain non-whitespace characters")
        return value.strip()


class NewRunRequest(BaseModel):
    """Typed in the dashboard every time a run is started; nothing is remembered."""
    creator: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=200)


class ContinueRunRequest(BaseModel):
    creator: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=200)


class PushRunRequest(BaseModel):
    creator: str = Field(min_length=1, max_length=60)
    # Optional one-line note added to the fixed commit message: "run: <run> — <note>".
    note: str | None = Field(default=None, max_length=run_history.MAX_NOTE_CHARS)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/repo")
async def repo_info():
    """The git branch that Push commits to (null if not on a branch), and whether it is on GitHub."""
    branch = await asyncio.to_thread(run_history.current_branch)
    remote = await asyncio.to_thread(run_history.remote_ref, branch, run_history.REPO_ROOT)
    return {"branch": branch, "remote": remote}


def with_run_summary(chat: dict, states: dict) -> dict:
    """Add the run.json fields the sidebar shows (creator, status, turns, pushed or not) to a chat."""
    name = chat.get("run_name")
    if not name:
        return {**chat, "run": None}
    try:
        info = run_history.read_run(name)
    except (run_history.RunError, OSError, ValueError):
        return {**chat, "run": None}
    return {**chat, "run": {**{key: info.get(key) for key in
                               ("creator", "status", "turns", "created_at", "updated_at", "continued_from")},
                            "push_state": states.get(name)}}


@app.get("/chats")
async def list_chats():
    await sync_with_runs()
    states = (await asyncio.to_thread(run_history.push_states))["states"]
    return {"chats": [with_run_summary(chat, states) for chat in get_store().list_chats()],
            "active_run": {"run_id": active_run_id, "chat_id": active_chat_id}
            if active_run is not None and not active_run.done() else None}


@app.post("/chats", status_code=201)
async def create_chat(request: NewRunRequest):
    """Start a new run: creates runs/<name>_<YYYYMMDD-HHMM>_<description>/ and its conversation."""
    return {**new_run_chat(request.creator, request.description), "runs": []}


@app.get("/chats/{chat_id}")
async def get_chat(chat_id: UUID):
    chat = get_store().get_chat(str(chat_id))
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return chat


@app.delete("/chats/{chat_id}")
async def delete_chat(chat_id: UUID):
    if str(chat_id) == active_chat_id and active_run is not None and not active_run.done():
        raise HTTPException(status_code=409, detail="Stop this conversation's run before deleting it.")
    chat = get_store().get_chat(str(chat_id))
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if chat.get("origin") == "pulled":
        raise HTTPException(status_code=409, detail=(
            "This run came from GitHub, so git manages it. It disappears here when it is "
            "removed from the repository and you pull."))
    folder = run_folder_of(str(chat_id))
    await session_service().delete_session(app_name=APP_NAME, user_id="local_user", session_id=str(chat_id))
    get_store().delete_chat(str(chat_id))
    if folder is None:
        return {"message": "Conversation deleted. Its files in the old shared workspace were kept."}
    # runs/ is the source of truth: keeping the folder would bring the chat back on the next sync.
    shutil.rmtree(folder)
    return {"message": f"Run {folder.name} deleted: its conversation and its folder in runs/. "
                       f"If it was already pushed, git shows the deletion (undo with git restore runs/{folder.name})."}


@app.post("/chats/{chat_id}/adopt")
async def adopt_chat(chat_id: UUID, request: NewRunRequest):
    """Save a conversation from before run folders as a run, credited to `creator`.

    The run folder keeps the conversation's original start time in its name. Older
    conversations all shared one workspace, so its projects are copied in (minus
    empty test_firmware/ leftovers of an earlier QEMU tool), along with the full
    history, the agent's memory and copies of the latest builds.
    """
    store, chat_id = get_store(), str(chat_id)
    chat = store.get_chat(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if chat.get("run_name"):
        raise HTTPException(status_code=409, detail=f"This conversation is already the run {chat['run_name']}.")
    if chat_id == active_chat_id and active_run is not None and not active_run.done():
        raise HTTPException(status_code=409, detail="Wait for this conversation's run to finish first.")
    try:
        info = run_history.create_run(request.creator, request.description, chat_id=chat_id, model=MODEL,
                                      when=datetime.fromisoformat(chat["created_at"]))
    except run_history.RunError as error:
        raise run_error(error) from error
    folder = run_history.run_dir(info["run_id"])
    workspace = folder / "workspace"
    if WORKSPACE_ROOT.is_dir():
        shutil.copytree(WORKSPACE_ROOT, workspace, dirs_exist_ok=True, symlinks=True,
                        ignore=shutil.ignore_patterns("test_firmware"))
    for project in sorted(path for path in workspace.iterdir() if path.is_dir()):
        if (project / "kernel.elf").is_file():
            run_history.save_build(folder, project, workspace)
    store.set_run_name(chat_id, info["run_id"])
    for turn in chat["runs"]:
        run_history.append_turn(info["run_id"], {
            "turn_id": turn["run_id"], "task": turn["task"], "created_at": turn["created_at"],
            "outcome": turn["outcome"], "result": turn["result"], "logs": turn["logs"]})
    await export_session(chat_id, info["run_id"])
    last = chat["runs"][-1]["outcome"] if chat["runs"] else "new"
    info = run_history.update_run(info["run_id"], status=last, turns=len(chat["runs"]))
    return {**store.get_chat(chat_id), "run": info}


# --- shared runs: list, view, continue, push ---------------------------------------

def run_error(error: run_history.RunError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(error))


def active_run_name() -> str | None:
    if active_run is None or active_run.done() or active_chat_id is None:
        return None
    chat = get_store().get_chat(active_chat_id)
    return chat.get("run_name") if chat else None


@app.get("/runs")
async def list_runs():
    """Every run in runs/ on this computer: yours and the ones pulled from GitHub."""
    await sync_with_runs()
    store, running = get_store(), active_run_name()
    states = (await asyncio.to_thread(run_history.push_states))["states"]
    runs = []
    for info in run_history.list_runs():
        chat = store.chat_for_run(info["run_id"])
        runs.append({**info, "local_chat_id": chat["id"] if chat else None,
                     "origin": chat["origin"] if chat else None,
                     "active": info["run_id"] == running,
                     "push_state": states.get(info["run_id"])})
    return {"runs": runs}


@app.get("/runs/{name}")
async def get_run(name: str):
    try:
        return {**run_history.read_run(name), "turns": run_history.read_turns(name)}
    except run_history.RunError as error:
        raise run_error(error) from error


@app.post("/runs/{name}/continue", status_code=201)
async def continue_run(name: str, request: ContinueRunRequest):
    """Continue any run (yours or a teammate's) as a NEW run that keeps the original untouched.

    Copies the original's files, its turns (so the dashboard shows the history), and the
    agent's memory (session.json), so the agent remembers the whole conversation.
    """
    try:
        source = run_history.read_run(name)
        turns = run_history.read_turns(name)
        events = run_history.load_session(name)
    except run_history.RunError as error:
        raise run_error(error) from error
    description = request.description
    if not description or not description.strip():
        words = run_history.clean_description(source["description"]).split("-")
        description = " ".join(words[:run_history.MAX_DESCRIPTION_WORDS - 1] + ["cont"])
    chat = new_run_chat(request.creator, description, continued_from=name)
    new_name, store = chat["run_name"], get_store()
    run_history.copy_workspace(name, new_name)
    for turn in turns:
        # New turn IDs: the original's IDs may already exist in this computer's history.
        copy = {**turn, "turn_id": uuid4().hex, "imported_from": name}
        store.import_turn(chat["id"], copy)
        run_history.append_turn(new_name, copy)
    service = session_service()
    session = await service.create_session(app_name=APP_NAME, user_id="local_user", session_id=chat["id"])
    for data in events:
        await service.append_event(session, Event.model_validate(data))
    run_history.save_session(new_name, events)
    info = run_history.update_run(new_name, turns=len(turns))
    return {**store.get_chat(chat["id"]), "run": info}


@app.post("/runs/{name}/push")
async def push_run(name: str, request: PushRunRequest):
    """Commit only this run's folder on the current branch and push it to GitHub."""
    if name == active_run_name():
        raise HTTPException(status_code=409, detail="This run is still working. Push it after it finishes.")
    try:
        return await asyncio.to_thread(run_history.push_run, name, request.creator, note=request.note)
    except run_history.RunError as error:
        raise run_error(error) from error


@app.post("/tasks")
async def submit_task(request: TaskRequest) -> dict:
    """Wait for one agent run and return its answer and tool transcript."""
    task = start_run(request, uuid4().hex)
    try:
        return await task
    except asyncio.CancelledError:
        raise HTTPException(status_code=409, detail="Run stopped.")
    except Exception as error:
        raise HTTPException(status_code=502, detail=error_detail(error)) from error


@app.post("/tasks/stream")
async def stream_task(request: TaskRequest, run_id: UUID):
    """Stream newline-delimited JSON: log entries followed by the final answer."""
    queue = asyncio.Queue()
    run_id = str(run_id)
    task = start_run(request, run_id, emit=queue.put_nowait)

    async def produce():
        try:
            result = await task
            queue.put_nowait({"type": "final", "run_id": run_id, "result": result})
        except asyncio.CancelledError:
            pass  # execute() has already saved and emitted the cancellation log.
        except Exception:
            pass  # execute() has already saved and emitted the error log.
        finally:
            queue.put_nowait(None)

    producer = asyncio.create_task(produce())

    async def body():
        try:
            while (event := await queue.get()) is not None:
                yield redact(json.dumps(event)) + "\n"
        finally:
            # A closed browser/tab also cancels the server run. Shield cleanup
            # from Starlette's disconnect cancellation until child processes stop.
            with CancelScope(shield=True):
                if not task.done() and not task.cancelling():
                    task.cancel()
                await producer

    return StreamingResponse(body(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/tasks/{run_id}/stop")
async def stop_task(run_id: UUID):
    if str(run_id) != active_run_id or active_run is None or active_run.done():
        raise HTTPException(status_code=404, detail="This run is no longer active.")
    task = active_run
    if not task.cancelling():
        task.cancel()
    with suppress(asyncio.CancelledError, Exception):
        await task
    return {"message": "Run stopped."}


async def run_agent_loop(task: TaskRequest, emit=None, run_id=None) -> dict:
    """Run one turn using this chat's saved ADK session and the shared files."""
    run_id = run_id or uuid4().hex
    started = monotonic()
    phase = "setting up the agent"
    model_calls = 0

    def log(message: str, source="Agent", details=None) -> None:
        message = redact(message)
        details = redact(details) if details is not None else None
        print(f"[{run_id} +{monotonic() - started:.1f}s] {message}", flush=True)
        if details:
            print(details, flush=True)
        if emit:
            emit({"type": "log", "run_id": run_id,
                  "timestamp": datetime.now(timezone.utc).isoformat(),
                  "source": source, "message": message, "details": details})

    # These ADK callbacks observe model turns without printing prompts or thoughts.
    def before_model(callback_context, llm_request):
        nonlocal phase, model_calls
        model_calls += 1
        phase = f"waiting for Gemini response #{model_calls} (SDK retries may occur)"
        log(f"Requesting {MODEL}: model call #{model_calls}.")

    def after_model(callback_context, llm_response):
        nonlocal phase
        phase = f"processing Gemini response #{model_calls}"
        log(f"Received Gemini response for model call #{model_calls}.")

    async def report_waiting() -> None:
        while True:
            await asyncio.sleep(PROGRESS_INTERVAL_SECONDS)
            # This is a local heartbeat, not evidence of progress inside Google.
            log(f"Still active; current stage: {phase}. This is a local waiting update.")

    log("Task accepted. Creating agent and runner; compilation is REAL, flashing is SIMULATED.")
    # Each run has its own folder (runs/<run_name>/workspace), so runs never overwrite
    # each other's files and the folder can be shared through git. Conversations made
    # before run folders existed keep using the old shared workspace.
    run_folder = run_folder_of(str(task.chat_id)) if task.chat_id else None
    workspace = run_folder / "workspace" if run_folder else WORKSPACE_ROOT
    workspace.mkdir(parents=True, exist_ok=True)
    log(f"Local file workspace: {workspace}. File writes are REAL.")
    file_toolset = EnvironmentToolset(
        environment=LocalEnvironment(working_dir=workspace),
    )
    # Select ADK's ready-made file tools. Do not expose its Execute shell tool.
    file_tools = [
        tool for tool in await file_toolset.get_tools()
        if tool.name in {"ReadFile", "WriteFile", "EditFile"}
    ]

    def list_directory(path: str = ".") -> dict:
        """List files and folders inside the shared workspace without reading contents.

        Args:
            path: Directory relative to the workspace. Use '.' to discover projects,
                then list a returned directory path to explore inside it.

        Lists one level at a time, up to 200 entries. Does not execute a shell.
        """
        try:
            root = workspace.resolve()
            directory = (root / path).resolve()
            if not directory.is_relative_to(root):
                return {"status": "error", "message": "Path must stay inside the workspace."}
            if not directory.is_dir():
                return {"status": "error", "message": "Directory does not exist or the path is a file."}
            children = sorted(directory.iterdir(), key=lambda entry: entry.name)
            entries = []
            for child in children[:200]:
                # Report links as links without inspecting their targets.
                kind = "symlink" if child.is_symlink() else (
                    "directory" if child.is_dir() else "file" if child.is_file() else "other"
                )
                entries.append({"name": child.name, "path": child.relative_to(root).as_posix(),
                                "type": kind})
            return {"status": "success", "path": directory.relative_to(root).as_posix(),
                    "entries": entries, "truncated": len(children) > 200}
        except (OSError, RuntimeError):
            return {"status": "error", "message": "Could not list the directory. Check its path and permissions."}

    # Each task tracks its latest successful build for the simulated flash tool.
    built_artifact: str | None = None
    built_elf: Path | None = None

    async def compile_firmware(project_dir: str = ".") -> dict:
        """Build a project's src/*.c files using the real ARM cross-compiler.

        Args:
            project_dir: Project folder relative to the workspace, e.g. uart-hello.

        Fixed startup/linker/HIL support files are copied into the project first.
        Returns compiler feedback on failure, or artifact_id and binary metadata
        on success. A successful build does not prove correct runtime behavior.
        """
        nonlocal built_artifact, built_elf, phase
        # A failed rebuild must not leave a previous artifact eligible for flashing.
        built_artifact = None
        built_elf = None
        project = (workspace / project_dir).resolve()
        if not project.is_relative_to(workspace.resolve()):
            return {"status": "error", "simulated": False, "blame": "code",
                    "feedback": "project_dir must stay inside the workspace."}
        if not project.is_dir():
            return {"status": "error", "simulated": False, "blame": "code",
                    "feedback": "Project directory does not exist. Write project/src/main.c first."}

        log(f"Compiling {project} with {firmware_build.CC} (REAL).", "Build")
        phase_before_build = phase
        phase = f"compiling {project_dir} with {firmware_build.CC}"
        # Keep blocking compiler processes off the asynchronous server event loop.
        try:
            for name in ("start.S", "linker.ld", "hil.c", "hil.h"):
                destination = project / name
                if destination.is_symlink():
                    return {"status": "error", "simulated": False, "blame": "code",
                            "feedback": f"Fixed support file {name} must not be a symlink."}
                shutil.copyfile(BUILD_SUPPORT_DIR / name, destination)
            build_task = asyncio.create_task(asyncio.to_thread(firmware_build.run, project))
            try:
                result = await asyncio.shield(build_task)
            except asyncio.CancelledError:
                log("Stop requested; waiting for the compiler to finish before releasing the workspace.", "Build")
                with suppress(Exception):
                    await build_task
                raise
        except OSError as error:
            log(f"Build setup failed ({type(error).__name__}).")
            return {"status": "error", "simulated": False, "blame": "rig",
                    "feedback": "Could not prepare or run the build. Check support files and toolchain installation."}
        finally:
            phase = phase_before_build

        log(f"Build {'succeeded' if result.ok else 'failed'}: {result.summary}", "Build")
        if run_folder is not None:
            with suppress(OSError):   # keep a copy in build/<project>/ for the shared run history
                run_history.save_build(run_folder, project, workspace)
        if result.ok:
            built_artifact = f"firmware-{uuid4().hex}"
            built_elf = Path(result.artifacts["elf"])
        return {
            "status": "success" if result.ok else "error",
            "simulated": False,
            "artifact_id": built_artifact,
            "summary": result.summary,
            "feedback": result.feedback,
            "blame": result.blame if not result.ok else None,
            "artifacts": result.artifacts,
        }

    async def run_qemu(artifact_id: str, duration_seconds: float = 1.0) -> dict:
        """Run the latest compiled ELF briefly and return its collected UART output.

        Args:
            artifact_id: Exact ID from the latest successful compile in this task.
            duration_seconds: Observation window, default 1 second; greater than 0, at most 10.

        QEMU is stopped afterwards, including for continuously running firmware.
        Returns uart_output and qemu_errors; it does not decide whether tests pass.
        """
        nonlocal phase
        if built_artifact is None or artifact_id != built_artifact or built_elf is None:
            return {"status": "error", "execution_status": "invalid_request",
                    "message": "Compile successfully first and use that exact artifact_id. QEMU was not started."}
        previous_phase = phase
        phase = f"observing QEMU for up to {duration_seconds} seconds"
        log(f"Starting bounded QEMU observation: {duration_seconds}s (REAL).")
        try:
            result = await firmware_qemu.observe(built_elf, duration_seconds)
        finally:
            phase = previous_phase
        log(f"QEMU observation ended: {result['execution_status']}.")
        if run_folder is not None:
            with suppress(OSError):   # keep the UART log in test/ for the shared run history
                run_history.save_qemu_log(run_folder, redact(
                    f"artifact_id: {artifact_id}\nduration_seconds: {duration_seconds}\n"
                    f"execution_status: {result.get('execution_status')}\n\n"
                    f"--- UART output ---\n{result.get('uart_output') or ''}\n"
                    f"--- QEMU errors ---\n{result.get('qemu_errors') or ''}\n"))
        return {"artifact_id": artifact_id, **result}

    def flash_firmware(artifact_id: str) -> dict:
        """Simulate flashing the artifact returned by compile_firmware.

        Args:
            artifact_id: Exact artifact_id from the successful compile result.
        """
        log("Executing flash_firmware locally (SIMULATED); checking artifact ID.")
        if built_artifact is None or artifact_id != built_artifact:
            return {
                "status": "error",
                "simulated": True,
                "message": "Artifact mismatch or no successful build yet. Compile first and use its exact artifact_id. Nothing was flashed.",
            }
        return {
            "status": "success",
            "simulated": True,
            "artifact_id": artifact_id,
            "message": "Simulated flashing succeeded. No Raspberry Pi was contacted or firmware uploaded.",
        }

    agent = Agent(
        name="firmware_agent",
        model=MODEL,
        instruction=(
            "You generate and compile bare-metal C firmware for Raspberry Pi Zero W. "
            f"Your local workspace is {workspace}. "
            "This workspace belongs to this run only; its files persist across the "
            "turns of this conversation. If this run continues an earlier one, the "
            "earlier run's files were copied here. Read the current files before "
            "revising them. Artifact IDs are valid only in "
            "the current turn: recompile before QEMU/flash in a follow-up. "
            "Use list_directory('.') to discover existing projects, then list their "
            "subdirectories and read relevant source files. Directory listings are "
            "one level at a time; returned paths are relative to the workspace. "
            "Use WriteFile to save generated code, ReadFile to inspect it, and EditFile "
            "to revise it. Use paths relative to this workspace. File operations are REAL. "
            "When asked to write code, save it with WriteFile rather than only quoting "
            "it in your final answer. Report filenames and any tool errors honestly. "
            "Compilation and QEMU execution are REAL; only flashing is SIMULATED. "
            "When asked to execute or inspect firmware in emulation, compile first, "
            "then call run_qemu with the exact artifact_id. It captures UART for one "
            "second by default (configurable up to ten), stops QEMU, and returns "
            "uart_output and qemu_errors. Use this evidence to explain behavior or "
            "revise files, recompile, and run again. Firmware need not return from main. "
            "observation_complete only means the observation window ended, not that "
            "firmware passed a test. Check the user's expected output, missing output, "
            "HIL:PANIC, and diagnostics. Never treat infrastructure errors as firmware "
            "test failures. This is a UART log, not an FPGA trace or real timing proof. "
            "Save C source under a project's src/ directory, e.g. uart-hello/src/main.c. "
            "Then call compile_firmware(project_dir='uart-hello'). For workspace-root "
            "projects, write src/main.c and use project_dir='.'. The build compiles "
            "src/*.c (not nested source directories). Define int main(void). "
            "The build supplies fixed start.S, linker.ld, hil.c, and hil.h; do not edit "
            "these support files. Use freestanding C, not libc/stdio. "
            "For console output, include hil.h and call hil_puts. "
            "If a build fails with blame='code', use its feedback to revise the source. "
            "If blame='rig', report the setup problem and stop rather than rewriting code. "
            "For a compile-and-flash request, call compile_firmware first. "
            "Only if it succeeds, call flash_firmware with the exact artifact_id "
            "returned by compile_firmware; never invent an ID. "
            "Use tool results to report what happened. Explain that compilation was real, "
            "flashing was simulated, and no hardware was contacted. A successful build "
            "does not prove the firmware behaves correctly. "
            "You cannot execute arbitrary shell commands or access physical hardware."
        ),
        tools=[list_directory, compile_firmware, run_qemu, flash_firmware, *file_tools],
        before_model_callback=before_model,
        after_model_callback=after_model,
    )
    service = session_service()
    runner = Runner(agent=agent, app_name=APP_NAME, session_service=service)
    tool_events = []
    final_response = ""
    heartbeat = asyncio.create_task(report_waiting(), name=f"firmware-progress-{run_id}")
    try:
        phase = "loading the saved conversation session"
        conversation_id = str(task.chat_id) if task.chat_id else run_id
        session = await service.get_session(
            app_name=APP_NAME, user_id="local_user", session_id=conversation_id)
        if session is None:
            log("Creating saved conversation session.")
            session = await service.create_session(
                app_name=APP_NAME, user_id="local_user", session_id=conversation_id)
        else:
            log("Loaded saved conversation history.")
            # A stopped turn may have saved a tool request without its result.
            # Close that request honestly so the next Gemini call has a complete
            # tool exchange. Never rerun a cancelled operation automatically.
            pending = {}
            for previous in session.events:
                for call in previous.get_function_calls():
                    pending[call.id] = (call, previous.invocation_id)
                for response in previous.get_function_responses():
                    pending.pop(response.id, None)
            for call, invocation_id in pending.values():
                await service.append_event(session, Event(
                    author="firmware_agent", invocation_id=invocation_id,
                    content=types.Content(role="user", parts=[types.Part(
                        function_response=types.FunctionResponse(id=call.id, name=call.name,
                            response={"status": "interrupted", "message":
                                      "This tool call was interrupted. Its result is unknown. Inspect current files and recompile before running firmware."}),
                    )]),
                ))
            if pending:
                log("Recorded interrupted tool calls before continuing the conversation.")
        log("Starting ADK runtime.")
        message = types.Content(role="user", parts=[types.Part(text=task.task)])

        # ADK calls Gemini, executes the Python tools it requests, and sends their
        # results back to Gemini. We observe events, rather than scripting calls.
        async for event in runner.run_async(
            user_id=session.user_id,
            session_id=session.id,
            new_message=message,
            run_config=RunConfig(max_llm_calls=30),
        ):
            for call in event.get_function_calls():
                entry = {"type": "tool_call", "name": call.name, "arguments": call.args}
                tool_events.append(entry)
                log(f"Tool call: {call.name}", details=json.dumps(call.args, indent=2))
            for response in event.get_function_responses():
                entry = {"type": "tool_result", "name": response.name, "result": response.response}
                tool_events.append(entry)
                payload = response.response
                if response.name == "run_qemu":
                    metadata = {key: value for key, value in payload.items()
                                if key not in {"uart_output", "qemu_errors"}}
                    log("QEMU observation returned.", "QEMU", json.dumps(metadata, indent=2))
                    log("Captured UART output", "QEMU UART", payload.get("uart_output") or "(no UART output)")
                    if payload.get("qemu_errors"):
                        log("Emulator diagnostics", "QEMU", payload["qemu_errors"])
                else:
                    log(f"Tool result: {response.name}", "Build" if response.name == "compile_firmware" else "Agent",
                        json.dumps(payload, indent=2))
            if event.is_final_response() and event.content:
                # Do not expose model thought/reasoning parts.
                final_response = "".join(
                    part.text for part in event.content.parts or []
                    if part.text and not part.thought
                )

        if not final_response:
            raise RuntimeError("Agent finished without a final text response")
        log(f"Final answer: {final_response}")
        log("Agent run completed. Returning answer and tool transcript to the HTTP client.")
        return {
            "session_id": session.id,
            "model": MODEL,
            "workspace": str(workspace),
            "simulated": True,
            "simulation_note": "Gemini, file operations, compilation, and QEMU runs are real; physical flashing is simulated. No hardware was contacted.",
            "tool_events": tool_events,
            "final_response": final_response,
        }
    except asyncio.CancelledError:
        log(f"Agent run cancelled during: {phase}.")
        raise
    except Exception as error:
        log(f"Agent run failed during: {phase} ({type(error).__name__}).")
        raise
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat
        # The runner closes after this turn; its session remains in SQLite.
        log("Closing runner and releasing in-memory resources.")
        try:
            await runner.close()
        finally:
            # We passed individual tools to Agent, so close their toolset ourselves.
            # LocalEnvironment preserves an explicitly supplied workspace directory.
            await file_toolset.close()
        log("Runner closed; waiting updates stopped. Workspace files are preserved.")
