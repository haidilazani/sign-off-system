# Secure hub: architecture and contracts

A concept build. It replaces Telegram and Google with a local, encrypted chat workspace. Documents are
uploaded in a browser on the same computer, processed by four enclosed subsystems with a local model,
and nothing is sent to an AI provider.

## Star-bus

```mermaid
flowchart TB
    B["Browser chat<br/>127.0.0.1 only"] <--> H
    subgraph whole["Enclosed system: one computer"]
        H["Hub<br/>holds the keys, the encrypted vault,<br/>the job queues and the audit log"]
        H <-->|private pipe| S1["Document Q&A<br/>task 1"]
        H <-->|private pipe| S2["Extraction<br/>task 2"]
        H <-->|private pipe| S3["Report drafter<br/>task 3"]
        H <-->|private pipe| S4["Prospect research<br/>task 4"]
        S1 & S2 & S3 & S4 -->|loopback only| M["Local model server"]
    end
    S4 -.->|"public web pages, off by default"| W((Internet))
```

- Every subsystem is its own process. It talks only to the hub, over its own stdin and stdout. There are no
  network ports between them and subsystems cannot reach each other.
- One subsystem crashing, hanging or being stopped leaves the others working. Its jobs wait in the queue.
- The hub is the one part everything depends on. That is the price of a star.

## Security rules

1. **Local only.** Model addresses must be loopback. No proxies, no redirects, no cloud models.
2. **Encrypted at rest.** Everything the hub stores is encrypted. The key comes from the owner's username
   and password and is only ever in the hub's memory.
3. **Least privilege.** A subsystem gets only the bytes one job needs. It never sees the key or the vault.
4. **Enclosed.** On macOS each subsystem runs in an OS sandbox: network limited to the model port, writes
   limited to its own scratch folder, vault unreadable. Elsewhere only the in-process network guard applies.
5. **No content in logs.** No usernames or passwords either. Not in the audit log, the usage log, the terminal or error messages.
6. **Fail closed.** A check that cannot run is a failure, never a pass.
7. **One owner.** Whoever creates the vault has its only account, with full access. There are no roles, no other
   users and no sign-up after the first.

Data location: `HUB_HOME`, default `~/.sign-off-system`, deliberately outside folders that sync to a cloud.

```
HUB_HOME/vault/            encrypted objects, key header, audit.log    (hidden from subsystems)
HUB_HOME/scratch/<name>-<random>/   the only folder subsystem <name> may write; a new one for every start
HUB_HOME/trash/            old scratch folders are moved here, out of reach, and then deleted
```

## Who owns which files

| Part | Files |
|---|---|
| Security core | `hub/secure_hub/{vault,audit,sandbox,relay}.py`, `hub/tests/test_{vault,audit,sandbox,relay}.py`, `shared/kcommon/{llm,netguard}.py`, `shared/tests/test_{llm_local,netguard}.py` |
| Hub | `hub/secure_hub/{__init__,__main__,config,supervisor,workflows,web}.py`, `hub/tests/test_{supervisor,workflows,web}.py`, `hub/{requirements.txt,.env.example,.gitignore}`, `tools/demo_hub.py` |
| UI | source in `hub/ui/`, built into `hub/secure_hub/static/`. The hub serves only `index.html`, `app.js`, `style.css` and `inter.woff2` from there |
| Subsystems | `shared/kcommon/{spoke,notify,tables,settings,usage,__init__}.py`, `shared/tests/test_kcommon.py`, `task-*/`, `tools/{dry_run,test_all,sync_shared}.py`, `tests/` |

`task-*/kcommon/` are copies made by `python tools/sync_shared.py`. Never edit them.

## Contract: security core

### `secure_hub.vault`

