# morning-briefing

A calm daily email that recaps yesterday, sets up today, and adds a reflective lens. Works with any LLM and is set up through a simple local GUI.

The program is called Morning Brief. Stoicism is the default lens. You can switch it. It runs on your computer. A local setup wizard collects settings. Secrets stay in the OS keychain, or in environment variables you export yourself. They are never written to `config.yaml`, the log, or this repository.

## Quick start

You need Python 3.11 or newer.

Install with pipx:

```bash
pipx install .
brief
```

Or with a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install .
brief
```

On Windows, activate with `.venv\Scripts\activate`.

If you use uv:

```bash
uv venv
uv pip install -e .
uv run brief
```

The first run opens the setup wizard at `http://127.0.0.1:8734`. That page is only reachable on this computer.

You can also double-click a launcher from a checkout of this repository:

- macOS: `launchers/macos/Morning Brief.command`
- Linux: `launchers/linux/morning-brief.sh`
- Windows: `launchers/windows/Morning Brief.bat`

Give the macOS and Linux launchers execute permission once (`chmod +x` on the file) if your file manager asks.

### Five minutes in the wizard

1. **Basics.** Your name is optional. The time zone is guessed from this computer. Pick a send time and the days you want mail.
2. **AI model.** Leave the sample writer on if you only want to look. Otherwise pick a provider. Google Gemini and Azure OpenAI can use Sign in. xAI, OpenAI, and Anthropic use an API key: the page link opens that provider's key page in your browser, you paste the key, and you press Test. The model dropdown then loads the live list. Until a key or sign-in is saved, or if the provider does not answer, the list is a short default and the page says so. Choose Custom to type a model id that is not listed. Keys and refresh tokens go to the OS keychain.
3. **Sources.** Leave sample data on, or connect a calendar, mailbox, and task list. Google and Microsoft use Sign in with Google and Sign in with Microsoft. Other providers keep an ICS link, CalDAV, or IMAP. Chat is optional.
4. **Style.** Pick a lens, tone, and length. The preview is a real brief from current data, or from the built-in sample day if nothing is connected.
5. **Delivery.** Enter SMTP settings, or choose Send with Google or Send with Microsoft after you turn that option on under Sources, or use a mail API URL. Press Send test, then Turn on daily. Turn off removes the schedule.

After that, the same page is a settings screen: doctor results, the log, saved copies, and Send now.

You can also edit `~/.morning-brief/config.yaml` by hand. See `config.example.yaml` for every field. Run `brief doctor` after you edit it.

## What the email contains

- A date line and a short theme title.
- **Yesterday:** two or three short paragraphs about what actually happened.
- **Today:** the schedule with times, then a few loose ends.
- An opening quote with its source.
- **The lens:** one or two paragraphs that apply the tradition to this day.
- **Practices for today:** a handful of concrete actions tied to the day.
- A closing quote and a one-line footer.

The HTML is a single column, about 620 pixels wide, with inline CSS only, so typical mail clients can show it. A plain-text version is sent alongside it.

## Screens

Basics. Name, time zone, send time, and days.

![Basics screen](docs/screenshots/01-basics.png)

AI model. Provider, key, model, and a test.

![AI model screen](docs/screenshots/02-model.png)

Sources. Sign in with Google or Microsoft, or connect another calendar and mailbox.

![Sources screen](docs/screenshots/03-sources.png)

Style. Lens, tone, and a live preview.

![Style screen with preview](docs/screenshots/04-style.png)

Delivery. SMTP, Google, Microsoft, or a mail API, a test send, and the daily schedule.

![Delivery screen](docs/screenshots/05-delivery.png)

Settings. Doctor results, the log, and Send now.

![Settings screen](docs/screenshots/06-settings.png)

A rendered brief, from the sample day:

![Rendered morning brief](docs/screenshots/07-brief.png)

## Commands

```text
brief                      Open the wizard
brief setup                Open the wizard
brief run                  Build today's brief and send it
brief run --dry-run        Write the HTML and do not send
brief run --sample         Use the sample day and the offline writer
brief run --force          Send again even if today already went out
brief doctor               Check every setting, in plain language
brief doctor --json        The same checks, as JSON
brief doctor --offline     Skip network checks
brief schedule on          Install the daily job
brief schedule off         Remove the daily job
```

