# Drop-a-file extraction

Drop a PDF into a folder. You get one checked row in a table and a message in the terminal.

1. The watcher finds a new PDF in a folder on your computer.
2. It reads the text. A model on your own computer copies out the project name, report date, document type and 3 to 5 values with units.
3. Code checks every answer against the PDF text. Anything doubtful is flagged. Nothing is corrected or filled in.
4. One row is written to a local CSV.
5. A message says what was processed and what was flagged.

All sample documents are made up and labelled "Illustrative".

## Two ways to run it

| | Standalone (this folder) | Under the hub |
|---|---|---|
| You use it from | a folder and the terminal | a chat page in your browser |
| PDFs and results are | **plain files on disk** | stored encrypted by the hub |
| Enclosed | no | its own process, sandboxed on macOS |

**Standalone mode writes plaintext to disk. It is for made-up data only.**

## Setup

Needs Python 3.10 or newer. Run everything from this folder.

Windows (PowerShell):

```
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

If PowerShell blocks the activate script, run `.venv\Scripts\activate.bat` in Command Prompt instead.

macOS or Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Local model

Only a model server on this computer is used. Cloud models and addresses on other machines are refused. These steps use [Ollama](https://ollama.com), which you install yourself.

1. Turn its cloud features off. Put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json` (or set `OLLAMA_NO_CLOUD=1`), then restart Ollama.
2. Download a model with `ollama pull <model>`. `ollama list` shows its exact name.
3. Raise the context size to about 16k, with the slider in the Ollama app's settings or `OLLAMA_CONTEXT_LENGTH=16384`. Below 24 GB of video memory the default is 4k, too small for a long document.
4. Put the model name in `.env` as `PRIMARY_MODEL`. `FALLBACK_MODEL` is optional.

No real model has been tried, so none is recommended. Another local server with an OpenAI-compatible API should work but is untried. The program cannot tell whether such a server passes your text on.

## Quick start

1. Set up the model as above.
2. Copy a PDF from `samples/` into `inbox/`.
3. Run `python -m file_extraction.watch --once`.
4. Open `data/extractions.csv`. The message appears in the terminal.

To keep watching, run `python -m file_extraction.watch`. It checks every `POLL_SECONDS` (default 120) until you press Ctrl+C. To watch another folder, set `INBOX_DIR` in `.env`.

Standalone, the PDFs stay in the inbox, the results go to `data/extractions.csv`, and `data/seen.json` notes which files are done. All are plain text or plain files. Keep the folder out of places that sync to a cloud.

## Under the hub

This folder is also one of the four subsystems of an encrypted local hub. In the full project it sits next to `hub/`, and the hub runs it as `python -m file_extraction.spoke`. See [the hub README](../hub/README.md) (the link works inside the full project).

Under the hub:

- It gets one PDF at a time and returns one row. It talks only to the hub, over stdin and stdout.
- It does not read this folder's `.env`, `data/` or `inbox/`. Model settings come from `hub/.env`.
- It writes no document content to disk. The hub stores the row encrypted and shows it in the chat.
- On macOS it runs in an OS sandbox.
- A row with status OK goes on to the report drafter.

The hub is a concept build and is not ready for real sensitive data.

## How it checks

| Check | If it fails |
|---|---|
| Project name appears in the document | flag |
| Report date is a full date found in the document. Stored as YYYY-MM-DD | flag. 03/04/2026 has two readings, so it is flagged and never guessed |
| Document type is one of the five in `doc_types.py` | flag |
| Every required value for that type is there | flag that names the missing value |
| 3 to 5 values, none repeated | flag |
| Unit is allowed for the value. Other spellings of the same unit are fine (l/s, RPM, kN/m² for kPa, sq m); nothing is converted | flag |
| The number is in the text, next to that unit | flag |
| Counts, and values that share a unit, have the right label nearby | flag |
| A strength labelled "specified", "required" or "design" is not taken as the measured one | flag |
| The model said it was unsure | flag, even if all other checks pass |

