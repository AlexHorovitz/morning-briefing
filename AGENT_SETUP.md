# Set up Morning Brief for the owner

You are a coding assistant (Cursor, Claude Code, Copilot, Codex, or anything similar). The owner wants Morning Brief installed on their computer, checked, and scheduled. Follow these steps in order. Do the work yourself. Do not hand the owner a wall of commands and stop.

## Hard rules

- Never ask the owner to paste an API key, password, token, app password, or private calendar link into the chat.
- They type secrets into the local wizard. The wizard stores them in the OS keychain.
- Do not write secrets into `config.yaml`, `.env`, the log, source files, commit messages, or screenshots.
- Do not put a secret on a command line. Command lines end up in shell history.
- If a check needs a secret that is missing, tell the owner which wizard field to fill, then wait. Read the result with `brief doctor --json`. Do not ask them to show you the value.
- The brief may be sent only to the owner's own address.

## 1. Install

Confirm Python is 3.11 or newer:

```bash
python3 --version
```

From a checkout of this repository:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

On Windows, activate `.venv\Scripts\activate` instead. `pipx install .` is also fine if the owner prefers a single command on `PATH`. `uv pip install -e .` works if uv is already installed.

Check the entry point:

```bash
brief --version
```

## 2. Open the wizard

```bash
brief setup
```

If you cannot open a browser yourself, start it without one and give the owner the URL:

```bash
brief setup --no-browser
```

The URL looks like `http://127.0.0.1:8734`. It only answers on this computer. Tell the owner to keep that terminal running while you walk the screens.

If port 8734 is taken, the program tries the next ports and prints the one it bound.

## 3. Walk the five screens

Stay with the owner. They type. You explain the field and what "good" looks like. After each screen they press Continue, which writes `config.yaml`.

### Basics

- Name is optional. The brief already says "you".
- Time zone should be an IANA name such as `America/Chicago`. The page guesses. Fix it if the guess is wrong.
- Send time is local, 24 hour, default `07:45`.
- Days default to every day. Weekend mode `light` keeps Saturday and Sunday shorter.
- Recipient must be the owner's own address. Use a placeholder like `you@example.com` only until they replace it.

### AI model

- `sample` needs no key. Use it first so a preview works before any account is connected.
- For a real model, they pick OpenAI-compatible (custom base URL), Anthropic, Google, or Ollama.
- They type the API key into the password field and press Save key. You never see it. The model dropdown then loads that provider's models through the local wizard. The key is not sent to the page in the reply.
- If no key is saved yet, or the provider does not answer within a few seconds, the dropdown shows a short default list and a note that says so. Refresh tries again. Custom is for a model id that is not in the list. A model already saved in config stays selected even when the list does not include it.
- They pick a model and press Test. The page should say the model answered.
- Ollama uses a base URL such as `http://127.0.0.1:11434` and no key. Refresh reads the models Ollama has pulled. The model must already be pulled in Ollama.

### Sources

For each source they want, they check the box, pick a type, connect, and press Test.

- Calendar: a secret ICS link is the simplest. They paste it into the link field and press Save link. Google and Microsoft are optional token fields. A local `.ics` file path is not a secret.
- Email: IMAP host, port `993`, user, and an app password. They save the user and password in the wizard. Gmail and Microsoft Graph are optional if they already have a read-only token.
- Tasks: a folder of Markdown files that use `- [ ]`, or a `todo.txt`, JSON, or CSV path.
- Chat: leave it off unless they have an export file. A live chat API needs an adapter. See `src/morning_brief/sources/chat.py`. Do not invent a token.

Sample data is enough to finish setup and look at the preview. Say so if they want to connect accounts later.

### Style

- Lens defaults to Stoic. Buddhist, Taoist, secular mindfulness, and custom are the other choices.
- Excluded topics are one per line. The defaults are `health appointments` and `family finances`. Add anything they would not want on a screen someone might glance at.
- Press Refresh preview. You should see a brief. If nothing is connected, the note under the preview says it used sample data.

### Delivery

- SMTP is the usual path. Host, port `587`, STARTTLS, user, app password, and the from address.
- The from address must be the same as the recipient, unless they list another of their own addresses in `own_addresses`.
- They press Send test. You confirm they received it. You do not ask them to forward it to you.
- A mail API is the other option: a URL that accepts JSON `to`, `from`, `subject`, `html`, and `text`.
- Turn on daily only after the preview and the test send look right. Turn off removes the job.

Tell them the job runs about eight minutes before the send time, and that the computer must be awake.

## 4. Read the doctor output

In another terminal, from the same environment:

```bash
brief doctor --json
```

Parse the JSON. Each check has `id`, `ok`, `severity`, `summary`, and `fix`.

- `severity` `error`: fix it before scheduling.
- `severity` `warning`: tell the owner, in the words from `fix`. Sample mode and a missing schedule are warnings, not failures.
- `ready_to_send` is true only when a real model, real sources, and real delivery are in place.

Do not print secret values. The JSON does not contain them. If you are unsure, search your own reply for `sk-`, `Bearer`, and `password` before you send it.

Typical fixes, without handling the secret yourself:

| Check | What you do |
|---|---|
| `llm` missing key | Ask them to type it on the AI screen and press Test. |
| `source_calendar` | Ask them to save the ICS link, or switch that source back to sample. |
| `source_email` | Ask them to check host, user, and app password on the email card. |
| `delivery` | Ask them to check SMTP host, port, and app password. |
| `recipient` | Make recipient and from address the same in the wizard. |
| `schedule` | Run `brief schedule on` after they agree, or they press Turn on daily. |
| `quotes` | Clear `quotes.file` if their file is missing. |

Run `brief doctor --json` again after each fix. Stop when `errors` is `0`.

`brief doctor --offline` skips network calls when you only want to check the file.

## 5. Dry run

```bash
brief run --dry-run
```

Or, with no accounts connected:

```bash
brief run --dry-run --sample --output brief-preview.html
```

Open the HTML file in a browser. Check that it has Yesterday, Today, a quote with a citation, the lens, and practices. Check that excluded topics do not appear. If the layout is broken, the template is in `src/morning_brief/render.py`. Do not "fix" it by putting secrets or message bodies into the log.

## 6. Test send

Prefer the Send test button in the wizard. It does not mark today as already sent, so the morning job can still send.

If they would rather use the terminal, `brief run` sends for real and records today as sent. A second `brief run` the same local day prints that it was already sent. `brief run --force` sends again. Do not use `--force` unless they asked.

## 7. Turn the schedule on

When the dry run looks right and a test message arrived:

```bash
brief schedule on
```

Then:

```bash
brief doctor --json
```

The schedule check should be ok. Read the printed line that says the local time the job will run. Confirm that time with the owner.

`brief schedule off` removes it.

The installed command is `python -m morning_brief run` using the same interpreter you installed with, plus the config path. It sets `MORNING_BRIEF_HOME` and does not embed secrets.

## 8. Done when

- `brief --version` works.
- `brief doctor --json` has `"errors": 0`.
- A dry run HTML file opens and looks like a single calm column.
- Either a test message reached the owner's inbox, or they explicitly chose to stay on sample data and not send yet.
- If they wanted the daily mail, `brief schedule on` succeeded and doctor agrees the schedule is installed.

If they are still on the sample writer, say that plainly: the daily job would send the sample day until they pick a model and connect sources. Do not turn the schedule on in that state unless they asked for the sample email on purpose.
