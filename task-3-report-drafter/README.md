# Task 3: Report drafter with a checker

Takes a small set of values (a JSON file, or a row from the Task 2 table) and makes a Word report in a fixed template. One model call writes the text. Python code and a second model call then check it. The models run on your own computer. You get:

- the Word report, marked **Final** or **Needs review** in the file name, on the first page and in the page header
- a short check report (`..._CHECK.md`) with pass or fail and a reason for each item

**Final means the draft passed the checks. It is not an approval.** A person still has to read it, and the report has a table at the end for that. All sample data is made up and all figures are Illustrative.

## Two ways to run it

| | Standalone (this folder) | Under the hub |
|---|---|---|
| You use it from | the command line | a chat page in your browser |
| Inputs and reports are | **plain files on disk** | stored encrypted by the hub |
| Enclosed | no | its own process, sandboxed on macOS |

**Standalone mode writes plaintext to disk. It is for made-up data only.**

## Setup

Python 3.10 or newer. Run everything from this folder.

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
2. Download one or two models with `ollama pull <model>`. `ollama list` shows their exact names.
3. In `.env`, set `PRIMARY_MODEL` (drafter) and `CHECKER_MODEL` (checker). Two different models are better, because a model tends to miss its own mistakes. The check report says which model did which step and notes when they were the same. If `CHECKER_MODEL` is empty, the fallback or main model checks.

No real model has been tried, so none is recommended. Another local server with an OpenAI-compatible API should work but is untried. The program cannot tell whether such a server passes your text on.

## Run

**One report**

```
python -m report_drafter.run samples/site_investigation.json
```

Files go to `data/reports` (change it with `--out FOLDER`). Running the same input again replaces its report, so copy a report elsewhere before you edit it. Other samples: `equipment_report.json`, `concrete_test.json`.

`samples/output` holds one example per sample. **They were made with a scripted stand-in, not a real model**, so they show the layout and the check report, not how well a model does.

**Planted errors (for the demo)**

```
python -m report_drafter.plant_errors --code-only
python -m report_drafter.plant_errors samples/concrete_test.json
```

This takes a good draft, plants a wrong value, a missing section and an invented figure (plus swapped values and a wrong unit), and shows which layer caught each one. The first command needs no model.

**The chain**

```
python -m report_drafter.chain
```

This keeps checking for new rows. Add `--once` for a single pass.

It picks up Task 2 rows with status OK and report_status PENDING, makes the report, writes `Final`, `Needs review` or `FAILED` back to the row, and prints a message. `LOCAL_TABLE_DIR` in `.env` points to the folder with Task 2's `extractions.csv`. The default expects the Task 2 folder next to this one.

| If this happens | The chain does this |
|---|---|
| No model can draft | Row stays PENDING. You get one message. It tries again after 1, 2, 4 minutes and so on, up to an hour apart |
| The row's data can't make a report | Row becomes FAILED with the reason |
| The report is made but the row can't be updated | Only the update is repeated. The report is not made twice |
| You set a row back to PENDING | A new report replaces the old one |

**Compare two versions**

```
python -m report_drafter.diff old.docx new.docx
```

**Tests:** `python -m pytest` (no model or network needed)

Standalone, reports, check reports, the table and `data/chain_unsaved.json` are all plain files. `data/usage.csv` holds names and counts only. Keep the folder out of places that sync to a cloud.

## Under the hub

This folder is also one of the four subsystems of an encrypted local hub. In the full project it sits next to `hub/`, and the hub runs it as `python -m report_drafter.spoke`. See [the hub README](../hub/README.md) (the link works inside the full project).

Under the hub:

- It gets one row at a time and returns the report and check report. It talks only to the hub, over stdin and stdout.
- It does not read this folder's `.env` or `data/`. Model settings come from `hub/.env`.
- The report exists on disk, unencrypted, only while it is being checked, in a temporary folder that is removed before the reply. The hub stores the files encrypted.
- On macOS it runs in an OS sandbox.
- A downloaded report is an ordinary, unencrypted file.

The hub is a concept build and is not ready for real sensitive data.

## How the checking works

The draft is saved as a Word file first, marked Needs review. The checker reads that file back, so a fault in filling the template is caught too.

1. **Code.** The four headings are there, once, in order and with text. Every number in the text is in the inputs. Every input value is in a sentence with its own field name and unit. The values table matches the inputs. No placeholders are left. Limitations says Illustrative.
2. **Second model.** The brief's checklist: all values present, units match, nothing added, headings filled. If it doesn't answer, answers unclearly or skips an item, that counts as a fail.

One fail in either layer means Needs review.

The code check is strict on purpose. If it can't tell which number belongs to which field, it fails the draft. Known false alarms:

- two values in one sentence where the pairing isn't obvious, such as "the 28-day compressive strength is 32.5 MPa"
- correct numbers written as words ("four boreholes")
- a field name or unit in other words ("depth to water", "kilopascals")

## What the checker can't catch

- **Wrong inputs.** If the row says 150 and the PDF said 105, the report says 150 and passes.
- **Misleading words around correct numbers.** "150 kPa is a safe result" and "the concrete met the standard" pass the code check. Only the second model can object, and it may not.
- **A correct value tied to the wrong thing.** "150 kPa was measured in borehole 4" passes the code check when 4 is the number of boreholes.
- **Words after a number,** such as "2.4 m or deeper", or before it, such as "the maximum flow is 12.5 L/s".
- **Small quantity words:** "one", "several", "a third", "first". The code check catches two and above, half, double and so on.
- **Claims with no number,** such as an invented cause or weather. Again, only the second model can object.
- **Engineering judgement.** Neither layer knows whether a value is sensible, or what is missing from the inputs.

## Change the look

Open `templates/report_template.docx` in Word and change fonts, colours, spacing or add a logo. Keep the `{{...}}` markers, the four headings (any style based on Heading 1) and the first row of the values table (Item, Value, Unit). Text you add under a heading is checked like the draft, so put fixed text with numbers in the header or footer. `python -m report_drafter.make_template` puts the original template back.

## What doesn't work yet

- Each value must be one number. A range such as 10-20 is rejected, and there is a limit of 5 values from a Task 2 row.
- Dates are written out only when they look like 2026-01-08, 8 January 2026, January 8, 2026 or 08/01/2026 (day first). Others are copied as they are.
- Only the original four headings are supported.
- A draft that fails is not rewritten automatically. Run it again or fix it by hand.
- Run only one chain at a time. Two would both work on the same row.
- After a restart, the chain may tell you again about a problem it already reported.

## Not tested

- **No real model has been used.** Tests and examples use scripted answers. How often a real model's draft passes, and how many errors the second model catches, are unknown. Note the results here.
- Microsoft Word itself. The layout was checked in LibreOffice.
- Anything other than macOS with Python 3.14.
