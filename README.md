# inkpress

A personal morning newspaper, made by Claude, that runs as a **Home Assistant app**
(add-on) on a Raspberry Pi. Every morning it collects your news feeds, lets Claude pick
and summarise about ten minutes of reading, checks the result with plain code, and serves
it as a paged, old-style newspaper in the Home Assistant sidebar (phone, tablet, later an
e-ink panel). Every story has 👍 / 👎 buttons; the feedback is stored for a reader profile
that learns (in progress, see below).

German UI and German summaries (English articles stay English).

![front page](docs/front.png)

## How it works

```mermaid
flowchart LR
    A["collect (no AI)<br/>RSS feeds, article text,<br/>breaking news, market closes"] --> B["Claude 1: select<br/>+ group + order"]
    B --> C["Claude 2: summarise<br/>(Message Batch)"]
    C --> V["validate (plain code)<br/>sources, links, numbers"]
    V --> E["edition.json"] --> W["web app<br/>(HA Ingress)"]
    P["profile.md<br/>(your interests)"] --> B
```

- **Deterministic shell around the AI.** Claude does the fuzzy part (choosing,
  condensing). Code does everything that must be exact: every story keeps its sources,
  every link must be one that was collected, every number in a summary must appear in
  the source text, and the token budget plus a monthly spend cap are enforced in code.
- **One fixed page, scaled.** Every page is a 1404 × 1872 px canvas (an e-ink panel's
  resolution). The browser scales it to the screen, so phone, tablet and panel show the
  same layout. Pages are turned, not scrolled.
- **Least privilege.** The app has no open port (only HA's Ingress proxy may reach it,
  enforced in code), no access to Home Assistant itself (`homeassistant_api: false`), and
  the API key lives only in the app's options.
- **Plain files.** Editions, feedback and the profile change log are JSON / JSONL /
  Markdown on the app's `/data` volume, so they are part of every HA backup.

## Make it yours

Everything personal lives in `newspaper/`; the code doesn't need to change.

| File | What |
|---|---|
| `newspaper/paper.yaml` | title, dateline place, reader name |
| `newspaper/feeds.yaml` | sources (RSS), sections, the breaking-news source, the four market charts |
| `newspaper/profile.seed.md` | the starting reader profile Claude writes for; edit freely |

## Try it on your computer

Needs [uv](https://docs.astral.sh/uv/).

```bash
uv run inkpress dev            # sample edition, prints a URL you can open on a tablet in the same Wi-Fi
uv run inkpress feeds check    # does every source deliver?
uv run inkpress collect        # today's feeds → a "Rohfassung" without Claude
ANTHROPIC_API_KEY=... uv run inkpress edition   # a real edition with Claude
uv run pytest
```

On macOS the key can also come from the Keychain (`security add-generic-password -s
inkpress-anthropic-key -a inkpress -w`), so it never sits in your shell history.

## Install in Home Assistant

This folder is a local Home Assistant app: `config.yaml` describes it, the `Dockerfile`
is built on the Pi.

1. In HA install the **Samba share** app (or any other way to reach the Pi's local apps folder).
2. Copy this repository into the `local_apps` share as `inkpress/`
   (without `.venv`, `data-dev`, `out`). With rsync over Samba use `--inplace`.
3. **Settings → Apps → App Store → ⋮ → Check for updates**. Under *Local apps* pick
   **inkpress** → Install (the Pi builds it, ~5–10 min).
4. *Configuration*: paste your Anthropic API key, pick the model, run time and monthly cap.
   *Info*: **Show in sidebar** → **Start**.
5. Sidebar → **Zeitung** → *Redaktion* → **Jetzt Ausgabe erstellen** for a first edition.

Cost: with batches and the default model, expect a few euros per month; the
*Redaktion* tab shows tokens and cost per run. Set a spend limit in the Anthropic Console too.

## Status and roadmap

Working: collectors, Claude editor with validation and budget, raw fallback edition, HA app
with daily schedule, paged UI with up/down buttons, cost table, "Querbeet" discovery
section (a topic you vote up 3 times in 30 days gets its own section).
Next: Claude updates the profile from your feedback (each change logged and undoable),
then PNG output for a 10.3" e-ink panel.

## Notes

- Market charts use Yahoo Finance's unofficial chart endpoint; it can change without notice.
- Paywalled sources only contribute headline and teaser, never full text.
- Fonts (UnifrakturMaguntia, Libre Caslon Text, Old Standard TT) ship with the app under the
  SIL Open Font License, so the page makes no calls to Google Fonts.

## License

MIT, see [LICENSE](LICENSE).
