# Secure hub

A dashboard in your browser for working with PDFs on your own computer. It stores everything encrypted, runs four subsystems as separate enclosed processes, and uses only a model server on the same computer.

**Concept build. Not ready for real sensitive data.** It has had no independent audit or penetration test. It has never been run with a real model or a live website. It has only been tested on macOS with Python 3.14.

## How it fits together

The hub is the centre of a star. It holds the keys, the encrypted vault and a job queue for each subsystem. The four subsystems (Document Q&A, Extraction, Report drafter, Prospect research) are separate processes that talk only to the hub, over their own stdin and stdout. If one crashes or you stop it, its jobs wait and the others carry on. If the hub stops, everything stops. Details: [../docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

## Setup

The hub needs the whole project: `shared/` and the four `task-*` folders beside it, with all their requirements in one environment. From the project root:

```
source .venv/bin/activate
```

If there is no `.venv` yet:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r hub/requirements.txt -r task-1-guidelines-bot/requirements.txt -r task-2-file-extraction/requirements.txt -r task-3-report-drafter/requirements.txt -r task-4-prospect-research/requirements.txt
```

## Try it without a model

From the project root:

```
python tools/demo_hub.py
```

Open the whole address it prints, including the `#key=...` part. Everything is real except the model: a small stand-in that knows the PDFs in `task-2-file-extraction/samples` and answers questions by quoting a sentence. Do not judge quality by it. The demo stores its data in a temporary folder, which is deleted when you stop it with Ctrl+C.

## Run it with a local model

These steps were written for an M1 Pro with 16 GB. No real model has been tried, so none is recommended.

1. **Install [Ollama](https://ollama.com).** The project does not install it.
2. **Turn Ollama's cloud features off.** Put this in `~/.ollama/server.json`. If the file exists, add the line to it.
   ```json
   {"disable_ollama_cloud": true}
   ```
   Or set `OLLAMA_NO_CLOUD=1`. The Ollama app does not see variables set in your terminal, so for the app use `launchctl setenv OLLAMA_NO_CLOUD 1`. Restart Ollama. Its log then shows `Ollama cloud disabled: true`.
3. **Download a model.** Run `ollama pull <model>`, then `ollama list` to see its exact name. It has to fit in memory along with macOS and your browser.
4. **Raise the context size.** On machines with less than 24 GB of video memory, Ollama uses 4k tokens by default. A long document or a website is more than that, and the extra text may be dropped. Set about 16k with the slider in the Ollama app's settings, or start the server yourself:
   ```
   OLLAMA_CONTEXT_LENGTH=16384 ollama serve
   ```
   16k is an estimate from the hub's input limits and is not tested. A larger context uses more memory.
5. **Make the settings file**, from the project root:
   ```
   cp hub/.env.example hub/.env
   ```
   Put the model name in `PRIMARY_MODEL`. Put a second model in `CHECKER_MODEL` if you have one, so that reports are not checked by the model that wrote them. Two models may not fit in memory together, which makes checking slower.
6. **Start the hub:**
   ```
   cd hub
   python -m secure_hub
   ```
   Open the address it prints. Ctrl+C stops the hub and locks the vault.

## First use

1. **Create the owner account.** Choose a username and a password of at least 10 characters. This also creates the vault. Longer is better: the password is what protects your files if the disk is copied. Several unrelated words work well. There is no reset. Do not let the browser save it.
2. **Add PDFs** with the button on the Dashboard or in Documents, or drop them anywhere on the page. Up to 20 MB each. The same file is not added twice. Each PDF is indexed, then its key facts are extracted. A report is drafted only if every extraction check passes.
3. **Ask** in Document Q&A. Answers name the document and page. Open the page and check.
4. **Look at the results.** Extraction shows the facts of each PDF and what to check by hand. Report drafter shows how each report did in its checks. Download files there or in Documents. A downloaded file is no longer encrypted.
5. **Turn subsystems on or off** with the switches on the Dashboard, or at the top of each subsystem's own screen. One you turned off stays off until you turn it on. Prospect research can only be allowed in the settings file.
6. **Lock** when you are done.

There is only one account. It has full access, and nobody else can sign up or sign in. Capitals in the username do not matter, and neither do spaces before or after it. If you sign in wrongly, the page does not say whether the username or the password was wrong.

Closing or reloading the tab does **not** lock the vault. The **Lock** button does, and so does the auto-lock: 15 minutes by default without an action such as a question, upload or download. Reading does not count. A running job can delay it by up to 5 minutes. Unfinished jobs run after the next unlock. A reloaded page asks for the username and password again, and only one session is open at a time.

A job that fails for a passing reason is tried 3 times. After that, press **Retry** on the document, or ask the question again.

## Settings

Settings are read from `hub/.env` at start. Real environment variables win over the file. Put comments on their own lines.

| Setting | Default | Meaning |
|---|---|---|
| `PRIMARY_MODEL` | empty | Main model, as named by `ollama list` |
| `CHECKER_MODEL` | empty | Second opinion on reports and drafts. If empty, the fallback or main model gives it |
| `FALLBACK_MODEL` | empty | Used when another model fails |
| `PRIMARY_BASE_URL`, `CHECKER_BASE_URL`, `FALLBACK_BASE_URL` | `http://127.0.0.1:11434/v1` | Must be this computer |
| `PRIMARY_API_KEY`, `CHECKER_API_KEY`, `FALLBACK_API_KEY` | empty | Only if your local server asks for one |
| `MAX_OUTPUT_TOKENS` | 4000 in `.env.example`, 2000 if not set | Longest answer. Raise it if answers are cut off |
| `HUB_HOME` | `~/.sign-off-system` | Where the vault lives. Keep it out of folders that sync to a cloud |
| `HUB_PORT` | 8765 | Port of the web page |
| `IDLE_LOCK_MINUTES` | 15 | Auto-lock time, 1 to 1440 |
| `ALLOW_NO_SANDBOX` | 0 | macOS only. 1 runs subsystems even if the sandbox does not work. Less safe |
| `RESEARCH_ALLOW_INTERNET` | 0 | 1 turns prospect research on |
| `CONTACT` | empty | Shown to websites that research reads, such as an email address |

The hub does not read the `.env` files in the task folders.

## Back up your vault

The vault is `~/.sign-off-system/vault`, or `vault` inside your `HUB_HOME`. The file `key.json` in it holds the data key, locked with your username and password.

**If you forget the username or the password, or `key.json` is lost or damaged, the data is gone.** There is no recovery.

To back up, stop the hub and copy the whole `vault` folder to a drive you control. To restore, stop the hub and put the folder back.

## Change your password

Open **Account** in the page. Type the current password and the new one. You stay signed in. The username cannot be changed.

- An old backup still opens with the old password. Keep that password for as long as you keep the backup.
- The stored files are not encrypted again. Someone who has an old copy of `key.json` and knows the old password can still open the vault, also what you add later. If you think that has happened, a new password is not enough: save what you need, start a new vault in another `HUB_HOME` and add your documents again.
- If the change is interrupted, either the old or the new password works. Try both. The tests only simulate this. A real power cut has not been tried.

## Security measures

**Stored data**
- Documents, extracted text, rows, reports and chat messages are encrypted with AES-256-GCM, and so are their file names. Each item has its own key, and files on disk have random names.
- Not hidden: how many items there are, their sizes and times, and the audit log.
- The key comes from your username and password through Argon2id. It is held only in the hub's memory and dropped on lock.
- The username is stored encrypted, so it cannot be read from the files.
- Three wrong attempts start a growing wait, up to 5 minutes, which survives a restart. Wrong attempts to change the password count too.
- Altered files are detected. A chained audit log shows edited or removed lines. It records ids, subsystem names and counts, never content.

**The model**
- Addresses must be on this computer. Proxies and redirects are not used.
- Model names ending in `:cloud` or `-cloud`, and models that Ollama says run remotely, are refused.
- Subsystems never reach the model server itself. A relay in the hub passes on only chat and model-check requests for your configured models.

**Subsystems**
- Each is its own process with no network ports to the others.
- On macOS each runs in a sandbox. It can connect only to the relay (research also to the internet), write only to its own scratch folder, and read only the system, Python and its own code. It cannot read the vault, the project's `.env` files, or the data folders used in standalone mode. It cannot start other programs.
- What a subsystem sends back is checked and size-limited. One that crashes, hangs or uses over 1.5 GB is killed and restarted.

**The web page**
- Served on `127.0.0.1` only. Creating or unlocking a vault needs the key in the printed address, so keep that address to yourself.
- No cookies. The session token lives in the page's memory.
- Requests from other sites are refused, and a strict content security policy is set.

## What it does not protect against

- Anyone using your unlocked computer or account, and malware running as you.
- Plaintext in memory while the vault is unlocked. Memory can be written to disk by the system, so **keep FileVault on**.
- A subsystem process left running after the hub is hard-killed. It is not stopped. It cannot reach the folders a later run creates, but keeps whatever it already had in memory. Restart the computer if you think one is left.
- **Browser extensions**, which can read the page. Use a browser profile without any.
- **Downloads**, which are ordinary unencrypted files. Delete them when you are done.
- One short exception to encryption at rest: while a report is being checked, it sits unencrypted in a `HUB_HOME/scratch/reports-…` folder. It is removed before the report is returned. After a hard stop, it stays until the hub next starts. If a scratch folder cannot be emptied, the hub warns you and does not start that subsystem.
- The model server, which sees your text in plain form and may log it. The sandbox is around the subsystems, not around the hub or the model server.
- A local program that forwards to a cloud service. The hub checks the address, the model name and what Ollama reports. It cannot tell what another server does with the text.
- Someone with a copy of your vault guessing the username and password offline. The growing wait does not apply there. Only a long password helps.
- Someone deleting stored files, or putting back older copies. The hub may not notice.
- Deleted files that the disk may still hold.
- Network exposure. There is no TLS. Do not forward the port or open it to a network.
- Other systems. Only macOS has the OS sandbox. On Windows and Linux nothing stops a subsystem reading your files, and there is only a network guard inside the Python process, which research does not get. On Windows the 1.5 GB memory limit does not apply either.
- The future of the sandbox. It uses `sandbox-exec`, which Apple marks as deprecated.

If you test this with a cloud AI assistant, **use made-up data only**. What the assistant reads leaves your computer.

## Prospect research

It is off by default because it is the only part that uses the internet. Set `RESEARCH_ALLOW_INTERNET=1`, restart the hub, then open **Prospect research**. The subsystem gets the address you type and nothing from your documents. The website sees your requests, and `CONTACT` if you set it. The result appears on the same screen. **Clear history** on the Dashboard or in Document Q&A also deletes research results. Nothing is sent to anyone.

The program refuses private and local addresses. The macOS sandbox does not: it lets this one subsystem reach your local network as well as the internet. A subsystem that had been taken over could use that.

## Troubleshooting

| What you see | What to do |
|---|---|
| `Not started: Another hub is already running with this HUB_HOME` | Stop the other hub |
| `Not started: The PRIMARY model setting is refused` | Use a `localhost` or `127.0.0.1` address and a model that runs locally |
| `address already in use` | Set another `HUB_PORT` |
| The page says to open the address from the terminal | Copy the whole address, including `#key=...`. It changes at each start |
| `No local model is configured` | Set `PRIMARY_MODEL` in `hub/.env` and restart the hub |
| `provider returned HTTP 502` or `could not reach the provider` | Check that Ollama is running. One answer must arrive within 5 minutes, so a smaller model may help |
| `provider returned HTTP 404` | The model name does not match `ollama list` |
| `answer was cut off` or `empty answer` | Raise `MAX_OUTPUT_TOKENS` |
| `did not return valid JSON`, or values are often missed | Check the context size (step 4), or try another model |
| `the macOS sandbox is not working` | Start the hub from a normal terminal. `sandbox-exec` does not work inside another sandbox |
| A subsystem stays **Down** | The hub discards its error output. Run it by hand, for example `cd task-2-file-extraction` then `python -m file_extraction.spoke < /dev/null`. A missing package shows there |
| `used too much memory` | That job went over 1.5 GB and is not retried |
| `scratch folder could not be emptied` or `could not be emptied and may hold plaintext` | Delete that subsystem's folders in `HUB_HOME/scratch` and `HUB_HOME/trash` by hand, then lock and unlock |
| The vault's key file was altered or damaged | Restore your backup |
| Items can no longer be read | Restore your backup, or press **Remove damaged items** |

## Tests

From the project root, `python tools/test_all.py` runs every test. For the hub alone, run `python -m pytest -q tests` in this folder.
