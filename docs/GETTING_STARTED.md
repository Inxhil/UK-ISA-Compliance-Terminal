# Getting started

A step-by-step guide to installing and using the **UK Stocks & Shares ISA Command Centre**, written for someone who has never used a terminal app before. Allow about 10 minutes.

> **Quantitative modelling and personal handbook tool only. Not FCA-regulated financial advice.**
> It turns rules *you* wrote into flags and arithmetic. It does not know your circumstances.

**What you need**
- A Windows 10/11, macOS or Linux computer.
- **Python 3.11 or newer** (free; step 1 shows you how).
- An internet connection for live prices. Without one, the app still runs on demo data.
- **No accounts and no API keys are needed.** Keys are optional extras (see [Free API keys](#free-api-keys-optional)).

**Your privacy in one paragraph:** everything runs on your computer. Your holdings, balances and contributions are never sent anywhere. Only ticker symbols (such as `VUAG.L`) and any search text you type are sent to the free data providers. Your personal files are kept out of Git automatically.

---

## 1. Install Python

**Windows**
1. Go to [python.org/downloads](https://www.python.org/downloads/) and download the latest Python 3 installer.
2. Run it and **tick "Add python.exe to PATH"** on the first screen, then click *Install Now*.
3. Open a terminal (press the Windows key, type `Windows Terminal` or `PowerShell`, press Enter) and check:
   ```bash
   python --version
   ```
   You should see `Python 3.11` or higher. If Windows says `python` is not recognised, try `py --version` and use `py` instead of `python` for every command in this guide.

**macOS:** install the latest Python from [python.org](https://www.python.org/downloads/), or with Homebrew: `brew install python`. Check with `python3 --version` (use `python3` wherever this guide says `python`).

**Linux:** install Python 3.11+ with your package manager (for example `sudo apt install python3 python3-pip python3-venv`).

## 2. Download the project

- **Easiest:** on the [GitHub page](https://github.com/Inxhil/UK-ISA-Compliance-Terminal), click the green **Code** button → **Download ZIP**, then unzip it somewhere you will remember (for example your Documents folder).
- **If you use Git:** `git clone https://github.com/Inxhil/UK-ISA-Compliance-Terminal.git`

Inside the unzipped folder, open the **`isa-terminal`** folder. Everything below happens inside it.

## 3. Open a terminal in that folder

- **Windows:** open the `isa-terminal` folder in File Explorer, click the address bar at the top, type `powershell` and press Enter. (Or right-click an empty space and choose **Open in Terminal**.)
- **macOS:** open Terminal, type `cd ` (with a space after it), drag the `isa-terminal` folder into the window, and press Enter.
- **Linux:** open a terminal there, or `cd` into it.

Make the window **large** (maximise it). It works from 30 rows tall, but at least 150 columns × 40 rows looks best. **Windows Terminal** is recommended for full colour.

## 4. Install the requirements

```bash
pip install -r requirements.txt
```

If `pip` is not recognised, use `python -m pip install -r requirements.txt` (or `py -m pip install -r requirements.txt` on Windows).

*Optional but tidy:* install into a private "virtual environment" so nothing else on your computer is touched.
```bash
python -m venv .venv
```
Then activate it: `.venv\Scripts\activate` on Windows, `source .venv/bin/activate` on macOS/Linux. Run the `pip install` command above afterwards. You re-activate it each time you open a new terminal.

## 5. Try it with demo data

```bash
python terminal.py --demo
```

This uses **fictional prices and a fictional portfolio** and needs no internet. Look around, and press **`q`** to quit when you are done.

**How to move around**

| Key | What it does |
|---|---|
| `1` – `5` (or `F1` – `F5`) | Switch screens: Command Desk, Watchlist, Tear-sheet, Handbook, News |
| `[` and `]` | Previous / next screen |
| `?` | Help |
| `l` | Change the detail level: **Beginner** (plain English), Intermediate, Advanced |
| `r` | Refresh the data |
| `/` | Search for any ticker |
| `s` | Stress test: "what if markets fall?" |
| `+` | Log a trade |
| `F12` | Report a problem: shows privacy-safe diagnostics you can copy (your amounts are hidden) |
| `Esc` | Close a pop-up window |
| `q` | Quit |

Chart keys (on screen 3, the Tear-sheet): `g` chart type, `w` weekly candles, `v` volume, `n` compare with a benchmark, `x` crosshair, `←` `→` to scrub along the chart.

**Tip:** press `l` until it says **Beginner**. It shows the same numbers with plain-English explanations and no jargon.

## 6. Make it yours: the setup wizard

```bash
python setup_isa.py
```

The wizard asks plain questions; **pressing Enter keeps the suggested answer**, and you can stop any time with `Ctrl+C`. Anything it had already saved stays saved (with a `.bak` of the old file), and nothing further is changed. It runs in two parts:

**Part A: your holdings** (it offers this first, and you can skip it)
1. *Start fresh or add to your records.* Choose fresh to replace the sample portfolio.
2. *Which kind of account?* ISA, Lifetime ISA or GIA, and which broker (for example `Trading 212`).
3. *For each holding:* type the ticker (for example `VUAG.L`, `MSFT`). The wizard **checks it against live prices** and offers corrections (typing `VUAG` offers `VUAG.L`).
4. *How you know the amount:* a number of shares, or today's £ value.
5. *Cost basis* (what you paid). It is **optional inside an ISA** (leave it blank and profit/loss is simply not shown for that holding) but **required in a GIA**, because capital gains tax needs it.
6. *Cash* in each account, and *target percentages* for each holding (or "use today's weights").

**Part B: your settings** (four short questions)
1. **Experience level:** Beginner, Intermediate or Advanced.
2. **Allowance:** how much of this tax year's £20,000 is *still remaining*, and how much of what you have used went into a Lifetime ISA.
3. **Monthly investing:** how much you plan to invest each month.
4. **API keys:** optional; press Enter to skip both.

At the end it prints a summary of what it changed and asks **Open the terminal now? [Y/n]**. Press Enter to start the app straight away. If your cash target differs from the cash reserve in your handbook, it also offers to set the handbook to match (press Enter to accept), so the health check has nothing to warn about.

**What it creates** (all in the `isa-terminal` folder, all private to you):

| File | Holds |
|---|---|
| `config.yaml` | Your accounts, tickers, targets and settings |
| `data/holdings.csv` | What you own |
| `data/contributions.csv` | What you have paid into your ISAs this tax year |
| `data/trades.csv`, `data/journal.csv` | Trades you log in the app, and your notes on them |
| `.env` | Your API keys, if you added any |

Each time the app changes one of these files it keeps the previous version next to it as `.bak`.

## 7. Run it for real

```bash
python terminal.py
```

The first start can take a few seconds while prices load for the first time; later starts paint instantly from saved data and refresh in the background.

**Reading the status bar**

| You see | It means |
|---|---|
| `FEED: LIVE` | Prices are current. |
| `FEED: COOLDOWN 4:30` | A data provider asked the app to slow down; it is using saved data and will retry. |
| `FEED: FALLBACK` | The main source failed, so another one is being used. |
| `FEED: OFFLINE` | No connection; you are seeing the last saved prices. |
| `FEED: DEMO` | Fictional demo prices (you started with `--demo`, or the app had no live or saved data to show). Never rely on them. |
| `SAMPLE DATA` | You have not run the wizard yet, so the holdings are the fictional examples. |

A data problem never lowers your portfolio score; it only shows in this badge.

## 8. Your first ten minutes

1. **Screen 1, Command Desk.** The list on the left holds **signals**: flags raised when one of *your own handbook rules* triggers (for example a holding above your size limit, or an allowance deadline approaching). Select one to see *why* it fired. On the right: this month's **buy plan** (it never suggests selling) and your **allowance** for the tax year.
2. **Press `l`** to switch to Beginner if the wording is too technical.
3. **Screen 3, Tear-sheet.** Pick a holding to see its chart, analyst view, dividends and news. Try `g`, `w` and `n`.
4. **Press `s`** for the stress test. Choose a scenario (a market fall, a sterling move) and see what your own handbook rules say about it.
5. **Press `+`** to log a purchase. You get a **preview of exactly what will change** before anything is saved.
6. **Screen 4, Handbook.** Your rules in plain text, which is where the signals come from.

## 9. Change the rules

Your rules live in `handbook.md` (open it in Notepad or any text editor). Change a number, save, and press `r` in the app: the signals update straight away. The main README has a section, [Editing your handbook](../README.md#editing-your-handbook), with the common settings explained.

## Free API keys (optional)

The app works with **no keys at all**, using Yahoo Finance. Two free keys add more data sources for US shares, currency rates, analyst opinions and news. London-listed prices still come from Yahoo Finance.

- **Twelve Data** (twelvedata.com): free plan.
- **Finnhub** (finnhub.io): free plan.

Add them through the wizard (`python setup_isa.py`, step 4). Typing is hidden and they are saved only in `.env` on your computer. **Never paste a key into an issue, a chat or a screenshot.**

## Keeping things safe

- `python terminal.py --doctor` runs a read-only health check of your setup and tells you what to fix. It shows **no keys**, but it **does print how much of your allowance you have used**. To share it, use `python terminal.py --doctor --share`, which hides amounts and your home folder. Look it over before pasting it anywhere public.
- Back up your personal files (the table in step 6) like any important document. They are deliberately not stored in Git.
- Treat your `.env` file like a password.

## Updating to a new version

1. Copy your personal files somewhere safe: `config.yaml`, `data/holdings.csv`, `data/contributions.csv`, `data/trades.csv`, `data/journal.csv` and `.env`.
2. Download the new version (or `git pull`) and put those files back into `isa-terminal`.
3. Run `python terminal.py --migrate`, then `python terminal.py --doctor`.

The [changelog](../isa-terminal/CHANGELOG.md) lists what changed.

## When something goes wrong

| Problem | Try this |
|---|---|
| `python` is not recognised (Windows) | Use `py` instead, or reinstall Python and tick **Add python.exe to PATH**. |
| `pip` is not recognised | Use `python -m pip install -r requirements.txt`. |
| `ModuleNotFoundError: No module named 'textual'` | Step 4 was skipped, or your virtual environment is not active. Activate it and re-run `pip install -r requirements.txt`. |
| The screen is scrambled or colourless | Use **Windows Terminal** (not the old Command Prompt window) and maximise it. |
| Things are cut off | Make the window bigger (30+ rows tall; 150+ columns is best). |
| Nothing seems to appear after the wizard | The wizard offers to open the terminal at the end; if you said no, run `python terminal.py`. The first start shows loading placeholders and a notice for a few seconds. |
| `FEED: DEMO` or `OFFLINE` | Check your internet connection or a firewall. `python terminal.py --live` refuses to fall back to demo data, so you will see the real error. |
| The wizard does not recognise a ticker | Use the full ticker, such as `VUAG.L` for London-listed funds. Type the name into the search box (`/`) in the app to find it. |
| `--doctor` warns "handbook cash sleeve differs" | (The wizard now offers to fix this for you.) Two files each hold a cash target: `cash.reserve_target_pct` in `handbook.md` and `cash_target_pct` in `config.yaml`. Make them the same number (the buy plan uses the `config.yaml` value; the handbook rule uses the other). It is a warning, not an error. |
| Anything else | Run `python terminal.py --doctor --share` (or press **F12** in the app): it hides your amounts and home folder. If you still need help, [open an issue](https://github.com/Inxhil/UK-ISA-Compliance-Terminal/issues/new/choose), paste that output and describe what you saw. **Never include API keys or balances.** |

## Plain-English glossary

- **ISA allowance:** the most you can pay into ISAs in one tax year (£20,000 for 2026/27, all your ISAs combined). The tax year runs from 6 April to 5 April.
- **S&S ISA / Lifetime ISA (LISA) / GIA:** a Stocks & Shares ISA and a Lifetime ISA are tax-sheltered; a General Investment Account (GIA) is not. The LISA's £4,000 yearly limit counts *inside* the £20,000.
- **Handbook:** your own written investing rules. The app checks your portfolio against them.
- **Signal:** a flag raised when one of your handbook rules triggers. It is a prompt to look, not a recommendation.
- **Target / drift:** the share of your portfolio you want each holding to be, and how far it has wandered from that.
- **Sleeve:** a group of holdings with a job, such as "core index funds".
- **Tear-sheet:** a one-page profile of a single holding.
- **Look-through:** counting what is *inside* a fund (for example its sector mix) rather than treating it as one lump.
- **Stress test:** a "what if" calculation of a market fall or currency move on your portfolio. It is arithmetic on assumptions, not a forecast.

## Removing it

Delete the folder. If you used a virtual environment it was inside the folder, so it goes too. Nothing else is installed on your system apart from Python itself.

---

*Found something unclear in this guide? Say so in an issue and it will be fixed.*
