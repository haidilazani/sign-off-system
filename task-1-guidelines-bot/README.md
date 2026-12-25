# Guidelines Q&A

Answers questions from 2 or 3 PDFs and says which page the answer came from.
If the answer is not in the documents it replies `Not found in these documents`.
The model runs on your own computer.

The included PDFs are made up and labelled Illustrative.

## Two ways to run it

| | Standalone (this folder) | Under the hub |
|---|---|---|
| You use it from | the command line | a chat page in your browser |
| Document text and questions are | **plain text on disk** | stored encrypted by the hub |
| Enclosed | no | its own process, sandboxed on macOS |

**Standalone mode writes plaintext to disk. It is for made-up data only.** Published documents hold no secrets and are fine for testing. Never use anything private.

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

## Local model

Only a model server on this computer is used. Cloud models and addresses on other machines are refused. These steps use [Ollama](https://ollama.com), which you install yourself.

1. Turn its cloud features off. Put `{"disable_ollama_cloud": true}` in `~/.ollama/server.json` (or set `OLLAMA_NO_CLOUD=1`), then restart Ollama.
2. Download a model with `ollama pull <model>`. `ollama list` shows its exact name.
3. Put that name in `.env` as `PRIMARY_MODEL`. `FALLBACK_MODEL` is optional.

No real model has been tried, so none is recommended. Another local server with an OpenAI-compatible API should work but is untried. The program cannot tell whether such a server passes your text on.

## Try it

```
python -m guidelines_bot.make_samples
python -m guidelines_bot.ingest
python -m guidelines_bot.ask "What is the maximum bar spacing in a footing mat?"
```

## Commands

| Command | Does |
|---|---|
| `python -m guidelines_bot.ingest` | Reads new or changed PDFs; drops removed or unreadable ones |
| `python -m guidelines_bot.ask "question"` | Asks one question |
| `python -m guidelines_bot.eval` | Runs `tests/questions.json`, writes `results.md` |
| `python -m guidelines_bot.compare` | Runs the eval for the main and fallback models, writes `comparison.md` |
| `python -m kcommon.usage` | Tokens per day and model |
| `python -m pytest` | Tests; no model or network needed |

## Use your own documents

1. Delete the two `sample-*.pdf` files from `docs/` and add 2 or 3 text-based PDFs (you can select a sentence in them) that are made up or already published. Short file names are best: the name appears in citations.
2. Fill in `docs/SOURCES.md`. The PDFs are not committed.
3. Run `python -m guidelines_bot.ingest`.
4. Replace `tests/questions.json` with 10 questions the documents answer and 3 they do not. For each answerable one give `doc` (file name without `.pdf`) and `pages`.

Page numbers are the position in the PDF file (the number in your PDF viewer's page box), starting at 1. They are not the numbers printed on the pages. Write `pages` the same way.

## How it works

1. `ingest` reads each PDF page by page and stores chunks of about 220 words. A chunk never crosses a page.
2. For a question, keyword search (BM25) picks the 5 best chunks. Only those go to the model.
3. If fewer than 40% of the question's words appear in them, it refuses without calling a model.
4. Otherwise the model answers from the chunks and cites `(document, p. N)`.
5. Code checks that every cited document and page was among the chunks sent. If not, the reply carries a "Check this" warning. This shows the page was sent, not that it supports the sentence.
6. A reply that begins with the refusal phrase is cut to the phrase alone. A reply that answers and also says part was not found is shown with a warning, and the eval fails it.

Standalone, these files are written in plain text:

| File | Holds |
|---|---|
| `data/chunks.db` | the text of your PDFs |
| `data/questions.csv` | every question, the cited pages and token counts |
| `data/usage.csv` | one line per model call: names and counts, no content |
| `results.md`, `comparison.md` | questions and answers from the eval |

Keep the folder out of places that sync to a cloud.

## Under the hub

This folder is also one of the four subsystems of an encrypted local hub. In the full project it sits next to `hub/`, and the hub runs it as `python -m guidelines_bot.spoke`. See [the hub README](../hub/README.md) (the link works inside the full project).

Under the hub:

- It talks only to the hub, over stdin and stdout.
- It does not read this folder's `.env`, `data/` or `docs/`. Model settings come from `hub/.env`, and the search settings keep their defaults.
- It writes no document text, questions or answers to disk. The hub stores the chunks encrypted and sends them with each question.
- On macOS it runs in an OS sandbox.

The hub is a concept build and is not ready for real sensitive data.

## Results

**Not yet run with a real model.** The tests use a scripted stand-in for the model, so they show that the code paths work and say nothing about answer quality. Only tested on macOS with Python 3.14.

Keyword search on the sample questions: the right page is among the chunks sent for 10 of 10. The samples are tiny (16 short pages), so expect worse on real documents.

After running the eval, record it here.

Model: ____  Date: ____  Score: __ / 13

| Question | What it said | What is right | Why it went wrong | What I changed |
|---|---|---|---|---|
|  |  |  |  |  |

## What doesn't work yet

- Scanned PDFs have no text and there is no OCR. `ingest` warns about empty pages.
- Search matches words, not meaning. "Gap between bars" may miss a page that says "spacing".
- Tables are read as lines of text. Merged cells and multi-column layouts can come out jumbled.
- Charts, figures and images are not read.
- An answer spread across a page break is split between two chunks.
- Citations are only checked when written in brackets, such as `(guide, p. 3)`.
- A damaged PDF that the PDF library can partly repair may be read with pages missing.
- A reply such as "Not found in these documents for X, but Y is ..." loses the part about Y.
- Each question stands alone. Earlier questions are not remembered.
- Standalone, removing or changing a PDF takes effect only after you run `ingest`.
- The unanswerable questions depend on the model refusing when the word check lets them through.

## Troubleshooting

| Problem | What to do |
|---|---|
| `No model configured` | Set `PRIMARY_MODEL` in `.env` |
| `model setting refused` | Use a `localhost` address and a local model. An `.env` from an earlier version may point to a cloud service: copy `.env.example` again |
| `could not reach the provider` | Start Ollama |
| `provider returned HTTP 404` | Use the exact model name from `ollama list` |
| `answer was cut off` or `empty answer` | Raise `MAX_OUTPUT_TOKENS` |
| `No document text in the index` | Run `python -m guidelines_bot.ingest` |
| `No module named guidelines_bot` | Run the command from this folder |
