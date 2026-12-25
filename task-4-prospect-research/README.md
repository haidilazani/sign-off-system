# Prospect research agent (drafts only)

You give it public websites of engineering or architecture firms. For each one it reads up to 4 pages,
notes what the firm says about hiring, recent projects, software and team size (each with the page it
came from), drafts a subject line and a 2-sentence opening, and marks the result **Needs approval**.
The model runs on your own computer. The internet is used only to read the websites.

**It never sends anything.** There is no email or messaging code in the package, and a test fails if
someone adds an obvious one. A person reads each draft and decides what to do with it.

## Two ways to run it

| | Standalone (this folder) | Under the hub |
|---|---|---|
| You use it from | the command line and CSV files | a chat page in your browser |
| Site list and drafts are | **plain files on disk** | stored encrypted by the hub |
| Enclosed | no | its own process, sandboxed on macOS |

**Standalone mode writes plaintext to disk.** Use it only with made-up data and public web pages.
Never put confidential names or details into it.

## Setup

You need Python 3.10 or newer. Run everything from this folder.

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

## Try it offline first

No model or internet needed.

```
python -m tests.demo
python -m pytest -q
```

The first command researches invented firms served on your own computer, with a scripted model.
It writes its tables to `data/demo/`. Two firms get drafts; three are skipped on purpose
(blocked by robots.txt, HTTP 403, needs JavaScript).

## Local model

Only a model server on this computer is used. Cloud models and addresses on other machines are refused.
These steps use [Ollama](https://ollama.com), which you install yourself.

1. Turn its cloud features off. Put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json`
   (or set `OLLAMA_NO_CLOUD=1`), then restart Ollama.
2. Download a model with `ollama pull <model>`. `ollama list` shows its exact name.
3. Raise the context size to about 16k, with the slider in the Ollama app's settings or
   `OLLAMA_CONTEXT_LENGTH=16384`. Below 24 GB of video memory the default is 4k, too small for 4 long pages.
4. Put the model name in `.env` as `PRIMARY_MODEL`. `FALLBACK_MODEL` and `CHECKER_MODEL` are optional.

No real model has been tried, so none is recommended. Another local server with an OpenAI-compatible
API should work but is untried. The program cannot tell whether such a server passes text on.

## Run it

Standalone, this connects to the websites straight away. There is no switch to set and no OS sandbox.

Add your sites to the `companies` table (`company_url`, and `name` if you like). It is
`data/companies.csv`; the file is created by the first run.

| Command | Does |
|---|---|
| `python -m prospect_research.run` | All sites not yet done |
| `python -m prospect_research.run --limit 2` | At most 2 sites |
| `python -m prospect_research.run --url https://...` | One site |
| `python -m prospect_research.run --redo https://...` | Refreshes a site already in the table |

Output: the `prospects` table (one row per firm) and `skipped_pages` (address, reason, time), both as
CSV files in `data/`. Each run uses about three model calls per firm, more when a draft is rejected.
Token use is logged (`python -m kcommon.usage`).

Set `CONTACT` in `.env` if site owners should be able to reach you. Every site that is read sees it.

## Choosing the 5 sites

- Pick real, public firm websites yourself. None are included.
- Read each site's terms of use first. Leave out any site that forbids automated reading.
  The program obeys robots.txt but cannot read terms of use.
- Plain sites with About, Projects and Careers pages work best.

## What it will not do

It skips and logs, and never tries another way in, when robots.txt disallows a page (401 or 403 on
robots.txt counts as disallow; a server error or timeout skips the site), on HTTP 401, 403 or 429, on a
CAPTCHA or bot-challenge page, on a page with almost no text without JavaScript, on a redirect to another
site, and on private or local addresses. It waits 3 seconds between requests, or the site's crawl-delay
if longer; a site asking for more than 30 seconds is skipped. Pages over 2 MB and non-HTML files are ignored.

## Checks on facts and drafts

A signal is kept only if its quote is really on the page it names, its numbers are in the quote, and its
capitalised names are on the page. Email addresses and phone numbers are removed before text goes to the
model, and signals that look like they are about a named person are dropped.

| Draft rule | How it is checked |
|---|---|
| Subject under 8 words | 7 words or fewer |
| No "free", "offer", "AI" (subject and opening) | whole words, any case; also "offers", "offered", "offering", "A.I.", "GenAI", "artificial intelligence" |
| No exclamation marks or dashes (subject and opening) | any hyphen, dash or minus sign |
| Opening is exactly 2 sentences | counted, allowing for "Ltd.", "St.", "e.g.", "3.5 km" |
| Built on a real fact | the opening uses the exact name (project, role, tool, place) from a verified signal |
| No invented numbers | every number is in a verified quote |
| Not generic, nothing unsupported | a second model call checks; if it does not answer, the draft does not pass |

Names are never altered to get round a rule: a project with a hyphen in its name is not used.
A draft gets 3 tries, then the row says `Draft failed rules`.

**Fit score** (1 to 5) is counted by code from verified signals: 1, plus 1 each for naming drawing
software, hiring for drawing or document work, hiring at all, and showing recent projects.

## How Ken approves

This applies to standalone mode. Read the draft, open `fact_url` to check the fact, then change `status`
to `Approved` or `Rejected` and put your name in `approved_by`. A row whose status you changed, or with a
name in `approved_by`, is never written over, not even by `--redo`. To redo such a row, delete it first.

If you only reword a subject or opening and leave status and `approved_by` alone, `--redo` will replace it.

Other statuses: `Site skipped`, `No usable facts`, `Draft failed rules`, and `Model failed` (tried again
on the next run).

## Under the hub

This folder is also one of the four subsystems of an encrypted local hub. In the full project it sits next
to `hub/`, and the hub runs it as `python -m prospect_research.spoke`. See
[the hub README](../hub/README.md) (the link works inside the full project).

Under the hub:

- It is off until you set `RESEARCH_ALLOW_INTERNET=1` in `hub/.env`.
- It gets the address you type in the chat and nothing from your documents. It is the only subsystem
  allowed on the internet.
- It does not read this folder's `.env` or `data/`. Model settings and `CONTACT` come from `hub/.env`.
- The result appears in the chat and is stored encrypted. There is no approval table.
- On macOS it runs in an OS sandbox. The program refuses private and local addresses, but that sandbox
  still allows your local network, so a subsystem that had been taken over could reach it.

The hub is a concept build and is not ready for real sensitive data.

## What doesn't work yet

- Sites that need JavaScript are skipped. PDFs on a site are not read.
- Only links on the home page are followed, chosen by English words (about, projects, careers).
- The quote check proves the words are on the page, not that they are true or current. Hidden text on a
  page counts as page text. Open the source link before approving.
- The statement beside a quote can still overstate it in ordinary words ("won", "large").
- Spelled-out numbers ("forty") are not checked.
- Person detection is a pattern match. It can miss a name, and it can drop a project named after a person.
  Names in page text are still sent to the local model.
- Text that tries to instruct the model is dropped only if it uses familiar wording.
- Challenge pages are recognised by common markers; an unusual one may be read as a normal page.
- It does not use a system proxy.
- Under the hub on macOS it connects over IPv4 only, so a site reachable only over IPv6 fails.
- A UTF-8 CSV edited and saved by Excel may change. Close the file while the program runs.

## Not tested

Tests and the demo use invented sites on this computer and a scripted model. Not tried: a real model or
real websites (including HTTPS downloads). Only tested on macOS with Python 3.14.
