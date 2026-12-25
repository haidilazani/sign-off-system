# Sign-off System

Four small AI systems behind one local, encrypted dashboard. You add PDFs in a browser on your own computer, a model on the same computer reads them, and nothing is sent to an AI provider.

**This is a concept build. Do not put real sensitive data in it.** It has not been independently audited or penetration tested. It has never been run with a real model or a live website.

## Layout

It is a star. The hub in the middle holds the keys, the encrypted vault and the job queues. Each of the four subsystems is a separate process that talks only to the hub. If one stops, the others keep working, but all of them need the hub. Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

| Folder | What it does |
|---|---|
| [hub](hub/README.md) | Dashboard, a screen for each system, one owner account and encrypted storage. Runs the four below |
| [task-1-guidelines-bot](task-1-guidelines-bot/README.md) | Answers questions from PDFs and gives the page |
| [task-2-file-extraction](task-2-file-extraction/README.md) | Turns a PDF into a checked table row |
| [task-3-report-drafter](task-3-report-drafter/README.md) | Turns a row into a Word report, checked by code and a model |
| [task-4-prospect-research](task-4-prospect-research/README.md) | Reads public company sites and drafts openings for approval. Sends nothing |

## Run it on macOS

Run these from this folder. First, once:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r hub/requirements.txt -r task-1-guidelines-bot/requirements.txt -r task-2-file-extraction/requirements.txt -r task-3-report-drafter/requirements.txt -r task-4-prospect-research/requirements.txt
```

### Without a model

```
source .venv/bin/activate
python tools/demo_hub.py
```

Open the whole address it prints, including the `#key=...` part. Make up a username and a password of at least 10 characters. Press **Add PDFs**, choose `task-2-file-extraction/samples/site_investigation.pdf`, then open **Document Q&A** and ask "What is the depth to groundwater?". Ctrl+C stops the demo and deletes what it stored.

The hub, the encryption and the subsystems are real. The model is a small stand-in that knows the sample PDFs and answers by quoting them, so it says nothing about how good answers will be.

### With a local model

1. Install [Ollama](https://ollama.com) yourself.
2. Turn its cloud features off. Put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json` (or set `OLLAMA_NO_CLOUD=1`), then restart Ollama.
3. Download a model with `ollama pull <model>`.
4. Raise Ollama's context size to about 16k. Its default on a 16 GB machine is too small ([how](hub/README.md#run-it-with-a-local-model)).
5. Make the settings file, and put the name shown by `ollama list` in `PRIMARY_MODEL` and `CHECKER_MODEL`:
   ```
   cp hub/.env.example hub/.env
   ```
6. Start the hub and open the address it prints:
   ```
   source .venv/bin/activate
   cd hub
   python -m secure_hub
   ```

Settings, security and troubleshooting are in [hub/README.md](hub/README.md).

## Limits

- Not audited or penetration tested. Not ready for real sensitive data.
- Never run with a real model or a live website. The tests and the demo use stand-ins.
- Only tested on macOS with Python 3.14.
- One account only. Nobody else can sign in, and there are no limited accounts.
- A forgotten username or password, or a damaged `key.json` means the data is gone. Back up the vault folder, `~/.sign-off-system/vault`.
- Closing or reloading the tab does not lock the vault. Press **Lock**, or wait for the auto-lock (15 minutes by default).
- Downloaded files are not encrypted.
- Use a browser profile without extensions. Extensions can read the page.
- Keep FileVault on.
- If you test with a cloud AI assistant, use made-up data only. What the assistant reads leaves your computer.
- A task folder run on its own writes plaintext to disk. Use made-up data only.
- Prospect research is the only part that uses the internet. It stays off until you set `RESEARCH_ALLOW_INTERNET=1`. Once on, its sandbox also lets it reach your local network.
- Outside macOS there is no OS sandbox. On Windows the subsystem memory limit does not apply.

## Using one task on its own

Each `task-*` folder is complete, including its `.gitignore`, and runs on its own. To make it a separate repo, copy it out of this folder, then run `git init` inside the copy. Check with `git status` that `.env` is not listed before the first commit. To run under the hub, a task folder has to sit next to `hub/` and `shared/` under its original name.

## Working on the code

- Code used by every task lives in `shared/kcommon`. Edit it there, then run `python tools/sync_shared.py` to update the copies.
- The hub's page is written in `hub/ui` (React, Tailwind and the free, MIT-licensed components of [UI Stacks](https://uistacks.dev)). The hub serves the built files in `hub/secure_hub/static`, so running it needs no Node. After a change: `cd hub/ui`, `npm ci --ignore-scripts`, `npm run build`.
- `python tools/test_all.py` runs every test. The page itself has no automated tests.
- `python tools/dry_run.py` runs Tasks 2 and 3 on the samples with a stand-in model. Nine sample PDFs become nine table rows and six Word reports, in plain files under `dry-run/`.
- `CLAUDE.md` holds the rules and a short code guide for AI coding tools. They can search a map of the code instead of reading every file. It is not in the repo. To make it, run `pip install graphifyy`, then `graphify update .`