`--dry-run` writes `brief-YYYY-MM-DD.html` under `~/.morning-brief/archive/`, or to the path you pass with `--output`.

`brief doctor --json` is there so a coding assistant can read the result and fix what it can, without asking you to paste secrets into chat.

The daily job runs a few minutes before the send time (eight by default), so gathering and writing can finish by the time you asked for. It uses launchd on macOS, cron on Linux, and Task Scheduler on Windows. The job does not contain secrets. The computer has to be awake. A sleeping laptop misses the run. When you are back, `brief run` sends it if today's brief has not already gone out.

## Try it with no accounts

The default config uses sample sources and an offline writer. No API key and no mailbox are required.

```bash
brief run --dry-run --sample --output brief-preview.html
```

Open `brief-preview.html` in a browser. The sample day is generic: a standup, a design review, and mail with `teammate@example.com`.

## Configuration

Non-secret settings live in `config.yaml`. The wizard writes `~/.morning-brief/config.yaml`. You can point elsewhere with `--config` or `MORNING_BRIEF_CONFIG`.

`MORNING_BRIEF_HOME` moves the whole data folder (config, archive, log, and the "already sent" markers).

Secrets are named in config and stored by those names:

| Name | Used for |
|---|---|
| `BRIEF_LLM_API_KEY` | Fallback model key, and the key for a custom OpenAI-compatible host |
| `BRIEF_OPENAI_API_KEY` | OpenAI |
| `BRIEF_ANTHROPIC_API_KEY` | Anthropic |
| `BRIEF_XAI_API_KEY` | xAI Grok |
| `BRIEF_GEMINI_API_KEY` | Gemini, when you use a key instead of sign-in |
| `BRIEF_GEMINI_REFRESH_TOKEN` | Gemini sign-in. The wizard stores this. Do not paste it. |
| `BRIEF_AZURE_OPENAI_API_KEY` | Azure OpenAI, when you use a key instead of sign-in |
| `BRIEF_AZURE_OPENAI_REFRESH_TOKEN` | Azure OpenAI sign-in. The wizard stores this. Do not paste it. |
| `BRIEF_CAL_ICS_URL` | A private calendar link |
| `BRIEF_IMAP_USER` / `BRIEF_IMAP_PASSWORD` | IMAP |
| `BRIEF_SMTP_USER` / `BRIEF_SMTP_PASSWORD` | SMTP |
| `BRIEF_MAIL_API_TOKEN` | A mail API |
| `BRIEF_GOOGLE_REFRESH_TOKEN` | Google sign-in. The wizard stores this. Do not paste it. |
| `BRIEF_GOOGLE_CLIENT_SECRET` | The Desktop app client secret. Not confidential, but it still stays in the keychain. |
| `BRIEF_MICROSOFT_REFRESH_TOKEN` | Microsoft sign-in. The wizard stores this. Do not paste it. |
| `BRIEF_CALDAV_USER` / `BRIEF_CALDAV_PASSWORD` | CalDAV |
| `BRIEF_CHAT_TOKEN` | A chat adapter, if you add one |

Lookup order: the environment variable, then the OS keychain (Python `keyring`, service name `morning-brief`). Ollama on this computer does not need a key.

## Sign in with Google or Microsoft

The wizard does not ask you to paste an app password or an access token for Gmail, Google Calendar, Outlook mail, or Outlook calendar. You create your own OAuth client (this program does not ship one), paste the client ID into Sources, and press Sign in. The browser opens the provider's consent page. The redirect comes back to `http://127.0.0.1` on a random port, on this computer. A refresh token is stored in the OS keychain. Each run refreshes the access token. If that refresh fails, `brief doctor` and the daily run say to reconnect in the wizard.

Over SSH, or anywhere no browser can open, start with `brief setup --no-browser`. Microsoft then uses a device code: the wizard prints a page and a code. Google prints an address to open. The Google browser has to be able to reach this computer's loopback port (or an SSH port forward).

