# Sign-off System: working notes for coding agents

A local, encrypted hub with a browser dashboard and one owner account, running four small AI subsystems, one per folder. Concept build. Design and contracts: `docs/ARCHITECTURE.md`; keep it current when a contract changes. Each `task-*` folder must also work on its own, so that it can be copied out as its own repo.

| Folder | Package | Does |
|---|---|---|
| hub | secure_hub | Dashboard and a screen per subsystem, owner sign-in, encrypted vault, audit log, job queues; runs the four as enclosed processes |
| task-1-guidelines-bot | guidelines_bot | Answers from PDFs with page numbers |
| task-2-file-extraction | file_extraction | PDF to a validated table row |
| task-3-report-drafter | report_drafter | Row to Word report, checked twice |
| task-4-prospect-research | prospect_research | Company site to sourced signals to drafts awaiting approval |

## Save tokens
Look things up in the code graph before opening files:
`graphify query "how does X work"`, `graphify outline FILE`, `graphify def NAME`, `graphify callers NAME`.
Refresh after edits: `graphify update .` (local, no model calls). Install: `pip install graphifyy`.

## Layout of each task
README.md, requirements.txt, .env.example, .gitignore, `<package>/` (with `spoke.py`, the hub entry point), `kcommon/` (synced copy, never edit), `tests/`, plus samples where needed. Run modules from the task folder: `python -m <package>.<module>`.

## Hub page: `hub/ui`
React, TypeScript, Tailwind v4 and copied UI Stacks components (free MIT ones only, never Pro or blocks: this repo is public). `src/hub.ts` is the only code that talks to the hub; `src/status.ts` has all status wording; `src/screens/` has one file per screen. Edit there, never in `hub/secure_hub/static/`, which `npm run build` replaces. No `<style>` tags, inline scripts, outside links or fonts: the page's security policy blocks them. Text from documents and websites is only ever shown as React text.

## Shared code: `kcommon` (master in `shared/kcommon`, then `python tools/sync_shared.py`)
- `settings`: `get`, `get_int`, `get_float`, `require`, `data_dir()`, `TASK_ROOT`, `SettingsError`; no `.env` when `KCOMMON_NO_DOTENV` is set (the hub sets it)
- `llm`: local model only. `chat(system, user, label=..., slots=("PRIMARY","FALLBACK"))` returns `Reply`; `chat_json(system, user, PydanticModel, label=...)`; both raise `LLMError` (`BadReplyError` when the model's JSON never fits) and `SettingsError` for a non-local setting (`local_problem`). Calls are counted in `data/usage.csv`. Tests monkeypatch `llm.transport(p, system, user, max_tokens, json_mode) -> Reply`.
- `netguard`: `lock_down(allow_internet=False)`, `NetworkBlocked`
- `spoke`: `serve(name, handlers)`, `JobError`: JSON lines over stdin/stdout
- `tables`: `open_table(name, columns)` gives `.rows()`, `.append(row)`, `.update(key_col, key, changes)`; local CSV
- `records`: columns and statuses of the Task 2 to Task 3 hand-over row, `KeyValue.pack/unpack`, `Record`, `row_to_record`
- `numbers`: `find_numbers`, `to_number`, `same_unit`
- `notify`: `notify(text)` prints, and goes nowhere else
- `usage`: `python -m kcommon.usage`

Hub with a stand-in model: `python tools/demo_hub.py`. Tasks 2 and 3 chain: `python tools/dry_run.py`. All tests: `python tools/test_all.py`.

## Rules (not optional)
1. Public or made-up data only. Label engineering figures "Illustrative". What a cloud coding assistant reads leaves this computer: never open a real vault or real documents.
2. Local only. No cloud models or third-party services, no billing. Only prospect research uses the internet, and under the hub it is off by default.
3. Nothing is sent to an outside person.
4. Under the hub, a subsystem writes no content to disk (the report drafter's short-lived temp folder is the one exception) and never gets the key or the vault. The hub stores only ciphertext.
5. No content, keys or passwords in logs or error messages. Log exception types. Secrets live in `.env`, never in code.
6. The model proposes, code verifies. A model failure or a check that cannot run is never a pass.
7. READMEs say plainly what doesn't work and what hasn't been tested.

## Code style
Python 3.10+, written for Windows, macOS and Linux (pathlib, `encoding="utf-8"`); only tested on macOS. Small modules, short docstrings that say why. No unused options. In `.env.example` put comments on their own line: `KEY=   # note` makes the note the value.
