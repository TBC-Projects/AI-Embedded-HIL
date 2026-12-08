# Dashboard

React + TypeScript + Vite frontend for the local firmware agent. The sidebar lists
runs with a status dot (green completed, amber running, red failed/interrupted),
filters All / Local / Pulled, and shows the git branch Push goes to. Each turn shows
your prompt, a **Steps** summary (model calls, tool chips with ✓/✗, a compact timeline
with housekeeping dimmed), QEMU UART captures as terminal blocks, and the Markdown
answer. One run can be active globally.

- **Pushed or not:** every run you made shows whether its folder is on GitHub on the branch
  Push goes to: *not pushed*, *changed* (on GitHub, but this computer has newer files such
  as new turns), or a small cloud mark when it is fully pushed. Shown in the sidebar, the run
  header and the Shared runs table.
- **Any screen size:** below 900px wide the sidebar slides in from ☰; on phones the header
  actions move into a ⋯ menu and dialogs open from the bottom. Large monitors get a wider
  column and larger text. Touch screens get 40px+ tap targets.
- **Theme:** the System / Light / Dark slider at the top of the sidebar (System follows the
  device; arrow keys work too). The choice is remembered by this browser. The QEMU UART block stays
  dark in both themes.
- **Long runs:** while a run works the tab title shows “● Running · …”. If it finishes while
  you are in another tab, the title shows “✓ …” and, if you allowed it on your first Send,
  the browser shows a notification. **Stop** is in the header and the composer.
- **Backend down:** a banner shows the command to start it; the page reconnects by itself.
- Dates use one format everywhere (“Dec 1, 19:28”, 24-hour), whatever the browser language.

## Start locally

First start the backend from the repository root in one terminal:

```sh
export GOOGLE_API_KEY='your-key'
./.venv/bin/python -m pip install -r src/orchestration/requirements.txt
./.venv/bin/python -m uvicorn src.orchestration.main:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal (Node.js 22.14+ and npm):

```sh
cd src/dashboard
npm ci
npm run dev
```

Open the Local URL printed by Vite (normally http://127.0.0.1:5173). Click New run, type your name and a short description, then send “Do not use tools. Say Hello.” Or click
the QEMU example card to fill the composer with a compile/QEMU task.
Python dependencies, an API key, and model access are required for agent work.
The compile/QEMU example also needs arm-none-eabi-gcc, arm-none-eabi-objcopy,
and qemu-system-arm; see the orchestration README. The API key stays on the backend.

**Continue** and **Push** are in the header of the open run and in **Shared runs**, which
lists every run folder in `runs/` (yours and pulled ones) with search. Each opens a dialog
where you type your name; names are never remembered, because club members share
computers and every run must be credited to whoever made it. Push commits with the fixed
message `run: <run>`, plus an optional one-line note (`run: <run> — <note>`); no AI writes
commit messages. Pulled runs offer only **Continue as mine**. See “Shared run history” in
the orchestration README.

Vite forwards `/api/*` to http://127.0.0.1:8000 for both dev and preview. No CORS
configuration or separate frontend environment variables are needed locally.
A production static server would need the equivalent proxy; no deployment is set up.

## What happens

Send POSTs the prompt to `/api/tasks/stream` with the selected chat ID and a new run ID. The response is
newline-delimited JSON. `backendWorkflow.ts` decodes lines incrementally, including
UTF-8 characters split across HTTP chunks. `App.tsx` appends log events and displays
the final-answer event. There are no separate stage/status events or status panels.

The log shows the same application activity printed by the backend: setup, model
requests/responses, tool calls/results, waiting messages, errors, and cleanup.
Long details are expandable. Captured QEMU UART text is displayed inline immediately
after its tool result, separately labeled from emulator diagnostics. This capture
arrives as a block after the observation window, not one character at a time.
A completed observation does not automatically mean the firmware passed a test.
Reading older entries pauses auto-follow until you scroll back near the bottom.

Send is disabled while a request is active. Stop calls the backend Stop endpoint
and waits for cleanup. Closing/unmounting the page aborts the stream, which cancels
the server run. QEMU child processes are stopped; a compiler already running in
its worker thread is allowed to finish before the shared workspace is released.
The backend also rejects another active run from a second tab or curl client.
Errors stay in the log; no final answer is invented for failed or stopped runs.

Gemini calls, file writes, compilation, and QEMU are real. Physical flashing remains
simulated; no Pi or FPGA is contacted. Generated files remain in
`src/orchestration/workspaces/` across all chats. Switching chats does not restore
old files. Sessions, prompts, answers, and logs persist in the backend SQLite file
`src/orchestration/data/conversations.db`. Install the updated Python requirements;
there is no separate database to install. A follow-up uses the selected chat's
saved ADK context; a new chat has separate context but shares the files.

The sidebar title is the run's short description. Select any run to reload its
history, or expand a turn's Steps to inspect earlier tool/QEMU output. Deleting a run
(trash icon in the header, confirmed in a dialog) removes its conversation and its
folder in `runs/`. Switching chats
during a run keeps it running; the composer stays disabled until that run ends.
Closing/reloading the streaming tab stops the run, preserving its logs. There is
no automatic retry, retention limit, or context compaction.

## Checks

```sh
npm run typecheck
npm run build
npm test
```

Tests verify stream decoding, events before EOF, request errors, Stop targeting,
chat API calls, follow-up IDs, history/stream merging without duplicate logs, push
notes, and (`steps.test.ts`) the Steps summary, log classification, and run-name /
commit-message previews that mirror the backend rules.

Source layout: `App.tsx` (state, sync, sidebar, runs view), `Turn.tsx` (one turn),
`Dialogs.tsx` (new run, continue, push, delete), `steps.ts` (pure log summarizing),
`ui.tsx` (icons, chips, dates, theme, dialog shell, ⋯ menu, toasts), `styles.css` (colour
tokens for both themes at the top, screen-size rules at the bottom). `ui.test.ts` checks the
date formats.