| `status` | Meaning | `confidence` | `report_status` |
|---|---|---|---|
| OK | every check passed | high | PENDING, so a report can be drafted |
| FLAGGED | read, but a person must look | low | SKIPPED |
| ERROR | the PDF cannot be read, and `flags` says why | empty | SKIPPED |

In standalone mode:

- **Same file twice:** each row holds the SHA-256 of the file. The same content adds no second row, even under a new name.
- **Run a file again:** delete its row. It is processed at the next check.
- **Model not available:** no row is written. The file waits and is retried, after 2 minutes at first and up to an hour later. You are told once. `--once` retries straight away.

To add a document type, edit `file_extraction/doc_types.py`. The prompt and the checks both read that file.

`--once` ends with code 0 if all is done, 1 if something is still waiting and 2 if a setting is wrong.

## Samples

`python -m file_extraction.make_samples` writes nine files to `samples/`, plus `expected.json` with the correct answers.

| File | Layout | Expected |
|---|---|---|
| site_investigation.pdf | tables | OK |
| equipment_report.pdf | paragraphs | OK |
| concrete_test.pdf | two columns | OK |
| site_inspection.pdf | boxed form | OK |
| survey_note.pdf | mixed text, bullets, table, sketch | OK |
| unseen_memo.pdf | typed memo, kept back for the demo | OK |
| missing_field.pdf | tables | FLAGGED, groundwater depth missing |
| wrong_unit.pdf | short list | FLAGGED, slump in cm |
| broken.pdf | a text file renamed to .pdf | ERROR |

## Test checklist

Run `python -m pytest` first. It needs no model or network. Then, with your own local model:

- [ ] Drop the five OK samples and compare the five rows with `samples/expected.json`.
- [ ] Copy one of them in again under another name. No row is added.
- [ ] Drop `broken.pdf`. One ERROR row says it is not a PDF, and the watcher keeps running.
- [ ] Drop `missing_field.pdf` and `wrong_unit.pdf`. Both are FLAGGED with the reason.
- [ ] Drop `unseen_memo.pdf` as the unseen file for the demo.
- [ ] Check token use with `python -m kcommon.usage`.

## What doesn't work yet

- **Scans.** There is no OCR, so a scanned PDF gives an ERROR row. In a PDF that mixes text and scanned pages, only the text is read.
- **Tables with units only in the heading row.** A number must have its unit beside it (`150 kPa`) or in brackets just before it (`Flow (L/s): 8.4`). Otherwise a correct value is flagged.
- **A wrong number that looks right.** If a report gives two flows in L/s, the checks cannot tell which one the model should have taken. Only strengths are checked for words like "specified". The same goes for a wrong date or project name that is also in the document.
- **A document that lies.** Text written to trick the model could still get a number through if that number and its unit are in the PDF.
- **Unusual wording.** Counts and lengths need a known label nearby (`words` in `doc_types.py`), and numbers written as words ("Seven defects") are not read. A correct value is then flagged. Add the wording to `doc_types.py` if your documents use it.
- **Optional values.** If the model skips an optional value, such as density, nothing is flagged.
- **Long documents.** Only about the first 30,000 characters are read, and the row is flagged.
- **Other languages.** Month names and labels are English only.
- **Slow copies.** A local file is read once its size stops changing for 2 seconds. If a copy stalls for longer, you may get an ERROR row first and the right row after it.
- **One watcher at a time.** Two running at the same moment could write the same file twice.
- **CSV in Excel.** Close `extractions.csv` in Excel while the watcher runs, or on Windows it cannot be written. Text that could run as a formula is saved with a `'` in front.

## Not tested yet

The tests use a scripted model. A real model has not been tried, so there are no accuracy or speed figures. Only tested on macOS with Python 3.14.

After your first real run, write down here which files it got wrong and why.