```python
class VaultError(Exception): ...          # base; every message is safe to show
class WrongPassword(VaultError): ...       # "Wrong username or password", never which of the two
class Locked(VaultError): ...
class Tampered(VaultError): ...
class NotFound(VaultError): ...
class TooManyAttempts(VaultError): wait_s: float

MIN_PASSWORD = 10

@dataclass(frozen=True)
class KdfParams:                          # Argon2id; tests pass small values
    iterations: int = 3
    lanes: int = 4
    memory_kib: int = 131072

class Vault:
    def __init__(self, folder: Path, kdf: KdfParams = KdfParams(), clock=time.time): ...
    exists: bool                          # properties
    unlocked: bool
    owner: str | None                     # the username as typed at create; None while locked
    def create(self, username: str, password: str) -> None    # leaves it unlocked; refused when a vault exists
    def unlock(self, username: str, password: str) -> int     # failed attempts since the last success
    def change_password(self, current: str, new: str) -> None # needs an unlocked vault, which stays unlocked
    def lock(self) -> None
    def derive_key(self, label: str) -> bytes          # 32 bytes, HKDF from the data key
    def put(self, kind: str, data: bytes, meta: dict | None = None) -> str   # id: 32 hex chars
    def get(self, obj_id: str) -> bytes
    def info(self, obj_id: str) -> dict                # meta plus "id", "kind", "created" (float)
    def list(self, kind: str | None = None) -> list[dict]    # info dicts, oldest first
    def update(self, obj_id: str, *, data: bytes | None = None, meta: dict | None = None) -> None  # meta merges
    def delete(self, obj_id: str) -> None              # a missing id is not an error
    def damaged(self) -> list[str]                     # ids of objects that can no longer be read
```

One damaged object must not take the vault down: `list` skips it, unlock still works, `damaged()` reports
it and `delete` removes it. `get`/`info` on it still raise `Tampered`.

Argon2id derives a key-encryption key that wraps a random data key. Its input is the length of the username
(4 bytes, big-endian), the username (NFC, spaces around it removed, casefolded, NFC) and the password (NFC), so
capitals in the username do not matter and a wrong username fails exactly like a wrong password. A username has
1 to 64 characters, none of them control or invisible format characters. A password has at least 10 characters
and at most 1024 bytes. `key.json` (version 2) holds the KDF settings, salt, nonce and one seal over the data key
and the username as typed, filled up to a fixed length. So neither the username nor its length shows on disk.

`change_password` checks the current password through the same attempt counter and wait as `unlock`, then seals the
same data key with a new salt and replaces `key.json` atomically. After a crash the file opens with the old or the
new password. Objects are not encrypted again, so an older copy of `key.json` still opens the vault with the older
password.

Each object has its own random key,
wrapped by the data key. AES-256-GCM, fresh nonces, associated data binds each ciphertext to its object id
and part so files cannot be swapped. File names on disk are random ids. Meta is encrypted too. Writes are
atomic, files 0600, folders 0700. `list`/`info` must not decrypt object data. Thread-safe. Repeated wrong
attempts cause a growing wait that survives a restart. Malformed or altered files raise `Tampered`.

### `secure_hub.audit`

```python
class AuditLog:
    def __init__(self, path: Path, key: bytes): ...
    def record(self, event: str, **fields) -> None     # ids, names, counts. Never content
    def verify(self) -> tuple[bool, str]               # HMAC chain; detects edits and removed lines
```

### `secure_hub.sandbox`

```python
def available() -> bool        # macOS sandbox-exec works. A failed or timed-out probe is not cached
def wrap(argv: list[str], *, model_ports: list[int], readable: list[Path], writable: list[Path],
         hidden: list[Path], internet: bool = False) -> list[str]     # argv unchanged when not available()
```

Profile:
- Network denied except outbound to `localhost:<model port>`; with `internet=True` also remote hosts and
  DNS, still no other localhost port.
- **Reading file contents is denied by default.** Allowed: the operating system and Python installation
  folders that the profile itself lists, plus `readable` and `writable`. `hidden` wins over both.
- Writes denied except `writable` and `/dev/null`. A subsystem cannot remove or replace a `writable`
  folder itself.
- Inspecting other processes (arguments, environment, `process-info`) is denied.
- Paths that are, or pass through, a symlink below the hub home are refused, so a planted link cannot widen
  the profile.

### `secure_hub.relay`

```python
class ModelRelay:
    def __init__(self, upstream_base_url: str, models: set[str]): ...   # upstream must pass local_problem
    def start(self) -> str          # base URL for subsystems: http://127.0.0.1:<port>/v1
    port: int
    def stop(self) -> None
```

Subsystems never reach the model server, which can also download and upload models. They reach this relay,
which forwards only `POST /v1/chat/completions` and `POST /api/show` for the configured models, rebuilds the
request from known fields, refuses cloud and `remote_host` models itself, follows no redirects, uses no
proxy and limits sizes.

### `kcommon.netguard`

