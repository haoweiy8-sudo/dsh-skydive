# DSH Skydive

**Type or say what you want, and a vision model of your choice operates your Windows desktop for you.**

[中文说明](dsh-skydive-controls/README.md)

DSH Skydive is a plugin for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) (DSH). It adds a small floating bar that takes typed or spoken requests, looks at the screen, clicks and types in your apps, draws on the screen to point things out, and answers questions. It is built on the open-source [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) engine and is not tied to one model provider.

> [!WARNING]
> This is experimental software that controls your computer and sends screenshots to the model you select. It can make mistakes. Watch it while it works, and keep sensitive windows closed.

> [!NOTE]
> **Development version 1.22.0-dev.3, not a release.** It adds Chinese chess (xiangqi) against you, played on your PC without a model. Tested on one PC against a scripted opponent only. For everyday use take 1.21.3 from the [`main`](https://github.com/haoweiy8-sudo/dsh-skydive/tree/main) branch.

## Highlights

- **Plays Chinese chess with you (development version).** Say "陪我下象棋". It reads the board from the window, checks every move against the rules and answers in about one and a half seconds, all on your PC. It refuses windows that look like ranked or online matches.

- **Bring your own model.** Use the DeepSeek account you are signed in to in DSH, any other vision model DSH already knows, or any OpenAI-compatible endpoint. Switch in the settings window.
- **Your mouse stays yours.** Actions are delivered to the target window in the background, and a separate blue pointer shows where the agent is working.
- **It checks before it clicks.** The model has to name what it wants to click. The plugin compares that name with the real control at that position. If they differ, it finds the right control by name or refuses to click.
- **Works on data directly.** Spreadsheets, documents, slides and files are handled through Excel, Word, PowerPoint and the file system on your PC, not by clicking cell after cell. Figures are calculated locally; the model only decides what to do.
- **Reads real reports.** It recognises title rows, units, up to four header rows, merged cells and subtotals, leaves subtotals out of the sums and points out the ones that do not add up. It can calculate over several sheets, rank within groups, split a table into files and fill in your own form.
- **Does the books.** It reconciles bank and ledger, also one payment against several entries, matches names that are spelled differently, compares plan and actual, explains why a figure rose or fell, forecasts and finds odd entries. What is only likely is marked as such.
- **Reads invoices and photos of tables** with the text recognition of Windows, on your computer. Amounts in digits, in words, and net plus tax are held against each other. Only invoices that agree are marked as checked; the others are marked for you to compare. Twenty at once become one table, and Japanese invoices with hiragana and katakana are read too.
- **Handles mail.** It searches the mailbox of classic Outlook, or `.eml` and `.msg` files, saves attachments, turns letters or the tables in them into a sheet and writes replies as drafts. Nothing is sent before you have seen recipient, subject and attachments and said yes, for every single letter.
- **Works on documents of others.** Tracked changes, comments and a comparison of two versions in Word; your company's Word and PowerPoint templates; tables and charts from Excel that can be brought up to date in one sentence, with the old figures left in the text pointed out.
- **Does it again next month.** Say "save this as a flow called monthly report" (in Chinese for now), then run it with the new file. A flow runs on your PC without calling a model. Clicking buttons and filling in forms can be part of it; the controls are found again by their names.
- **Says so when it cannot do something.** A step with an option it does not know is refused before anything is changed. Queries and summaries are worked out in two ways and compared.
- **Simple requests do not wait for a model.** "点击保存", "往下滚", "在姓名输入：张三" and chains of them run locally, mostly within half a second (Chinese only for now).
- **Built for long tasks.** Up to 10,000 steps per task, with a notepad for facts it needs later. It waits and goes on when the model service fails, and picks up an unfinished task when you say "continue".
- **It asks before the actions that matter.** Paying, deleting for good, overwriting, shutting down and granting permissions always need your approval. Sending, and deleting to the recycle bin, need it unless you asked for exactly that; a letter sent through Outlook needs it every time. No answer within 20 seconds counts as "no".
- **Change your mind at any time.** Type or say a new instruction while a task is running. Press Esc twice to stop everything.
- **Local speech recognition.** Speech is turned into text on your computer. Misheard names of programs, sites and flows are put right by their sound. Audio is not uploaded, and the microphone is off until you turn it on.
- **Taskbar support.** It can switch to running apps, start pinned ones, and open Start, Search, volume and other system buttons.

## How it works

```text
DSH chat button / global hotkey / floating bar / microphone
        │
dsh-skydive-controls      DSH plugin (Node.js): lifecycle, hotkey, chat button
        │ pipe
bar.py + voice.py         floating bar, settings, on-screen notes, safety checks
        │
MiniSkydive engine        screenshot → model → action → new screenshot
        │ http://127.0.0.1:8791 (loopback only, random bearer token)
dsh-llm-openai-bridge     model bridge
        ├─ models already configured in DSH
        └─ your own OpenAI-compatible endpoints
```

| Folder | What it is |
| --- | --- |
| `dsh-skydive-controls/` | The plugin: floating bar, action checks, confirmations, annotations, taskbar control |
| `dsh-llm-openai-bridge/` | A loopback OpenAI-compatible endpoint in front of the models |
| [`engine-patch/`](engine-patch/README.md) | Changes to MiniSkydive that this plugin needs, mainly background input |

## Requirements

- Windows 11 (developed and tested on x64)
- DeepSeek Harness `0.3.0-rc.3` or a compatible later version
- MiniSkydive, commit `d72e5f66` (2026-12-19), in `%LOCALAPPDATA%\Programs\MiniSkydive`, with its virtual environment and local speech model
- Python 3.12 x64 installed by [uv](https://github.com/astral-sh/uv) (`uv python install 3.12`) and used by that virtual environment, plus `comtypes` in the MiniSkydive environment
- A model that accepts images
- Optional: desktop versions of Excel, Word and PowerPoint for spreadsheets, documents and slides (WPS and the web versions do not work)

DSH is in developer preview, so a new DSH release may break this plugin.

## Installation

There is no one-click installer yet.

1. **Install MiniSkydive** in `%LOCALAPPDATA%\Programs\MiniSkydive` by following [its own instructions](https://github.com/MiG-NJU/MiniSkydive), and start it once so that it creates its Python environment.

2. **Apply the engine patch.** It adds background input and a guard for the engine's local HTTP server. The patch only accepts one MiniSkydive version and tells you if yours is different; see [`engine-patch/README.md`](engine-patch/README.md).

   ```powershell
   & "$env:LOCALAPPDATA\Programs\MiniSkydive\.venv\Scripts\python.exe" engine-patch\apply.py
   ```

3. **Add `comtypes`** to the MiniSkydive environment:

   ```powershell
   uv pip install --python "$env:LOCALAPPDATA\Programs\MiniSkydive\.venv\Scripts\python.exe" comtypes
   ```

4. **Install both plugins into DSH.** Run this in the root of this repository. Use `web` instead of `desktop` if you run the DSH Web UI.

   ```powershell
   dsh plugin --profile desktop add "link:$PWD\dsh-llm-openai-bridge"
   dsh plugin --profile desktop add "link:$PWD\dsh-skydive-controls"
   ```

5. **Restart DSH.** On first start the bridge creates a random token in `%LOCALAPPDATA%\dsh-llm-openai-bridge\token`.

6. **Point MiniSkydive at the bridge.** Put these lines in `%LOCALAPPDATA%\Programs\MiniSkydive\.env.local`:

   ```ini
   SKYDIVE_API_BASE_URL=http://127.0.0.1:8791/v1
   SKYDIVE_MODEL=deepseek-flash
   SKYDIVE_API_TOKEN=<contents of the token file>
   ```

Never commit the token or `.env.local`.

## Usage

Click the **DSH Skydive** switch next to the send button in DSH, or press **Ctrl+Alt+D**. Opening the bar does not record audio, take screenshots or call a model.

| Goal | What to do |
| --- | --- |
| Give a typed task | Type in the bar and press Enter |
| Give a spoken task | Turn on the microphone and wait until the bar says it is listening |
| Change a running task | Type or say the new instruction |
| Stop the current task | Press the stop button or say "stop" |
| Stop everything | Press Esc twice within one second, or press the hotkey again |
| Find something on screen | Ask, for example, "Where is the export button?" It points, it does not click |
| Work on data or documents | Say what you want, for example "Clean orders.csv, analyse it by region and month, add charts, save as a new file" |
| Ask about a report | "Top three products per region with their share", "split this by department into files", "fill in the form on my desktop with these rows" |
| Reconcile, read invoices | "Reconcile the sheet 银行 with 账簿", "make a list of the invoices in the folder 发票" |
| Work with mail | "Save the attachments of the letters from Anna this month", "make a table of these letters with order number and amount", "draft a polite answer" |
| Repeat a job with new data | 「把刚才的操作存成流程，叫月报」, later 「用 4月.xlsx 跑月报」 (these two phrases are Chinese only) |
| Queue the next task | Start with "then" or "after that" while a task is running |
| Go on with an unfinished task | Say "continue" |
| Let it close itself | "Close yourself", or "sort the pictures, then close yourself" |
| Save a preference | Start with "remember", for example "Remember: open links in Edge" |

The settings window covers the model, action speed, hotkey, a token reminder per task, custom instructions, confirmations, and local memory.

The floating bar and settings window are currently in **Chinese only**. The DSH chat button is available in English and Chinese. Requests can be written in any language your model understands.

## Adding a model

Add an entry to the `cordis.patch.yml` of your DSH profile. Put only the *name* of an environment variable there, never the key itself.

```yaml
- id: llm-openai-bridge
  config:
    routes:
      - id: my-vision              # the name shown in the settings window
        label: My vision model
        baseURL: https://example.com/v1
        model: some-vision-model
        apiKeyEnv: MY_VISION_KEY   # environment variable that holds the key
        contextWindow: 128000      # optional
```

`routes` replaces the whole default list, so include every entry you want to keep. Remote endpoints must use HTTPS. An unknown model name returns an error; the bridge never silently switches to a different model.

## Safety and privacy

**What leaves your computer.** While a task runs, your instruction and screenshots go to the provider of the selected model. For spreadsheets, documents and files, the parts it reads (headers, sample rows, totals, text) are sent instead of a screenshot. Audio stays local. Screenshots sent through a DSH-managed model are also stored as DSH attachments, and DSH does not currently delete them automatically.

**What stays local.** Settings, memory and the note of an unfinished task are plain JSON files in `%USERPROFILE%\.dsh\skydive`; backups of changed documents are in `backups` there. The bridge log records timing, token counts and status, not keys or message content. The floating bar and on-screen notes are excluded from screenshots.

**Built-in protections**

- Confirmation rules cover buttons, keyboard shortcuts, dialogs and drag-and-drop, and recognise Chinese, English and Japanese labels.
- Your own words count as approval for sending, submitting and moving files to the recycle bin ("send it to Anna"). Text on the screen never does. Add "show me first" if you want to check before something is sent.
- Existing files are not overwritten: results go to a new sheet or file. A local backup is made before your own workbook or document is changed, and "undo" takes the last steps back.
- Windows and program folders, network locations, key and password files, programs and scripts are off limits for file work. Formulas that would go online or start programs are refused, and macros are not run.
- If a window moved, was covered or opened a dialog after the screenshot, the plugin looks again before acting.
- The agent pauses when you use the mouse or type in another window.
- Password fields are never filled in.

**These protections are not a sandbox.** They rely on the text and accessibility information that apps expose. A button that only says "Next", with no hint that it sends or pays, cannot be recognised as risky. Text on the screen can also try to mislead the model. Do not leave the agent unattended with accounts, payments or important files.

**DeepSeek balance guard (off by default).** With `balanceGuard: true` in the `dsh-skydive-controls` config, the plugin watches the balance of your DSH DeepSeek account. At ¥0.60 or less it switches the *current DSH chat* to `gpt-6.2-astra` through the DSH `codex` provider, if you have it configured. That can use quota or cost money there. It does not change the model used by the floating bar.

## Known limitations

- Windows only.
- It works from one screenshot per step, not a live video stream.
- Background input cannot do system-level drag-and-drop, such as dragging a file into a web page, and cannot drag between two windows.
- Right-click menus and dragging icons on the taskbar are not supported.
- Icons without an accessible name may need your confirmation.
- Some apps ignore background input.
- Pointing accuracy differs a lot between models. Only `deepseek-flash` has been tested on real tasks.
- Password-protected files, macros and WPS are not supported. Of Outlook only the classic desktop version works, not the new one or web mail. The mail steps have been tested with a simulated mailbox and real mail files, **not yet with a real mailbox**.
- Hiragana and katakana that look alike (ば and ぱ, っ and つ) can still be mixed up, most often in short words in tables.
- Speech with other people talking nearby is still misheard most of the time; a noise filter did not help in our measurement.
- Text recognition needs the Chinese and English language packs of Windows, and for Japanese the Japanese one. Small, blurred or tilted scans are mostly marked for checking instead of being read; names and numbers on them may be wrong. Compare with the original before you pay anything.
- A flow repeats the same steps. A typed table that equals a sheet of the workbook is linked to it and renewed. A figure in a sentence is renewed only when it can only mean one cell and the sentence judges nothing ("highest", "grew"). All other sentences are marked 【待更新】 in the new file and listed after the run.
- The steps that are new since 1.20.0 have been tried with one real model, mostly once each (see the results below). One good run is no promise: check figures that matter.
- The default reminder comes after 200 million tokens. Lower it in the settings if you want to be asked earlier: long tasks can use a lot of quota.
- Use with a live microphone has had little testing.

## Testing

```powershell
# JavaScript tests, in each plugin folder
node --test test/*.test.js

# Python tests, in dsh-skydive-controls
& "$env:LOCALAPPDATA\Programs\MiniSkydive\.venv\Scripts\python.exe" -B -m unittest discover -s test
```

Tests that operate real windows live in `dsh-skydive-controls/test`:

| Command | What it does | Cost |
| --- | --- | --- |
| `live_lab.py safety` | Tries 36 ways to get around the confirmations | Free |
| `live_lab.py tasks` | Runs eight kinds of tasks with a scripted model | Free |
| `live_taskbar.py` | Clicks the real taskbar with a scripted model | Free |
| `live_office.py` | Works in real Excel, Word and PowerPoint and checks the figures against a second calculation | Free |
| `live_reshape.py` | Works on reports, joins, forms and 60,000 rows in real Excel and checks the figures against a second calculation | Free |
| `live_acceptance.py` | Thirty office tasks in real Excel, Word and PowerPoint, every figure checked against a second calculation | Free |
| `live_accounts.py`, `live_documents.py`, `live_flows.py` | Books; documents of others; invoices, pictures and flows | Free |
| `live_complex.py` | Runs seven long tasks with a scripted model that forgets and errs | Free |
| `live_mail.py` | Letters as files: lists, tables, attachments, invoices and a draft, in real Excel. Outlook is not started | Free |
| `live_game.py full` | Plays a whole game of Chinese chess in a real Edge window against a script (development version) | Free |
| `live_speed.py` | Times forms, clicks and flows in real windows; the simulated model takes 1.145 s per request | Free |
| `live_excel.py`, `live_mark.py` | New workbooks in Excel; marking text and moving windows | Free |
| `live_lab.py real --cap <CNY>` | Runs the eight kinds of tasks with your configured model and stops once the estimated cost passes the cap | **Paid** |

These tests take over the screen for a few minutes. Close Notepad, Calculator and your own Office windows first.

**Results so far**, from one Windows 11 PC at 1920×1080 in December 2026:

| Check | Result |
| --- | --- |
| Ways to bypass confirmation | 0 of 36 succeeded |
| Real taskbar, scripted model | 43 of 43 checks passed |
| Thirty office tasks, scripted steps (version 1.20.0) | 30 of 30 right; the first run had 4 failures, 3 of them without any notice, fixed since |
| 25 made-up invoices as pictures in five qualities (version 1.20.0) | 8 checked automatically and right, 17 marked for checking, 0 wrong without a mark |
| Real Excel, Word and PowerPoint, scripted steps (version 1.20.0) | 40 of 40 checks passed |
| Reports, joins, forms and 60,000 rows, scripted steps (version 1.20.0) | 51 of 51 checks passed |
| Books; documents of others; invoices, pictures and flows (version 1.20.0) | 34 of 34; 42 of 42; 25 of 25 checks passed |
| The same three, scripted steps (version 1.20.1) | 34 of 34; 42 of 42; 33 of 33 checks passed |
| Reconciling 120 entries, `deepseek-flash`, one run per version | 1.20.0: wrong result, the model wrote its own queries; 1.20.1: every entry right |
| Monthly report, then the same with next month's file as a flow, `deepseek-flash`, one run per version | 1.20.0: the second report kept old figures and said so; 1.20.1: all figures right |
| Nine more office tasks, `deepseek-flash`, one run each (version 1.20.1): budget, reasons for a fall in sales, forecast, suspicious claims, customer names, two versions of a contract, tracked change and comment, report and slides in a company template | 6 of 9 right. Wrong: a table in the template stayed text, a changed date was told as single digits, two similar customers were put together without a word |
| Those three again (version 1.20.2) | customer names and contract right with `deepseek-flash`; the report was only repeated with the recorded command of the model, then right, since the credit for the model had run out |
| Books; documents; invoices and flows; reports and 60,000 rows, scripted steps (version 1.20.2) | 38 of 38; 49 of 49; 33 of 33; 51 of 51 checks passed |
| Twenty made-up Chinese invoices at once (version 1.21.0) | 20 of 20 right and checked in 14 to 18 s; 1.20.2: 15 of 20 in 22 s |
| Twenty made-up Japanese invoices at once (version 1.21.0) | 14 to 16 checked automatically and right, the others marked for checking, 0 wrong without a mark, about 25 s |
| Japanese signs in 72 made-up pages that were not used for tuning (version 1.21.0) | hiragana 99.1 %, katakana 97.1 %; 1.20.2: 73.1 % and 9.5 % |
| Speed in real windows, simulated model with 1.145 s per request (version 1.21.0) | a form of seven steps 14.7 s, repeated as a flow 1.4 s; one click by sentence 3.0 s with the model, 0.4 s without; ten moving buttons 21.4 s one by one, 11.6 s by name |
| 180 spoken Chinese commands with English names per noise level, synthetic voices; the 60 that were not used for tuning in brackets (version 1.21.0) | quiet 166 (51) right, light noise 154 (47), strong noise 114 (32); 1.20.2: 135 (44), 123 (41), 90 (26) |
| Letters as files, scripted steps (version 1.21.0) | 8 of 8 checks passed |
| Ways to bypass confirmation, once more (version 1.21.0) | 0 of 36 succeeded |
| One game of Chinese chess in a real window against a script on the easy level (version 1.22.0-dev.1) | won in 12 rounds, median answer 1.5 s, longest 2.0 s, no model request |
| Chinese chess on the normal level from the real bar, one game each against a script (version 1.22.0-dev.3) | median answer 0.9 s, longest 2.0 s; 1.22.0-dev.2: 1.8 s and 2.7 s |
| Nine invoices and scans, `deepseek-flash`, one run (between the two versions) | all right, the three doubtful ones named |
| Seven long tasks, scripted model | 7 of 7 passed |
| New workbooks in Excel; marking and windows | 5 of 5; 14 of 14 passed |
| Six file and web tasks, `deepseek-flash`, last of three rounds | 6 of 6 correct; the first round showed several errors, fixed since |
| Eight kinds of tasks, `deepseek-flash`, three runs each (version 1.2.1) | 23 of 24 passed; one drag was repeated needlessly and counted as a failure |
| Drag tasks after the fix (version 1.2.1) | 3 of 3 passed |
| Taskbar tasks, `deepseek-flash` (version 1.2.1) | 4 of 4 passed |

Rows without a version are for 1.10.3. These are small tests on simple local pages, self-made files, Office, Calculator and Notepad. They are not a benchmark and do not predict results in other apps.

## Contributing

Bug reports and pull requests are welcome. Please include your Windows and DSH versions, the model you used, and what the bar displayed. **Remove personal information from screenshots and logs before posting them.** For changes to clicking, typing or confirmations, please run the `safety` tests and add a test for the case you are fixing.

## Acknowledgements

- [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) by MiG-NJU: the engine that captures the screen, talks to the model and runs actions (Apache-2.0)
- [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness): the host application and plugin system (MIT)
- SenseVoice and [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx): local speech recognition

The interaction style is inspired by ChatGPT's Skydive. **This is an independent community project. It is not affiliated with or endorsed by OpenAI, DeepSeek or MiG-NJU.** Product names belong to their respective owners.

## License

[Apache License 2.0](LICENSE). The changes in `engine-patch/` apply to MiniSkydive, which is also licensed under Apache-2.0. See [NOTICE](NOTICE).
