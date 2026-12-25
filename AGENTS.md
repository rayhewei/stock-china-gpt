# StockChinaGPT V1 standing objective

Find A-share tickers for which at least one method achieves precision strictly
above 90% on that ticker. Evaluate each ticker, method and horizon separately.
Methods may differ across tickers or be reused. Never require a method to work
on other stocks. Market-wide results cannot qualify, veto or pause an individual
ticker's signal. Apply this rule to future V1 work, including agent instructions,
scheduled monitoring, validation reports and Slack.

- Keep the targets separate. Measure gains strictly over 10% within five
  trading sessions and strictly over 15% within ten. Keep next-open entry,
  non-overlap, locked-entry and sellability rules.
- For historical Slack screening, use completed predictions issued in the
  rolling 365-day window for that exact ticker and method. Require at least
  10 with precision above 90%, or at least 3 with every prediction correct.
  Exclude pending calls. A recent streak cannot erase a settled loss.
- One eligible method suffices. Group additional qualifying methods for
  the same ticker, close and horizon as optional corroboration. Show each
  method's own wins, total and precision. Never pool the records or infer
  greater accuracy from agreement without separate forward evidence.
- Keep experimental code under independent review. Respect administrative
  holds, fresh data and market coverage checks. Never place trades.
- Separate historical screening from demonstrated future performance.
  Preserve immutable prospective records. Report uncertainty and assess
  repeatability with unseen outcomes for each ticker, method and horizon.
  Use 2015–2025 for development and treat reused 2026 history as exploratory.
- For each confirmed, settled prediction miss, retain the original record.
  Require the failure analyst to separate observations from hypotheses,
  then the responsible horizon director to record a lesson, a follow-up
  test and a rejection criterion. Bring that evidence into later research.
  Pending calls and days without qualifying signals are not failures.