```python
class NetworkBlocked(OSError): ...
def lock_down(*, allow_internet: bool = False) -> None
```

Without internet, connecting, sending to or resolving anything that is not loopback raises
`NetworkBlocked`. With internet it does nothing. It guards against mistakes and well-behaved libraries;
the OS sandbox is the real boundary.

### `kcommon.llm` (local only)

`def local_problem(base_url: str, model: str) -> str` returns "" or why it is not allowed: host is not
`localhost`/loopback IP, URL holds credentials, not http(s), or the model name ends in `:cloud` / `-cloud`.
`chat` raises `SettingsError` naming the slot for any configured slot with a problem, before any request.
The real transport uses `httpx.Client(trust_env=False, follow_redirects=False)` and first asks
`<origin>/api/show` whether the model has `remote_host` or `remote_model` (Ollama); if so, `SettingsError`.
No answer or a 404 from that call means "not Ollama" and is fine. Public names otherwise unchanged.

## Contract: bus (hub and subsystem)

UTF-8 JSON, one object per line, over the subsystem's stdin and stdout. Binary is base64. Max line 64 MiB.

```
subsystem starts   {"ready": "extraction", "ops": ["extract"]}
hub -> subsystem   {"id": "j1", "op": "extract", "data": {...}}
success            {"id": "j1", "ok": true, "data": {...}}
failure            {"id": "j1", "ok": false, "error": "safe text", "retry": true}
```

`ping` is always supported. EOF on stdin means exit.

### `kcommon.spoke`

```python
class JobError(Exception):
    def __init__(self, message: str, retry: bool = False): ...
def serve(name: str, handlers: dict[str, Callable[[dict], dict]], *, allow_internet: bool = False) -> int
```

`serve` keeps the real stdout for the protocol and points `sys.stdout` and file descriptor 1 at stderr, so
a stray `print` cannot corrupt the stream; calls `netguard.lock_down`; then answers jobs one at a time.
`LLMError` becomes `retry: true`; `SettingsError` and `JobError` keep their message; any other exception
reports its type name only. No traceback reaches the hub.

`kcommon.settings` skips loading `.env` when `KCOMMON_NO_DOTENV` is set, so a subsystem run by the hub
sees only what the hub passes.

### Subsystem operations

Nothing a subsystem receives or produces may be written to disk, except the report drafter's short-lived
temporary folder inside `DATA_DIR`, removed before it replies. In particular no `questions.csv`, no chunk
database and no result tables. `usage.csv` (counts only) is fine.

| Subsystem, `python -m` | Op | Data in | Data out |
|---|---|---|---|
| `guidelines_bot.spoke` | `chunk` | `name`, `pdf_b64` | `doc` (stem), `pages`, `empty_pages`, `chunks`: `[{page, text}]` |
| | `ask` | `question`, `documents`: `[{doc, chunks: [{page, text}]}]` | `text` (as shown, with any warning), `found`, `cites`: `[{doc, page}]`, `warning`, `model` |
| `file_extraction.spoke` | `extract` | `name`, `pdf_b64` | `row`: the columns of `kcommon.records.COLUMNS` (`file_link` empty) |
| `report_drafter.spoke` | `report` | `row` | `status` (Final, Needs review, FAILED), `note`, `files`: `[{name, content_b64}]` |
| `prospect_research.spoke` (internet) | `research` | `url`, `name` | `row`: the prospect columns, `skipped`: `[{url, reason}]` |

## Contract: hub

Folders and module of each subsystem: `guidelines` = `task-1-guidelines-bot`, `extraction` =
`task-2-file-extraction`, `reports` = `task-3-report-drafter`, `research` = `task-4-prospect-research`.

**Config** (`hub/.env`, real environment wins): `HUB_HOME`, `HUB_PORT` (8765), `IDLE_LOCK_MINUTES` (15),
`RESEARCH_ALLOW_INTERNET` (0), `CONTACT`, `MAX_OUTPUT_TOKENS`, and `{PRIMARY,FALLBACK,CHECKER}_{BASE_URL,API_KEY,MODEL}`
with base URLs defaulting to `http://127.0.0.1:11434/v1`. The hub refuses to start on a model setting for
which `kcommon.llm.local_problem` (imported from `shared/`) returns a reason.

