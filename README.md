# Sports Betting EV Engine (MeewMa 4.0)

Finds **positive expected value (EV+) bets in NBA and WNBA over/under totals**. It uses Pinnacle's odds as the market
reference, removes the bookmaker's margin, and calculates the minimum odds worth taking at a recreational sportsbook.

**Stack:** Python, SQLite, pandas, SciPy, Streamlit, Altair, GitHub Actions.

## How it works

1. **Capture.** Stores totals odds from The Odds API in SQLite. Rows are only added, never overwritten.
2. **Fair price.** Removes the margin: `p_fair = (1/odds) / sum(1/odds)`.
3. **Fair total (μ).** Solves for the expected total with a Normal distribution, using a continuity correction and
   handling pushes (ties) on whole-number lines.
4. **Minimum odds.** Requires an EV of at least 1%. EV is the average expected profit per unit staked.
5. **Stake size.** Uses quarter Kelly, capped at 2% of the bankroll.
6. **Validation.** Tracks closing line value (CLV): the EV of each bet measured against Pinnacle's closing odds.

**Example.** If the fair total is 224.5, over 222.5 wins about 54.4% of the time. At odds of 1.91, the EV is
`0.544 × 1.91 − 1 = +3.9%`, so the bet qualifies.

## Project status

The system is in a paper-trading phase, so there are no performance results to report yet. The NBA standard deviation
(σ = 18) is an initial assumption that will be replaced once it is measured with collected data.

## Setup

```bash
git clone https://github.com/Alejandro-Tello/sports-betting-ev-engine.git
cd sports-betting-ev-engine
uv venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
uv pip install -r requirements.txt
```

Copy `.env.example` to `.env` and add your own [The Odds API](https://the-odds-api.com/) key.

## Usage

```bash
python src/capture/capture_odds.py --league nba --type pre_apuesta   # save current odds
streamlit run app/streamlit_app.py                                   # open the dashboard
```

The dashboard needs at least one capture. This repository contains no data, API keys or betting records.
The dashboard, code comments and command-line messages are in Spanish.

## Project structure

| Path | Contents |
|---|---|
| `src/capture`, `src/storage` | Odds capture and SQLite storage |
| `src/pricing` | Margin removal, fair total and minimum odds |
| `src/bets` | Bet journal, Kelly staking, settlement and CLV |
| `src/results` | Final scores from `nba_api` |
| `app` | Streamlit dashboard |
| `docs/captura.yml.example` | Example of scheduled captures with GitHub Actions |

The calculation modules include their own checks. For example: `python src/pricing/devig.py`.

## Disclaimer

Personal project for educational purposes. It is not financial advice and does not guarantee profits. Betting involves
the risk of losing money.

Copyright (c) 2026 Alejandro. All rights reserved.
