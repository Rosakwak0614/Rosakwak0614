# Liquidity-Aware Volatility Forecasting

**Academic team project · Python, LightGBM, GARCH-family models · Interactive HTML prototype and research case study**

**[Launch interactive HTML prototype →](https://ji1isu.github.io/FINANCE8APP/final_tool_v4.html)**

## Research question

Does a stock's liquidity profile affect which model performs best for short-horizon realised-volatility forecasting? The study compares 60 stocks across liquid, mixed and illiquid groups rather than assuming a universal winning model.

## Approach

- Use order-book data from the Optiver Realized Volatility Prediction competition.
- Compare GARCH-family specifications, EGARCH-X, HAR-RV/WLS and LightGBM.
- Evaluate forecasts using QLIKE and MSE; compare regime recommendations with empirical model winners.

## Reported results

| Finding | Reported result |
| --- | --- |
| Recommendation agrees with empirical winner | 52/60 stocks (about 87%) |
| GARCH-family winner in liquid group | 19/20 stocks |
| LightGBM winner in illiquid group | 20/20 stocks |
| LightGBM exact winner among all candidates in mixed group | 13/20 stocks |

The 87% is **model-selection agreement**, not price prediction accuracy or investment return. The report separately states that LightGBM beat the GARCH baseline on 16/20 mixed stocks; this is a different comparison from being the exact winner among all candidates.

These results are transcribed from the team report. Model-training code and original research data were not included in the supplied portfolio folder, so this repository does not claim a reproduced backtest.

## Demonstration

The team's browser-based prototype includes:

- **Overview:** liquidity regimes and model-selection context.
- **Stock Analysis:** stock-level results and forecast visualisations.
- **Pipeline Comparison:** comparison of forecasting approaches.
- **Session Lookup:** CSV upload, regime classification and proxy-forecast scoring with QLIKE and MSE.

For the upload demonstration, supply `time_bucket`, `BidAskSpread_mean` (relative spread as a raw decimal) and `RV` (realised variance) at the expected 10-minute bucket frequency.

The upload evaluator uses JavaScript proxy engines; its scores are not the Python research pipeline's validated results. Inputs must match the intended frequency and units. Daily High–Low ranges and absolute daily returns are not substitutes for bid–ask spreads and realised variance for empirical validation.

## Limitations and next steps

- The report describes both within-session bucket holdouts and an across-session temporal split. Their implementation needs checking against the original model code before claiming leakage-free validation.
- Static stock-level regimes may miss changes within a stock.
- No live execution or transaction-cost evaluation is demonstrated here.
- The personal division of model-development work is not documented in the supplied report; findings are attributed to the team.

## Source and attribution

Based on the DATA3888 Finance Group 8 report, *Dynamic Volatility Forecasting: A Liquidity-Aware Regime Strategy* (S1 2026). The report and dashboard are team work. Raw report PDFs containing student identifiers are not redistributed in this public package.
