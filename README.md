# Order intake API

A REST API in Python that turns a faxed DME order PDF into a checked order record. Upload a PDF;
an agent reads it (OCR for scanned pages) and extracts the patient's first name, last name and
date of birth, and the ordering provider's name and NPI. Code then checks every value, sends
failures back to the agent to re-read, and saves the order as `verified` or, with reasons,
`needs_review`. A missing value is saved empty and flagged, never guessed. Each user sees only
their own orders.

## Run it

Needs Python 3.11+, [Ollama](https://ollama.com) running (for OCR), and a Gemini API key (free at
<https://aistudio.google.com/apikey>) for the extractor agent.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt && ollama pull deepseek-ocr:3b
cp .env.example .env        # then put your key after GOOGLE_API_KEY=
.venv/bin/uvicorn app.main:app
```

Open <http://127.0.0.1:8000/docs>. Register at `POST /auth/register`, press **Authorize** and log
in with the same username and password, then try `POST /orders/upload` with
`DME Patient Demo Document CPAP.fax.pdf`.

The same from a terminal:

```bash
curl -s -X POST localhost:8000/auth/register -H 'Content-Type: application/json' \
     -d '{"username": "demo", "password": "demo-pass-1"}'
TOKEN=$(curl -s -X POST localhost:8000/auth/token -d 'username=demo&password=demo-pass-1' \
        | python3 -c 'import sys, json; print(json.load(sys.stdin)["access_token"])')
curl -s -X POST localhost:8000/orders/upload -H "Authorization: Bearer $TOKEN" \
     -F 'file=@"DME Patient Demo Document CPAP.fax.pdf"'
curl -s localhost:8000/orders -H "Authorization: Bearer $TOKEN"
```

An upload of a 4-page scanned fax takes 1–2 minutes (OCR is about 10 s a page). The sample fax
took 1 min 19 s in testing, including the sharper re-read of the page whose NPI and date of birth
fail their checks as printed.

**Checking the database.** Orders are saved in `orders.db` in the project folder, created on
first start (set `DB_PATH` in `.env` to put it elsewhere). The API is the normal way to read them:
`GET /orders` shows only the logged-in user's orders. To see every row, use the `sqlite3` tool that
ships with macOS and most Linux systems:

```bash
sqlite3 -header -column orders.db \
  "SELECT id, user_id, status, patient_first_name, patient_last_name, provider_npi FROM orders;"
```

**Fully local, no key:** run `ollama pull qwen3.5:latest` and set `BACKEND=local` in `.env`. The
agent then runs on Ollama too and nothing leaves the machine, but the same upload takes several
minutes on a
laptop.

Tests (offline, no model calls): `.venv/bin/python -m pytest tests`

## Endpoints

| Method and path | What it does |
|---|---|
| `POST /auth/register` | Create a user (`username`, `password` of 8+ characters) |
| `POST /auth/token` | Log in (form fields `username`, `password`); returns a bearer token valid 12 hours |
| `POST /orders/upload` | Upload a PDF (max 20 MB); extract, check and save it; returns the order |
| `POST /orders` | Create an order from typed-in fields; the same checks run |
| `GET /orders` | Your orders, newest first; `?status=needs_review`, `limit`, `offset` |
| `GET /orders/{id}` | One of your orders |
| `PATCH /orders/{id}` | Change any fields; checks run again, so a correction can make it `verified` |
| `DELETE /orders/{id}` | Delete one of your orders |
| `GET /health` | Liveness and which backend is configured |

An order has the five fields, `status` (`verified` or `needs_review`), `review_reasons`,
`source` (`upload` or `manual`), and timestamps. Another user's order id returns 404, the same
as an id that does not exist.

## How it works

![Architecture](figures/architecture.png)

The upload runs a LangGraph graph with one state schema (`OrderState`, in `app/schemas.py`):

1. **Extractor agent** (`app/agent.py`, `app/tools.py`). A Gemini agent (`qwen3.5` with `BACKEND=local`) with three page
   tools: `read_page` (the PDF's embedded text, via PyMuPDF), `ocr_page(n, dpi)` (renders the page
   and reads it with `deepseek-ocr:3b` on Ollama, on both backends), and `find_text`. It decides which pages to read and
   whether to re-read a faint page at a higher resolution, then returns the five fields as
   structured output. Every page it reads is kept in `page_text`.
2. **Verifier** (`app/validate.py`). Plain code, no model. Per field: present; NPI has 10 digits
   and passes its Luhn check digit (with the `80840` prefix); date of birth is a full date, not in
   the future, age at most 120; names look like names, not form labels; and every value appears
   in the text that was actually read, which catches made-up values.
3. **Route** (`after_verifier`). Each failure says who can fix it:
   - *Missing, or not in the text read* (`kind="reread"`): the agent gets the field and the reason
     and searches again, re-extracting only that field. If it gives the same answer, the field is
     *confirmed* and goes to review.
   - *In the text, but breaks a rule* (`kind="rule"`: check digit, age, future date): a misread
     digit, or a document that is itself wrong. Re-asking the agent cannot tell these apart, and
     made it loop, so code re-reads that page once at 300 dpi (`sharpen`). Same value: confirmed,
     to review. Different value: back to the agent, with the sharper text to search.

   The agent gets at most `MAX_HANDOFFS = 3` round trips.
4. **Writer.** Code opens a connection, inserts one parameterized row, and closes. Fields that
   passed are saved cleaned (NPI as digits, date of birth as `YYYY-MM-DD`); failed ones keep what
   was read so a reviewer can see it.

## Key decisions

- **Retries go to whoever can fix the failure.** An early version sent every failure back to the
  agent. On the sample, whose NPI and date of birth are wrong as printed, it re-read pages 11
  times looking for a value that would pass, and took 4–6 minutes. Now a value that is in the
  text but breaks a rule gets one sharper read by code: 1 min 19 s, same result.
- **The agent reads; code decides.** The model chooses how to read a messy document, which is
  where judgement helps. Whether a value is acceptable is decided by deterministic checks that
  are tested, so a wrong value is caught the same way every time.
- **Review is a status, not a blocking step.** Clean extractions need no person. Anything that
  failed a check is saved as `needs_review` with reasons, and fixed with `PATCH`. Requiring
  review of every order is a one-line change in `write` in `app/agent.py`.
- **OCR only where needed.** Pages with embedded text are read exactly and instantly; scanned
  pages go to the OCR model. Readings are cached across retries, since OCR takes ~15 s a page.
- **OCR stays local; the agent's model is a switch.** Page images, the rawest patient data, are
  always read by `deepseek-ocr` on the machine. The agent sees only the text, and runs on Gemini
  by default because it is several times faster than `qwen3.5` on a laptop; `BACKEND=local`
  keeps everything offline. A real deployment would send text to a hosted model only under a
  BAA. `app/config.py` is the only file that names a provider.
- **A production OCR prompt.** The OCR model is told to copy every name, number and date
  character for character, never correct or reformat, and write `[illegible]` rather than guess.
  It was compared with `deepseek-ocr`'s short default prompt on the sample: both read every
  value correctly, and this one also keeps each label beside its value.
- **SQLite and standard-library auth.** No database server or credentials for the reviewer to
  set up. Passwords are scrypt hashes; tokens are random and stored only as SHA-256 hashes. All
  SQL lives in `app/db.py`, so moving to Postgres touches one module.

## How outputs are verified

- `tests/` has 88 offline tests: each check on good and bad values, the routing, the sharper
  re-read and the confirmed-on-re-read rule, the full loop with a scripted agent, storage (including that one
  user cannot read, change or delete another's order), auth, and the API end to end.
- The checks were tested against deliberate bugs: breaking the NPI check digit makes two tests
  fail.

## Limitations

- **A misread name can pass** if it appears misread in the OCR text too: names have no check
  digit. NPI and date of birth are protected by their format and checksum rules.
- **Uploads are synchronous** and take minutes on local models. A production version would
  queue the job and return the order id at once.
- **Dates are read month first** (US forms); two-digit years are refused as ambiguous.
- SQLite allows one writer at a time, which is fine for one server, not for several.

## Data and safety

- Use synthetic data only. Logs record order ids, statuses and failed field names, never values.
  Check reasons never repeat the value. Uploads are written to a temporary file with a fixed
  name (file names can contain patient names) and deleted after extraction.
- `orders.db` is created in the project folder on first start and is not committed.

## Next steps

- Look the NPI up in the public NPPES registry and compare the provider name.
- Queue uploads and process them in the background; add an endpoint to poll status.
- An evaluation set of synthetic faxes (clean, scanned, multi-page, missing fields) with a script
  that reports field accuracy, review rate and latency.
- Postgres for more than one server.

## AI usage

See `AI_USAGE.md`. Exported agent sessions are in `sessions/`.