**Fail closed.** On macOS, if the sandbox is not available the hub starts no subsystem and says why, unless
`ALLOW_NO_SANDBOX=1`. Other systems have no OS sandbox here and run with a plain warning. One hub per
`HUB_HOME` (a lock file). Old scratch folders are removed when the hub starts and before every
sandbox profile is built, which is always for a new folder. Each subsystem has its own
`ModelRelay` for every distinct model base URL, so none can use up another's connections; it gets only relay URLs.
A subsystem using more than 1.5 GB of memory is killed and that job is not retried (macOS and Linux).
A subsystem the user stopped stays stopped until the user starts it.

**Replies are untrusted.** Check them before taking any lock: at most 2 report files of 10 MB with safe
names, only the known row and prospect columns with bounded text, bounded chunk, cite and skip counts and
message length, no `NaN`/`Infinity`. Any error while handling a reply fails that job; it never stays
half-queued.

**Supervisor.** One worker thread and queue per subsystem, so a slow one never blocks another. Command:
`[sys.executable, "-B", "-m", module]` in the task folder, wrapped by `sandbox.wrap`. The environment is
built from scratch (PATH, locale, what Windows needs to start Python, `PYTHONUTF8`, `KCOMMON_NO_DOTENV=1`,
`DATA_DIR` and `TMPDIR`/`TEMP`/`TMP` = its scratch folder, model settings, `CONTACT`), never a copy of the hub's.
stderr goes to `DEVNULL`. A job that runs too long kills the process. A dead process restarts after 1, 2, 4
... 60 seconds. Garbage or oversized output from a subsystem counts as a crash and never crashes the hub.
Scratch folders are deleted after every stop, and leftovers when the hub starts. States: `starting`, `up`,
`down`, `stopped` (by the user), `disabled`.

**Workflows.** Vault kinds: `document`, `chunks`, `row`, `report`, `message`, `job`, `prospect`. Jobs hold
ids, not content; the payload is read from the vault when the job is sent.

1. Upload: must start with `%PDF-`, at most 20 MB, same SHA-256 twice is refused. Queues `chunk` and `extract`.
2. `extract` done: store the row, post a summary with flags; status OK queues `report`.
3. `report` done: store the files, post status and downloads.
4. Question: queue `ask` with all chunks. No indexed document: say so without a job.
5. Research: only when allowed by config; otherwise say it is off.
6. A retryable failure is tried 3 times, then marked failed with a message; the user can press retry.
7. Delete document: removes it, its chunks, row, report files, jobs and the messages about it.
8. Lock: kill the subsystems, drop the keys; unfinished jobs stay in the vault and run after the next unlock.
9. Auto-lock waits for running jobs at most 5 minutes beyond the idle time, then locks regardless.
10. Clearing the chat also removes stored research results.
11. Changing the password keeps the session, the subsystems and the jobs as they are. Audit event:
    `account.password_changed`, without fields.

**Web.** Starlette and uvicorn, bound to `127.0.0.1` only, access log off, server header off.
`create_app(hub)` is the factory; it makes `app.state.launch_key`. **No cookies**: browsers share them across
every port of `127.0.0.1`.
- The terminal prints `http://127.0.0.1:<port>/#key=<launch key>`. Create and unlock need that key in
  `X-Launch-Key` (403 otherwise), so another local user or program cannot claim or lock out the vault.
- Create and unlock return a session `token`. Every other `/api/` request, GET included, needs it in
  `X-Session-Token` (401 otherwise). The page keeps it in memory only, so a reload asks to unlock again.
  One session at a time.
- `Host` must be `127.0.0.1:<port>` or `localhost:<port>`; non-GET requests, when they send `Origin` or
  `Sec-Fetch-Site`, must be same-origin.