### Google

1. In Google Cloud console, create a project and enable the Gmail API and the Google Calendar API.
2. OAuth consent screen: External, Publishing status Testing, and add your own Google account as a test user.
3. Create an OAuth client ID of type Desktop app. You do not register a redirect URL. Desktop clients accept `http://127.0.0.1` with any port.
4. Paste the client ID into the wizard. Paste the client secret into the secret field and press Save secret. The secret is the one Google shows for a Desktop client. It is not a confidential server secret, and it still does not belong in `config.yaml` or in chat.

Read scopes are Gmail readonly and Calendar readonly. `gmail.send` is requested only if you turn on Send the brief from this account (or choose Send with Google) and sign in again.

### Microsoft

1. In Microsoft Entra, App registrations, choose New registration. Supported account types: accounts in any organizational directory and personal Microsoft accounts. That matches tenant `common`.
2. Under Authentication, add the Mobile and desktop applications platform. Add the redirect URI `http://localhost`. Also add `http://127.0.0.1/callback` if the consent page says the redirect does not match. Turn on Allow public client flows. Do not create a client secret.
3. API permissions: delegated Microsoft Graph `Mail.Read`, `Calendars.Read`, and `offline_access`. Add `Mail.Send` only if this account will send the brief.
4. Paste the Application (client) ID into the wizard. Leave tenant as `common` unless the app is limited to one directory.

IMAP, CalDAV, and secret ICS links are unchanged for other providers. SMTP stays the default way to send.

## Model providers

Supported providers: `sample`, `xai`, `openai`, `anthropic`, `google` (Gemini), `azure` (Azure OpenAI), `ollama`, and `openai_compatible` (any base URL that speaks the chat completions API).

The wizard opens each key page in the system browser. One line under the link says what to do there. Do not paste a key into chat.

### xAI Grok

