# Activity Streaks: Randomisation Testing and Robustness Analysis

**Academic team project · Python, NumPy, Pandas, SciPy**

## Research question

Do people have consecutive days meeting a step goal, and when do those streaks occur? The original analysis covers 33 participants over approximately one month, with a primary goal of 10,000 steps and a minimum streak of two days.

## My contribution

The notebook attributes Section 9 (conditional randomisation test) and the goal, wear-time and boundary checks in Section 13 to Rosa Kwak. Section 13.4 (near-miss analysis) is attributed to Jisu Song. The full notebook is team work; original section authorship and AI-use acknowledgements are retained.

For the chance test, each person's goal-meeting count is fixed, insufficient-data days remain in place, and met/not-met labels are reassigned across known dates. The statistic is the number of people with a confirmed streak, evaluated using 10,000 simulated arrangements.

## Reported findings

- 18/33 people had a confirmed streak; the conditional null averaged about 18.2, with a one-sided Monte Carlo p-value of about 0.72.
- This does not establish that streaks are random. It is a failure to reject this specific random-order null.
- Confirmed streak prevalence changed from 25 people at an 8,000-step goal to 18 at 10,000 and 14 at 12,000.
- Excluding boundary-cut streaks reduced the longest observed streak from 20 to 13 days.

The null does not preserve serial dependence or weekday patterns. Estimated wear time uses hours with at least one step and therefore cannot cleanly distinguish inactivity from non-wear.

## Relevance to analytical work

The project demonstrates null-model design, simulation-based inference and sensitivity analysis. These methods transfer to evaluating apparent patterns in other time series. This study uses activity data and does not evaluate a trading strategy or investment returns.

## Reproduction

Install `requirements.txt`. Place the original daily/hourly Fitbit files in `assgn2_raw_csv/` as `dailySteps_merged.csv` and `hourlySteps_merged.csv`, then run `analysis.ipynb` from this directory. The original analysis uses 12 April–12 May 2016. Check the licence and provenance of the source files before use. Raw participant data is not redistributed.

The results above are from saved outputs in the supplied original notebook. This cleaned copy has not been rerun with the original data in this environment.

## Public version

Raw participant records, saved outputs, participant identifiers in commentary and private course links are excluded. Section authorship is retained.