- Bodies are size-limited while streaming. Idle means no user action (polling does not count). Headers on
  every response: CSP `default-src 'none'; script-src 'self'; style-src 'self'
  'sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU='; font-src 'self'; img-src 'self' data:;
  connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, `nosniff`,
  `no-referrer`, `no-store`, `X-Frame-Options: DENY`, `Cross-Origin-Opener-Policy` and
  `Cross-Origin-Resource-Policy: same-origin`.
- The hash in `style-src` is that of an empty string. The page's animation library adds an empty `<style>`
  element and fills it from script (CSSOM). A `<style>` with text and every style attribute stay blocked. Never
  add `'unsafe-inline'`.

### HTTP API

Errors are `{"error": "text safe to show"}`.

| Request | Reply |
|---|---|
| `GET /`, `/static/app.js`, `/static/style.css`, `/static/inter.woff2` | the UI |
| `GET /api/state` | `{vault: "none"\|"locked"\|"unlocked", min_password: 10}` |
| `POST /api/vault/create` `{username, password}` | 200 `{token}`, 400 (also when a vault exists), 403 |
| `POST /api/vault/unlock` `{username, password}` | 200 `{token, failed_attempts}`, 400 (no vault yet), 401 (wrong username or password), 403, 429 `{error, wait_s}` |
| `POST /api/account/password` `{current, new}` | 200 `{}` and the session stays valid; 400 for a wrong current password or a new one that does not fit; 401 only for a missing or ended session; 429 `{error, wait_s}` |
| `POST /api/lock` | 200 `{}` |
| `GET /api/overview` | 200 below |
| `POST /api/documents` raw PDF body, `X-File-Name` (URI-encoded) | 201 `{id}`, 409 `{error, id}`, 400, 413 |
| `DELETE /api/documents/{id}` | 200 |
| `POST /api/documents/{id}/retry` | 200 |
| `POST /api/ask` `{question}` (max 2000 characters) | 202 |
| `POST /api/research` `{url}` | 202, 400, 409 when off |
| `DELETE /api/messages` | 200, clears the chat |
| `DELETE /api/damaged` | 200 `{removed}`, deletes objects that can no longer be read |
| `POST /api/subsystems/{name}/stop`, `/start` | 200 |
| `GET /api/files/{id}` | a `document` or `report` as an attachment (the page fetches it and saves a blob) |

```json
{
  "hub": {"account": "Test Owner", "sandbox": true, "research_internet": false, "audit_ok": true,
          "idle_lock_minutes": 15, "damaged": 0},
  "model": {"configured": true, "name": "example-model"},
  "subsystems": [{"name": "guidelines", "label": "Document Q&A", "state": "up", "queued": 0, "detail": ""}],
  "documents": [{"id": "", "name": "a.pdf", "size": 1, "uploaded": 0.0, "indexed": false,
                 "extraction": null, "report": null, "working": ["extraction"], "failed": [],
                 "files": [{"id": "", "name": "a_FINAL.docx"}],
                 "result": {"project_name": "", "report_date": "", "doc_type": "", "confidence": "", "flags": "",
                            "values": [{"name": "Flow", "value": "12.5", "unit": "L/s"}], "report_note": ""}}],
  "messages": [{"id": "", "topic": "question", "role": "user", "source": null, "kind": "info", "text": "",
                "created": 0.0, "files": []}],
  "prospects": [{"id": "", "url": "https://example.com", "created": 0.0, "row": {"company": "", "status": ""},
                 "skipped": [{"url": "", "reason": ""}]}]
}
```

`account` is the owner's username as typed when the vault was made. `result` is null until there is an extracted
row, and when that row is damaged. All its fields are text. An extraction with status `ERROR` has a result too,
with the reason in `flags`. A value that is not `name | value | unit` is given whole as `name`, with empty `value`
and `unit`. `report_note` is empty until there is a report. `prospects` are newest first, at most 50; `row` holds
all prospect columns, as text. Damaged ones are left out. Damaged rows and prospects count in `damaged`.
`topic` is `question` (questions, their answers and failures, and what the hub itself replies to a question),
`research` (requests, results, failures, and the message that research is off) or `document` (everything else).

`extraction` is `OK`, `FLAGGED`, `ERROR` or null. `report` is `Final`, `Needs review`, `FAILED` or null.
`working` and `failed` list subsystem names. `role` is `user`, `hub` or `subsystem`; `kind` is `info`,
`answer`, `warning` or `error`; `source` is a subsystem name or null. Messages are oldest first, the last 200.
`queued` counts waiting and running jobs. Subsystem labels: Document Q&A, Extraction, Report drafter,
Prospect research.

## What this does not protect against

Anyone using your unlocked computer or account. Malware running as you. Plaintext in memory while unlocked.
Downloaded reports, which are ordinary files. Browser extensions that can read pages on 127.0.0.1. The local
model server's own logging. Deleted files that a disk may still hold. It has had no independent audit or
penetration test, and it has no TLS, so it must not be opened to a network as it is.

A subsystem process that outlives a hard-killed hub is not stopped. It cannot reach the folders of a later run, but
keeps what it already had in memory.