API key only. Create it at [console.x.ai](https://console.x.ai/). The API is OpenAI-compatible at `https://api.x.ai/v1`. Refresh loads `GET /v1/models`. The built-in default is `grok-4.7`. Older names such as `grok-4` and `grok-3-mini` are retired, so the live list replaces the default once a key works.

### OpenAI

API key only. There is no public sign-in for third-party apps. Create a key at [platform.openai.com/api-keys](https://platform.openai.com/api-keys). The base URL is `https://api.openai.com/v1`.

### Anthropic

API key only. Create it at [console.anthropic.com/settings/keys](https://console.anthropic.com/settings/keys). Do not use a Claude.ai or Claude Code OAuth token. Anthropic does not allow third-party apps to call the API with those tokens.

### Google Gemini

Sign in with the same Desktop app client as Gmail and Calendar. Enable the Generative Language API on that project. The request uses `https://www.googleapis.com/auth/generative-language`, plus `openid` and `email` so the wizard can show the account. It does not request `cloud-platform`. Google's own OAuth quickstart pairs `cloud-platform` with the semantic retriever sample. That is a different feature, and `cloud-platform` would grant every Cloud API.

Calls use `Authorization: Bearer` against `generativelanguage.googleapis.com`. The refresh token is `BRIEF_GEMINI_REFRESH_TOKEN`, separate from the Gmail token, so mail scopes stay as they were.

Or skip sign-in and paste a key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey). Choose which one the daily run uses with the radio on the AI screen.

### Microsoft Copilot (Azure OpenAI)

Consumer Copilot has no public API. This choice is Azure OpenAI in Microsoft Foundry. The page says that, and it links [copilot.microsoft.com](https://copilot.microsoft.com/) only so you can tell the chat app apart.

Sign-in reuses the Entra public client. Add the delegated Azure Cognitive Services permission `user_impersonation`. The token scope is `https://cognitiveservices.azure.com/.default` (plus `openid`, `email`, and `offline_access`). On the Foundry resource, give the account the Cognitive Services OpenAI User role. Paste the endpoint, such as `https://your-resource.openai.azure.com`, and the deployment name. Chat calls `POST /openai/deployments/{deployment}/chat/completions?api-version=2024-10-21`.

After sign-in or a successful key test, Refresh tries to list deployments on the data plane (`api-version=2023-03-15-preview`, then `/openai/v1/models`). The supported management list needs a different token and your subscription id, so a failed list leaves the deployment name you typed. A key from [ai.azure.com](https://ai.azure.com/) is the other option. The key goes in the `api-key` header.

### Ollama

No key. Base URL `http://127.0.0.1:11434`. Refresh reads the models pulled on this computer.

If a key is rejected, or a refresh fails, `brief doctor`, Test, and the daily run say so in plain language. A rejected xAI key, for example, says to get a new one at console.x.ai. A failed Gemini or Azure refresh says to reconnect in the wizard. The failure is not silent, and it is not reported as a JSON problem.

Quotes default to a curated list shipped with the program, copied exactly, with the translation named. Set `quotes.mode` to `model` if you would rather let the model choose, and tell it to mark unsure lines as paraphrase. You can add your own file with `quotes.file`.

## Privacy

1. The brief is sent only to you. If the recipient does not match the from address, and is not listed under `own_addresses`, the program refuses to send.
2. `exclude_topics` and `exclude_senders` are applied in code before the model call, and the model is told not to mention those topics. A matching sentence in the finished text is dropped too. The email does not say which topic was removed.
3. `minimal_data: true` sends titles, times, and senders only. Message bodies and snippets are left out.
4. Logs record time, status, and counts. They do not record the brief, message text, or secrets.
5. Source access should be read only where the provider allows it: a secret ICS link, a read-only IMAP password, or the read scopes from Google and Microsoft sign-in. Sending the brief from that account is optional and adds only the send scope.
6. Archived HTML stays on this computer, in `~/.morning-brief/archive`, mode `0600` when the system allows it.
7. One local date gets one send. A marker file blocks a second send the same day. `brief run --force` overrides that. A lock also stops two overlapping runs from both sending.
8. Schedule times in the model output are kept only when that time appears in the calendar input.
9. Check your model provider's data retention settings if you send real mail and calendar text to a hosted model. The sample writer and Ollama keep that text on this machine.

## Chat adapter

Chat is off by default. An export file is a JSON list of `{time, channel, sender, text}`.

A live service is a small Python function. Set `sources.chat.adapter` to `your_module:gather`. The function receives the settings, a `secret(name)` lookup, and the current time, and returns `{"yesterday": [...], "today": [...]}`. It must only read. The interface is documented at the top of `src/morning_brief/sources/chat.py`.

## FAQ

**The wizard will not open.** Run `brief setup --no-browser` and open the printed URL on this computer. The server refuses any address other than localhost.

**Doctor says the keychain could not be reached.** Export the named variable in the same environment that runs `brief`, or run the wizard from a logged-in session where the OS keychain is available. Do not put the secret in `config.yaml`.

**Nothing arrives.** The computer may have been asleep, or the job may not see your keychain. Read `~/.morning-brief/brief.log` and run `brief doctor`.

**It arrived twice.** Two schedulers are installed, or something called `brief run --force`. Keep one schedule. The marker for today is `~/.morning-brief/state/sent-YYYY-MM-DD`.

**The time is wrong.** The scheduler uses the computer's local clock. A cloud cron that runs in UTC will be hours off. This program's launchd, cron, and Task Scheduler entries use the local hour and minute.

**The model reply was not JSON.** The program retries once. If it still fails, the HTML is not sent. Lower the temperature, press Test on the model screen, or use the sample writer.

**A recurring meeting is missing.** ICS expansion covers a normal weekly rule. If a calendar is unusual, use the provider's own "secret address in ICS format", which often already expands recurrences.

**Can I change the lens?** Yes. Stoic, Buddhist, Taoist, secular mindfulness, or a custom sentence in `lens.custom_description`.

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Tests cover config, prompts, topic filtering, HTML rendering, the sample pipeline (including one-send-per-day), calendar parsing, and schedule install. Schedule tests use a fake command runner. They do not touch your real crontab.

## License

Public domain, under the Unlicense. See `LICENSE`.
