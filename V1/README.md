# StockChinaGPT V1

### Reviewing prediction misses

After a full horizon settles, the local forward ledger queues missed screened
calls by source, signal date, ticker, method and horizon. For legacy snapshots
that predate screening metadata, a separately verified Slack receipt can match
an existing frozen call in `state/forward/confirmed_alerts/<horizon>.json`.
This review metadata never changes frozen predictions or validation counts.

The next eligible autonomous turns prioritize the failure analyst, then
`director` for five sessions or `ten_director` for ten. The case remains open
until the diagnosis, uncertainty, lesson, test and falsifier are recorded.
Failed calls retry after an hour. The daily quota and pause switch still apply.
Recent reviews inform the relevant researchers and the supervisor. The
supervisor reports `open_prediction_reviews` in its local management status.

Case records and additional replay evidence stay in the local
`state/brains/research.db` tables `miss_cases` and `miss_checks`.
Historical examples are explicitly labeled and excluded from prospective
results. A review cannot change production filters or issue a Slack message.

长期目标见 [AGENTS.md](../AGENTS.md)。对每只股票分别寻找至少一种命中率严格超过 90% 的方法。同一方法可用于多只股票，个股也可采用不同方法。其他股票的表现不能决定这只股票是否入选。历史筛选结果和未见数据上的前瞻验证分开报告。

研究范围由仓库根目录 StockTicker.txt 指定。共享数据位于 StockData/交易所代码.csv，按日期升序写入新浪财经未复权日线，价格单位元，成交量单位股。收盘后北京时间 15:15 才纳入当日数据。GitHub 使用独立缓存，本机文件不会随云端作业同步。V2 可直接读取同一目录。

## 复现

在项目根目录使用 Python 3.12 执行

```sh
python -m pip install pandas==3.0.1 numpy==2.3.5
python V1/fetch.py
python -m unittest discover -s V1
python V1/run.py check
```

check 只在本机生成报告。nightly 还会修改模型登记文件 registry.json。在 GitHub Actions 的 V1 页面下载 V1-reports，或在本地查看 V1/out。

## 判定与局限

- 2015 至 2022 年训练，2023 至 2025 年选择触发阈值。早期数据少于 250 行的代码按 2026 年前的记录顺序切分 70% 和 30%。总历史不足 250 行或验证不足时可以无信号。训练与验证末尾均剔除 5 行。四个基础模型分别为放量突破、强势回调、反转和正则逻辑回归。
- 收盘产生信号，同一股票同一方法隔至少五个市场交易日才重新计数。2026 报告仅统计年内有完整窗口的样本。price_precision 指此后第 1 至 5 日最高价严格超过信号收盘价的 110%。target 为对应的最低分位报价。precision 按第 1 日开盘价买入、第 2 至 5 日盘中严格超过买价的 110% 计算。次日无交易或一字板按未命中。停牌不会延长回测窗口。训练阶段按个股已有日线计算窗口。
- 预测的是窗口内突破门槛，未预测具体成交时刻或精确最高价。触价不保证成交，未扣税费、滑点，未复权会受除权除息影响。固定股票池有幸存者偏差，不同信号可能同日相关。Wilson 下限仅用于筛选，不构成收益承诺。
- 2026_methods、2026_pairs 分别汇总策略及个股策略。2026_over90 与 2026_price_over90 分别列出两种口径事后超过 90% 的组合。walk_summary 只用当时已经到期的结果选出高命中组合，再检查下一次。signals 记录入场价、首次达标日、窗口末日和失败原因。latest 含未通过筛选的研究信号，alerts 才是提醒。rolling 使用最近 365 个自然日内发出的已到期信号。
- 工作日北京时间 15:38 更新评估。五日和十日目标分别统计同一股票、同一方法近 365 个自然日内发出的已到期预测。个股须满足任一条件，即至少 10 次且交易口径命中率严格超过 90%，或至少 3 次且全部命中。只看最近三次连胜不够。Slack 逐条显示 Historical wins（命中次数/已完成次数及百分比），3 至 9 次全中的记录标为“小样本”。
- 两种条件均要求行情日期为当天、全池至少 95% 代码更新、策略已启用。仅需一种方法符合条件。多种方法同时符合时，Slack 将同一目标下的同一股票合并展示，各方法的命中记录单列。通过仓库密钥 SLACK 对应的 Slack API 令牌和 SLACK_TEAM、SLACK_CHANNEL 指定的工作区及收件人或 Incoming Webhook 提醒。重复手动运行 daily 可能重复发送。check 不发送。
- 每晚 22:18 以日期为种子生成随机交互特征逻辑回归并回测。每周优先研究合格个股中 Wilson 下限最高的候选。新实验代码仍需独立审查方可发布。每月按股票和方法分别报告近 90 天的表现，不因全市场表现停用方法。个股每天按滚动窗口重新筛选。

## Daily dashboard

The hosted dashboard displays the latest two closing screens, per-method historical wins and the Slack status of each triggered ticker. A shared password stored in the hosting service opens an eight-hour session. The page refreshes every two hours while visible. A hidden tab catches up once if overdue when reopened. Opening the page, choosing a date or pressing refresh loads data immediately. "Latest" follows new closes. Selecting a date keeps that close on screen until you switch back. The site retains the most recent 366 close dates in the selector and shows earlier signals from up to 30 preceding closes.

The V1 workflow checks the hosted dashboard every two hours even when nobody is viewing it. GitHub schedules the check at minute 23 of even hours in Shanghai. Actual start times can vary. On weekdays from 15:15 Shanghai time, a missing close triggers a fresh scan of both horizons in `check` mode. Otherwise the check stops without scanning. No extra Slack alerts or model promotions run on this schedule. Select `dashboard-refresh` in GitHub Actions to run the same check manually.

The daily and nightly runs still publish their validated screens directly. The monitor checks the current Shanghai close and both horizons, then passes a digest and successful daily notification flags to the dashboard job. That job checks the existing named `V1-reports` artifact against the digest before publishing. The dashboard check and publisher use short-lived GitHub identities. Neither receives the dashboard password or Slack credential. A successful daily Slack batch confirms delivery for that horizon. A skipped or failed notification leaves delivery unverified. A later check cannot remove a confirmed delivery.

To diagnose a stale page, inspect the V1 run’s named reports, dashboard validation and dashboard job. A missing, stale or inconsistent report leaves the previous close in place. A manual V1 run in `check` mode can refresh the current screen without sending a Slack message. The local research journals, supervisor controls and experimental work remain on the research PC.

### Price changes on signal cards

Each triggered ticker shows a separate record for every qualifying method and horizon. Select a hit to see its signal date, next-session opening price, first qualifying high, highest eligible high and window end. Each percentage is `100 × (high / next open − 1)`. The first high must strictly exceed the target on a positive-volume session from day 2 through day 5 or 10. The peak uses the same sellable sessions. Daily highs describe observed price moves and do not establish realized proceeds.

Historical hits use the original signal’s 365-day sample. V1 checks the dates and prices against the report, including the original number of completed predictions and wins. Forward hits require a previously recorded signal and a completed window. A call can appear in both lists on a later close. The dashboard marks that overlap and keeps the counts separate. A pending call does not count as a hit or a miss. Slack delivery status is tracked separately.

The dashboard job requests missing history and unsettled calls from the protected site after publishing the close. It uses the same run’s exchange calendar, signal reports and cached prices. Each history and outcome can be filled once. Later runs can retry missing evidence. The local dashboard also verifies forward results against the frozen local ledger.

The dashboard, downloadable daily reports and Slack alerts display the Chinese stock abbreviation next to the exchange-prefixed code. For example, `SZ002642 荣联科技` appears once in an alert, with a separate historical record for each qualifying method. Names are display labels only. Every screen still uses the code, method and horizon. A missing name leaves the code visible.

The local research refresh writes `V1/state/daily_screen/qualified-YYYY-MM-DD.csv` after both horizons are available. GitHub's `V1-reports` artifact includes the combined CSV and a `name_cn` column in the exported copies of `latest.csv` and `alerts.csv` for both horizons. The original inputs and prospective records are preserved. The previous-close comparison is blank when the runner has no previous archive.

The shared name directory in `V1/ticker_names.csv` uses the December 23, 2026 CNINFO A-share list and the codes in `StockTicker.txt`. Labels reflect that directory, including when displaying older closes. To update for renames or new listings, run `python V1/ticker_names.py StockData/universe/YYYY-MM-DD/cninfo.json` with the new local snapshot and include the generated directory in the next deployment. The builder checks for missing and ambiguous mappings before writing.

The [local dashboard](http://127.0.0.1:8765/?view=supervisor) displays the latest Shanghai close above every view. The panel refreshes every 60 seconds while visible and when you return to the tab. Select a date to keep an earlier close on screen, or select **Latest** to follow new closes. Expand **Methods & historical wins** for the separate records behind each ticker.

Each target counts distinct historically qualified tickers with an active, unpaused method. Qualification uses completed calls issued over the rolling 365 days for that ticker, method and horizon. It requires at least ten calls with precision strictly above 90% or at least three with every call correct. A ticker counts as a Slack signal when a qualified method also fires on that close. A confirmed receipt establishes delivery. Without a local receipt the board shows **Delivery unverified**. Opening or refreshing the board cannot send a Slack message.

The scheduled local research refresh archives the first validated screen for each horizon and close under `V1/state/daily_screen/`. The panel can also read earlier frozen screens and documented receipts from `V1/state/forward/`. A dash indicates missing history, and a count with a plus sign is a lower bound from receipts. On a quiet day the latest view also shows the most recent signals from the preceding 30 archived closes with their original date. Historical results do not establish future precision.

## 48-role research organization

V1 has 43 research and validation roles and five management roles. Each role uses a separate journal and fresh GPT-6.3 Astra Codex sessions. All roles share the same underlying model. A separate Python watchdog checks persisted results even if LLM access fails. Research decisions use the existing independent reviews and validation rules. The managers cannot edit code, loosen thresholds, authorize trading or send alerts.

### Autonomous research

The local [Agent brains dashboard](http://127.0.0.1:8765/?view=brains) shows which roles have run, measured results, open questions and the extra model calls consumed today. The journals live in `V1/state/brains/research.db` on this PC. The dashboard hides the six independent reviewers’ notes. These data stay out of Git. The local runner sends selected evidence and the role's own history to the signed-in Codex model for inference.

1. The supervisor rotates through the least recently served roles. Each model receives its mandate, up to three previous entries and eligible questions from colleagues. It chooses a hypothesis, expected outcome, condition for rejection and a local experiment or report. The host saves the plan before computing the result.
2. The experiment runner uses frozen breakout calls with mature labels. It can test one to four named or numeric conditions on information available at the signal close. Five-session and ten-session targets stay separate. The report compares the selected calls with eligible controls and with each condition removed, including stress-period retention. It reports coverage, counts, Wilson bounds and paired ten-date block intervals. Agents may also inspect existing coverage, failure, chart and forward reports. Managers can inspect workload counts.
3. A second model call evaluates the evidence, decides to replicate, revise, retire or abstain and sets a next question. Eligible agents can direct a question to one colleague on the local board. Ordinary research assignments reuse up to two of the role's own entries. The chief also sees recent measurements, including failed hypotheses. Web-enabled assignments, stress predeclarations and independent votes receive no journal excerpts. Reviewers can consult their own journal during separate research turns.

The existing Windows management task checks every 15 minutes. One eligible tick can run one role. Primary jobs and recovery take priority. A persistently incomplete track can yield time after both recovery attempts and a fresh idle watchdog reading. Each role completes at most one turn per market close. A ten-minute lease prevents concurrent turns. Failed stages can retry once after 15 minutes. Quota errors pause the extra work for an hour. A saved observation can be reviewed after the close changes. Scheduled work requires the PC, signed-in Codex access and available quota.

A full pass through 48 roles normally costs 96 extra model calls. The existing limit of 88 additional calls per Shanghai calendar day includes retries. A full rotation can span several days, with unserved and least recently served roles taking priority. This limit applies only to these turns. From the repository root, `python V1/brains.py --status` shows the roster. `python V1/brains.py --role director` requests one live turn subject to the same journal, lease and budget checks, without waiting for the idle scheduler. To pause just these turns, create an empty `V1/state/brains/PAUSE` file. Remove it to resume.

Model replies select bounded local computations. These turns have no shell or web access. They cannot publish a strategy, cast a formal promotion vote, change eligibility, trigger Slack or trade. The reused 2026 history and unadjusted intervals support exploration only. Independent, frozen forward outcomes remain necessary. Training the base model is outside this loop.

### Ticker-Specific Machine Learning Department

Open the [local ML dashboard](http://127.0.0.1:8765/?view=ticker_ml). The existing supervisor assigns eight GPT-6.3 Astra roles their own journals and experiment requests. They share the daily model budget. The CPU worker can continue measuring models while the LLM scheduler is busy.

| Research role | Responsibility |
| --- | --- |
| ML director | Prioritize under-tested tickers and follow up on unresolved results. |
| XGBoost researcher | Compare tree depths against a logistic baseline on one ticker. |
| LightGBM researcher | Check leaf support and stability over time. |
| CatBoost researcher | Test model sensitivity and overfitting. |
| Time-series researcher | Evaluate a time-delay neural network on lagged features. |
| AutoML researcher | Compare the bounded parameter search and selection risk. |
| Ticker model selector | Compare supported methods separately for each ticker and horizon. |
| Probability calibrator | Compare validation Brier scores before and after calibration. |

Run `./V1/install_ticker_ml.ps1` from the repository root to provision pinned CPU libraries under `V1/state/ticker_ml/packages` and register `StockChinaGPT-V1-TickerML`. The full installer includes this step. Windows runs the worker in a signed-in session every 15 minutes, at normal priority. One worker uses a single training thread, a separate SQLite lock, up to 480 ticker and horizon pairs and an eight-minute batch budget checked between pairs. The worker reads the shared `StockData` cache. A current snapshot requires matching V1 target reports and at least 95% coverage. Pausing the extra LLM turns leaves CPU work enabled. Create `V1/state/ticker_ml/PAUSE` to pause this worker and new requests. Remove it to resume. No GPU is required.

Use `python V1/ticker_ml.py --codes SH600000 SZ000001` for a limited run. The queue alternates requests and the least recently evaluated pairs across closes. A ticker may take multiple batches to be reached. Each completed panel is saved once per close. A new request for an existing panel gets the matching variant's stored evidence. A queued request has no measured result yet. Each role can revisit three prior requests, including expired ones.

1. Fit separately on the ticker's own data for gains strictly above 10% in five sessions and above 15% in ten. The panel compares two variants each of logistic regression, XGBoost, LightGBM, CatBoost and a time-delay neural network. It uses five trailing vectors built from OHLCV. Next-open entry, locked or missing entry, positive-volume sales from session two and non-overlap use the V1 definitions.
2. Train on 2015–2022, calibrate the log odds on 2023 and select on 2024–2025. Remove labels that reach the next block. Short histories can use a chronological 60/20/20 split entirely before 2026. Insufficient data or single-class training or calibration leads to abstention. Cutoffs come from four calibration quantiles. Compare supported variants by validation Wilson lower bound, sample count and Brier score. A validation selection needs at least ten spaced calls. This development criterion is separate from the two historical Slack screening paths.
3. Replay 2026 onward for exploration. Every supported family retains its own signal and rolling 365-day record, including non-leading families. Apply the historical sample screen to completed calls only. The displayed intervals are descriptive and do not correct for model selection. Neither a high validation score nor a perfect historical sample establishes future reliability.
4. Only signals observed on the same Shanghai evening after 15:15 can become prospective research records. Store the method revision, variant, cutoff, calibrated score and historical evidence. Settle once after the full horizon and sufficient ticker data arrive. Send historically screened misses to the existing failure-review queue. Independent review and unseen evidence are required before considering release. The department has no production registry, Slack or trading authority.

The local ledger is `V1/state/ticker_ml/research.sqlite`. Check `last_batch.json` in that directory for worker health and the current stage. The hidden launcher captures console diagnostics in worker.log. The dashboard reads `V1/out/ticker_ml/summary.json`. Separate `screened_5.json`, `screened_10.json`, `prospective_5.json` and `prospective_10.json` contain all matching ticker and method records. Libraries, data, journals and research results stay on the PC.

### Continuous supervisor review

Open the [supervisor dashboard](http://127.0.0.1:8765/?view=supervisor) for call capacity, experiment owners, queued and completed work, ML coverage and engineering checks. The management task refreshes the report on each cycle. Run `python V1/supervisor.py --reconcile` from the repository root for a local reconciliation without a new model call. It updates the portfolio, local board, engineering monitors and assignment records. The reports live in `V1/state/supervisor`.

- The supervisor groups ticker research by close, code and horizon. The five-session director and ten-session director own their separate cases. Specialists receive the relevant model, variant and reason. A validation example is a research assignment only. Methods retain independent histories. Management cannot change signal eligibility, trades or Slack rules.
- The chief receives incomplete track counts, waiting researchers, unreviewed measurements, missing inputs and the daily budget. The organization architect can reconsider staffing after a material incident as well as during the regular weekly review. Capacity is evaluated separately from forecast performance. A normal 48-role rotation needs 96 calls before additional reviews, so the 88-call daily limit requires rotation. Unserved and least recently served researchers take priority within the eligible work.
- Mandatory failure investigations get first priority, followed by completed experiments awaiting evaluation. A queued CPU job releases its researcher without spending a reflection call. A later turn checks the original close, owner, ticker, target, family, variant and registered plan before reflecting on the result. Earlier premature abstentions remain intact with any follow-up saved separately. Review reservations are recomputed on each turn. Misses require both the analyst's diagnosis and the responsible director's lesson, test and rejection criterion.
- The watchdog checks the ML task independently. An unreadable heartbeat, worker error or overdue run can trigger up to two recovery attempts per Shanghai day, at least 30 minutes apart. Recovery requires a ready Windows task, valid matching snapshots and no pause. A running worker retains its lock. The watchdog never kills an active training job or fills in a missed prospective call.
- Engineering requests are matched to a finite catalog. The architect or chief can request `Research monitor <policy> for <target> sessions`, using `dependency`, `capture`, `censoring`, `agreement` or `reviews` and a target of `5`, `10` or `both`. The supervisor generates a local JSON program, checks its integrity, runs positive and negative controls and independently reconciles current evidence. A check can become active, await evidence or revert. Unsupported requests stay in manual review. Only the reviewed monitor implementations can run. Text supplied by a model cannot execute as code. Dependency and capture notices are local board entries.

### Research portfolio and accountability

The [research portfolio](http://127.0.0.1:8765/?view=portfolio) shows all 48 roles, pending requests, input coverage, actual job order and forward comparisons. Management updates the rolling seven-day report every 15 minutes. The last report for each ISO week remains in `state/supervisor/weekly`. Run `python V1/portfolio.py` from the repository root to reconcile the board, reproduce new results and refresh the local report without requesting a model call. Reconciliation can post local assignment updates and retire deteriorating paper tests.

| Responsible role | Duty |
| --- | --- |
| Chief supervisor | Consider measured forward changes and uncertainty. Choose up to two eligible leads within the fair rotation. |
| Operations manager | Request a track priority, inspect the actual order and recover overdue requests. |
| Fundamentals and sector network | Verify dated disclosure and membership coverage before using those fields. |
| Research architect | Compare each challenger with the eligible baseline and simpler rules. |
| Meta-learning | Consolidate failed tests, identify equivalent rules and retire unproductive ideas. |
| Forward auditor | Check freeze times, maturity and matched controls independently. |

Promotion review always runs first. A requested track follows its prerequisites. Ten-session research depends on the stress plan, validation depends on that trial, and synthesis requires the quantitative, candle and discovery tracks. Every run records actual starts, returns, errors and elapsed time in `state/supervisor/dispatch`. A returned job may have reused a checkpoint. The main watchdog checks evidence of completion separately. A dedicated SQLite writer lock in `state/supervisor/research-worker.db` lets the watchdog detect a surviving Python worker even if Windows has stopped its launcher. The operating system releases the lock on worker exit. Research runs and overnight GPU training share that lock. Overnight GPU timings are shared job wall times, including data preparation. Role timings measure model calls. Timing and quota telemetry start with this upgrade.

A local handoff gets one owner and a deadline three Shanghai calendar days after posting. The recipient can accept or decline it with a reason. Only an explicitly linked completed action with measured evidence credits adoption. Missing inputs, abstentions and unrelated work leave the request unresolved. The board escalates overdue work once to operations and the chief. Private reviewers cannot participate in these handoffs.

The scorecard measures completed turns, reproducibility, novel measured tests, retirements, adoption, usage and audit integrity. The audit checks verify documented decisions and numerical eligibility where applicable. Individual votes are private. Approval rates do not influence scheduling. Unserved roles and the oldest previous close come first. Within a cohort, outstanding assignments precede positive matched forward evidence, the chief's nominated leads and evidence of adoption. Positive evidence needs at least 100 settled calls and a positive lower endpoint on the paired change interval. Both horizons remain separate.

### From a hypothesis to forward testing

1. Choose a falsifiable plan and check data availability for the whole intersection. The shared readiness report counts rows with usable features at the signal close. Present-day sector coverage alone cannot qualify older dates. Missing or stale reports cause abstention.
2. Check equivalent conditions, including renamed thresholds. Suppress a repeated primary on the same close and pause a retired version during the 30-day lookback. Record the plan identity, eligibility and timestamp in the journal before measuring.
3. Replay the frozen sample, compare every available ablation and stress control, and record a lesson. Reproduce completed public tests from the original archived inputs. The new scorecard cannot convert a retrospective measurement into a settled forecast.
4. A replication request can receive a blinded statistical review and separate chief decision only after exact reproduction, positive precision changes against all controls in both windows, a positive lower endpoint against the eligible control, 100 calls on 20 dates overall and 30 stress calls. Each decision uses a separate eligible idle turn and counts against the existing 88-call daily allowance. No private reviewer, stress planner, chief or web role can submit its own candidate through this path.
5. Only dual approval can register a paper comparison. Approved receipts bind the implementation, method, horizon and date. Up to 30 recent eligible lab rules per target enter later sessions if approved before 09:30 Shanghai time. Existing board rules take precedence over duplicates. The ledger records control calls alongside the candidate. A matched result with at least 100 settled calls on 30 dates and an upper 95% change bound below zero retires future observation. No paper receipt authorizes an alert or bypasses the separate five-vote promotion path.

After the market and context refresh, `python V1/forward.py --early` freezes the same-day base calls and available sources. `python V1/forward.py` adds any late eligible same-day sources before the long ten-session GPU study. The first timestamp and calls for a source are immutable. There is no historical backfill. Use `forward.snapshot(path, horizon)` to read the complete record including source receipts. Existing single-file records remain readable and closed. The report in `out/forward/summary.json` distinguishes capture times, unavailable inputs and deferred sources.

The roster in organization.py assigns each role one home department. A role can serve multiple workflows. The supervisor writes state/supervisor/roster.json and tracks nine workstreams, including the permanent candlestick workflow. A completed review may veto a candidate. Completion counts do not measure accuracy.

| Department | Count | Assignments |
|---|---:|---|
| Management | 5 | Chief supervisor, organization architect, operations manager, performance auditor, resource manager |
| Five sessions, gain above 10% | 4 | Director, market researcher, quant, expression engineer |
| Ten sessions, gain above 15% | 4 | Ten-session director, quant, filter engineer, evaluator |
| Alternative data | 5 | Capital flow, fundamentals, sector network, news and events, market microstructure |
| Computer vision | 6 | Chart design, visual patterns, CNN, vision Transformer, multimodal research, visual audit |
| Ticker-specific machine learning | 8 | ML director, XGBoost, LightGBM, CatBoost, time series, AutoML, model selection and calibration |
| Discovery | 4 | Gap analysis, research exploration, feature engineering, research architecture |
| Synthesis | 4 | Research synthesis, ensemble learning, contradiction analysis, meta-learning |
| Failure analysis | 3 | Failure attribution, regime analysis, stress design (experiment) |
| Independent validation | 5 | Statistics (reviewer), leakage, execution, overfitting (evolution), forward validation |

### Research and validation flow

```mermaid
flowchart TD
    M[Management and scheduling] --> O[Close-specific ticker assignments]
    O --> TML[Ticker-specific ML and CPU experiments]
    TML --> MR[Measured result review]
    MR --> O
    M --> A[Alternative data]
    M --> F[Failure and regime analysis]
    M --> D[Discovery and synthesis]
    M --> V[Vision and candle research]
    A & F --> T[Ten-session experiments]
    A & F & T & V --> Q[Five-session experiments]
    Q & D --> S[Registered challengers in shadow testing]
    T & V --> L[Local research ledger]
    S --> R[Frozen forward outcomes]
    R --> I[Five independent vetoes]
    I --> G[Weekly GitHub review]
    G --> C[Existing qualification checks]
    C --> N[Slack for qualified opportunities only]
```

New alternative, failure, ten-session and validation work resumes per market close in memory under each track name. The ten-session engineer selects two to four allowed signal-time filters. Python evaluates their intersection, individual filters and leave-one-out controls on mature breakout signals and a predeclared stress slice. Each completed plan can be tracked from the next available close in the local research ledger. The last 31 plan records are considered. These trials remain exploratory and cannot directly enter the alert registry. The director and managers receive findings from the new teams.

The optional StockData/alternative/capital_flow.csv and news_events.csv files contain code, published_at, observed_at and numeric value. Both timestamps must include a timezone. Only the preceding seven days of records published and observed by 15:00 Shanghai time are summarized. Missing feeds are reported as unavailable. No institutional flow or news is inferred from price bars. The existing industry and financial snapshots retain their own point-in-time limits.

A daily validation review provides research feedback only. For registry promotion, forward.py separately freezes exact challenger identifiers by horizon, method, implementation, source and shadow start. Local review requires at least 100 settled calls across at least 30 signal dates and a Wilson 95% lower bound above 90%. Five independent sessions see the same evidence without each other's votes. Only compact counts, identifiers, dates and boolean verdicts are shared through promotion_reviews.json. The weekly GitHub gate rejects missing, mismatched, vetoed, future or older-than-14-day approvals. Existing comparative, monthly ticker review and Slack checks still apply. Quota failures leave checkpoints pending. Rerun agents.py without --refresh to resume a slot using the current reports.

| Management role | Work |
| --- | --- |
| Chief Research Supervisor | Sets an hourly research question and focus for the next new quantitative cycle. |
| Organization Architect | Assigns two distinct specialties to the Director and Gap Analyst each ISO week and at month changes. Rotated assignments are retired and recorded. Permanent role changes remain proposals. |
| Operations Manager | Reviews missing stages, recommends recovery and prioritizes resumable research. Runs daily and hourly during incomplete cycles. |
| Performance Auditor | Reviews the last 30 days of available checkpoints, recent experiment results and method reliability daily and after close. The first monthly review adds a structural assessment. Completion counts measure recorded output, not causal contributions to returns. |
| Resource Manager | Selects 1–4 evaluation workers, 1–2 concurrent engineer and experiment sessions and a nightly GPU challenger each day. |

Run `V1/install.ps1` to install the research, supervisor, management, board and ticker ML Windows tasks. Use `V1/install.ps1 -ManagementOnly` to preserve the existing research task. The host uses China Standard Time. A signed-in session is required. Disable all five tasks to stop local automation.

- StockChinaGPT-V1-Supervisor checks nine tracks every 15 minutes. It requests at most two restarts per research slot with a ten-minute startup grace period, at least 15 minutes between attempts and a four-hour window. It leaves a running task alone. Task Scheduler enforces the 75-minute research limit. Old missed slots remain in the audit. Incomplete plans with an obsolete close move to superseded when a newer close covers at least 95% of tickers. Completed decisions stay frozen.
- StockChinaGPT-V1-Management checks for due reviews every 15 minutes. Validated answers are cached by period. A quota error pauses further management calls for an hour. Reviews get four attempts per period. A timed-out role can receive one additional probe after a later successful chief review. Existing assignments can cover an outage for up to 26 hours. Default research can continue without management input.
- From 21:00 to 06:00 management attempts one isolated GPU study per evening slot when research is idle, at least 2,400 MiB are free and GPU utilization is at most 50%. Two daily seeds compare a challenger against the 60-bar Transformer and original checkpoint. There are at most two training attempts. The managed study includes mature signals from 2026 onward. Repeated historical comparisons are exploratory. No automatic production checkpoint changes occur.

Inspect `V1/state/supervisor/health.json` for missing stages and diagnostics, `management.json` for manager errors, `plan.json` for assignments, `audit.json` for recorded completion and `organization/` for assignment history. The nightly subdirectory holds dated metrics, daily scores and checkpoints. Logs, generated plans, local market data and trained study weights stay off GitHub. GitHub Actions continues the existing market monitoring and Slack workflow.

## Research workflow

Windows Task Scheduler runs StockChinaGPT-V1-Research at 08:30, 12:30, 16:30 and 20:30 Beijing time on this Windows host. The PC needs a signed-in Windows session, network connectivity, Git push credentials, a signed-in Codex CLI with GPT-6.3 Astra access, and sufficient usage quota. Missed starts can run when the PC is available. The task uses the bundled Python runtime or python.exe. Run V1/install.ps1 once on a new machine. V1/nightly.ps1 refreshes StockData and runs the pipeline. Inspect V1/memory for logs and per-slot JSON records. Disable with Disable-ScheduledTask -TaskName StockChinaGPT-V1-Research.

The quantitative track uses seven distinct ephemeral read-only Codex sessions. The engineer and experiment agent use separate sessions with a common frozen input so the common stress period is chosen without seeing candidate scores. Up to eight distinct valid expressions share one feature and baseline computation per stock across up to four processes. Each formula retains its own pre-2026 cutoff and non-overlapping signal history. The shortlist favors candidates passing all numerical checks and then the strongest qualifying ticker by Wilson lower bound, with full-period results as a tie-breaker. All trial metrics go to the reviewer. If none pass, the leading failure is reviewed for lessons and cannot advance. The director prioritizes failures, the market researcher can search the web, the quant refines the hypothesis, the engineer writes a vector arithmetic expression, the experiment agent chooses a stress period and triggers the backtest, the independent reviewer audits the result, and the evolution manager records the decision and lessons. The last ten experiments inform new hypotheses. Each session has a 240 second timeout. The script stops on failure and a same-slot rerun resumes saved steps. No fallback model is selected. Model-provided references require independent verification.

Only validated arithmetic over the 13 existing causal features is interpreted. Backtesting stays in Python under fixed entry, exit and data-split rules. Repeated use of 2026 makes these exploratory results. A candidate needs at least 300 full-period and 100 stress-period observations, 20 signal dates in each, 40% precision and a higher Wilson lower bound than all four baselines in both samples, plus both agents' approval. This threshold admits a research candidate only.

Accepted formulas are added to the public repository in V1/proposals.json through a separate Git index. Research transcripts remain local. GitHub registers these candidates for prospective shadow evaluation at 22:18 Beijing time. Weekly comparisons use only outcomes from signals after registration. Existing monthly ticker review and daily Slack controls still apply. Scheduled checks read both registry snapshots from one fetched GitHub revision, falling back to local copies when offline. The local CLI uses the signed-in account and its usage limits. No API key is uploaded to GitHub. No trades are submitted.

## Permanent candlestick research

Every scheduled local run after a successful refresh evaluates a separate candle category, including when the quantitative slot is already complete. Two additional GPT-6.3 sessions let the reviewer and evolution manager assess candles independently, for nine sessions per complete slot. Each category has a separate checkpoint. The director receives the last three candle lessons. Each slot uses the same predeclared stress window as the quantitative track. If its plan or formulas are unavailable, the candle track defaults to the last 90 days or four fixed control formulas respectively.

The definitions in candles.py are V1 research conventions. They use positive-volume, non-flat bars and include five single-bar shapes, five two-bar formations, five three-to-five-bar patterns and three A-share-inspired setups as enumerated below.

- Single bars include hammer, inverted hammer, dragonfly doji, bullish marubozu and long lower shadow.
- Two bars include bullish engulfing, bullish harami, piercing line, tweezer bottom and bullish kicker.
- Three to five bars include morning star, three white soldiers, three inside up, three outside up and rising three methods.
- Contextual setups include an upper-wick breakout probe, a pullback three bars after a gain of at least 9.5% and a four-bar consolidation breakout after a rally. The surge proxy does not identify actual exchange price limits.

Each slot tests all 18 patterns alone and paired with one quantitative filter each, cycling through the engineer's expressions in order. The filter is fitted independently on pre-2026 data. The conjunction is applied before overlap suppression. The same bars, target, entry rules, performance gates, reviewer vetoes and forward evaluation apply to both tracks. Repeated tests on the same market data do not create new independent observations. Daily ranges and volumes are used after the fact to penalize locked or missing entries. Real opening fills remain unknown.

Reports live in V1/memory/candles/YYYY-MM-DD-HHMM with all.csv, stress.csv, stocks.csv and research_only.csv. The adjacent JSON records the formulas, controls, decisions and lessons. A label of candle:NAME: means a standalone rule. A trailing expression adds the filter. Unprefixed expressions are controls. Signals in research_only.csv include unapproved experiments and never directly trigger Slack. Approved candidates use a separate proposal ID prefix and must still pass GitHub forward review and the existing alert thresholds.

## Autonomous discovery

The four scheduled cycles retain the seven existing roles. The first successful daily refresh also starts the Knowledge Gap Analyst, Research Explorer, Feature Engineer and Research Architect. They may propose categories outside the current catalog. The analyst reviews failures and checks for structural blind spots on the first discovery of each month. The explorer can search the public web and records a source or an explicit verification limitation. References supplied by agents are leads for further review.

The engineer creates up to three executable indicators. Before seeing results the architect approves or defers the experiment, freezes the scope and chooses a stress interval. Only the first expression can advance. Others test whether components add value. The existing reviewer and evolution manager make separate decisions. The quantitative, candlestick, discovery and synthesis tracks together can use 48 Codex sessions per day before retries. Other departments, management and autonomous turns incur additional calls. The existing task requires a signed-in PC and Codex quota. Same-day retries reuse saved steps.

Each daily record lives in V1/memory/discovery/YYYY-MM-DD.json. The catalog.json index retains hypotheses, outcomes and deferred ideas. Recent lessons inform subsequent quantitative work. Category names and normalized expression trees are checked against previous experiments. This does not identify all mathematically equivalent rules. New data sources, paid subscriptions, unsupported operations and changes to trading permissions are outside the automated execution scope.

The interpreter in features.py accepts raw open, high, low, close and volume, arithmetic, absolute values, trailing means, standard deviations, extrema, correlations, percentile ranks and positive lags. Expressions are limited to 220 characters, 12 calls and windows of at most 120 stock bars. No generated Python statements or external data access are allowed. Missing or infinite scores are excluded. Standalone indicators use V1 training and validation thresholds. Breakout filters use the 80th percentile of at least 20 qualifying training scores within the frozen breakout signal. Only the existing fixed backtest code can evaluate these indicators.

Passing both review votes and the historical gates submits the category and primary indicator to the GitHub proposal registry with a separate ID prefix. Weekly review requires the existing comparative tests and the independent promotion gate documented above. Under-sampled discoveries expire at weekly review after 90 days. Active discoveries participate in recurring monitoring and monthly ticker review. The GitHub report discovery_categories.json lists proposal status. Existing Slack conditions still apply. A research result never places a trade.

## Cross-research synthesis

Once daily after discovery, four additional GPT-6.3 roles work with the latest completed quantitative, candlestick and discovery experiments. Rejected research can provide inputs. Research Synthesis proposes a hypothesis. Ensemble Learning freezes a weighted rule and chooses one primary model before the replay. Contradiction Analysis checks where signals conflict or duplicate one another. Meta-Learning compares the methods, recommends abstention or nomination and returns lessons to subsequent research. The independent reviewer and evolution manager retain separate vetoes. Same-day checkpoints avoid duplicate runs.

V1 recomputes the four component votes on the same stock and date before enforcing five-session spacing separately per method. B means breakout, Q quantitative, C candle, D discovery. A zero represents absence of a positive signal. The inputs can be correlated or nested. Weighted consensus needs at least two positive votes. Online stacking fits a per-stock logistic model on votes and the 20-session stock trend. Adaptive voting estimates each component's hit rate by stock and trend, shrinking sparse rates toward a fixed 30% prior with five pseudo-observations. Both learners start after eight fully matured, non-overlapping examples. They update only when the fifth market session has closed. Their 40% internal thresholds are experimental selection rules. All four components are fixed for a replay and may have been chosen using the same 2026 history. The later 180-day comparison is exploratory.

V1/memory/synthesis contains the dated research record, full.csv, later.csv, trends.csv, stocks.csv, disagreements.csv, precision_deltas.csv, outcomes.csv.gz and latest_research.csv. The disagreement table is descriptive and includes overlapping events. Read vote codes as four-character strings. Coverage counts accepted opportunities before spacing. Performance tables enforce spacing. Latest research rows are not alerts.

Only the primary may advance. In addition to the existing gates, it must beat each component in both periods, have a positive lower 95% bound for each full-period precision difference, and receive all three affirmative decisions. V1 resamples five consecutive signal dates in circular blocks 2,000 times with the same dates across methods and stocks. This check does not correct selection bias or repeated testing. Approved configurations are public data-only proposals. GitHub applies prospective review, monthly ticker review and the existing Slack requirements.

## Generative pretraining experiment

V1 includes a small causal Transformer trained locally on the supplied ticker universe. This research track runs independently of the 15 agent roles. It writes V1/out/generative reports after refresh on Windows and in GitHub Actions. The director receives the matching summary on its next new cycle. Frozen weights are sufficient for inference with NumPy and pandas. No generated trade or alert enters the Slack pipeline.

The model projects eight daily price and volume features to 32 dimensions with learned positions, four causal attention heads and one feed-forward block. It consumes up to 24 consecutive stock bars, with the prior close and volume needed to compute changes. Each training position predicts categorical next-bar close return, relative range and log volume change. The training loss sums their cross-entropies. Fine-tuning updates the whole backbone and a binary head for a strict gain above 10% relative to the next open on market sessions two through five. A locked or missing entry counts as a miss. A second copy of the original initialization receives only the identical supervised training, batch order and optimizer schedule. Only the pretrained arm receives the extra self-supervised computation.

Weights use data through 2024 only. Each arm's cutoff is the pooled 99th percentile of its own 2025 scores. All 2026 and later rows are evaluation data. Signals for the same stock are spaced at least five market sessions apart. Scores are uncalibrated. The supplementary equal-budget analysis takes five highest eligible scores per day regardless of cutoff and imposes the same spacing. The 95% interval for daily hit-rate differences uses 5,000 paired circular resamples with five-date blocks. The comparison is exploratory and runs on one seed and the current stock list. It does not account for survivorship, unadjusted corporate actions, execution costs or repeated research on the same dates.

Run these commands from the repository root to reproduce with Python 3.12 and the existing pandas and NumPy dependencies. Only training and the optional parity test require PyTorch. Retraining replaces checkpoints. The scheduled scorer never refits them.

```sh
python -m pip install torch==2.6.0
python V1/train_gpt.py
python V1/gpt_eval.py --freeze
python -m unittest discover -s V1
python V1/gpt_eval.py
```

The checkpoints directory stores generative.npz before fine-tuning, pretrained.npz and scratch.npz after training, training.json and limits.json. The portable scorer loads arrays without pickle. See summary.json for aggregate results, signals.csv for threshold outcomes, equal_budget.csv for matched selections and latest_research.csv for the latest research scores.

## Local RTX 3060 Financial Transformer

This local experiment uses the NVIDIA GeForce RTX 3060 Laptop GPU through CUDA. V1/gpu_transformer.py requires that device and exits on missing CUDA support. V1/setup_gpu.ps1 installs the Windows Python 3.12 CUDA wheel in V1/state/cu118, separate from the CPU runtime. The existing NumPy and pandas environment is required. No system driver installation is performed.

From the project root, run the following in PowerShell to set up a new machine and train the paired models.

```powershell
$python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
& ./V1/setup_gpu.ps1
& $python V1/gpu_transformer.py --train --batch 256 --epochs 2
& $python V1/gpu_transformer.py
```

This model uses 60 bars, two causal attention blocks, four heads and width 64. Training holds the tensor dataset on the GPU, uses FP16 autocast, FP32 parameters and gradient scaling. One copy first learns next-bar return, range and volume classes. The second copy starts supervised training from the same original initialization. Both use the V1 five-session outcome, 2015–2024 training, pooled 2025 score thresholds and exploratory evaluation from 2026. Architecture and context differ from the original CPU model, so their performance difference cannot be attributed to GPU hardware.

A training run creates a timestamped folder under V1/state/financial_transformer and promotes it to the local current checkpoint only after evaluation. To revert, restore the previous folder name in current.txt. The existing Windows research task scores that checkpoint after each refresh. If GPU scoring fails, unrelated research continues. Retraining the current checkpoint is explicit. GPU output stays local under V1/out/financial_transformer and feeds the director only when dates match. GitHub and Slack continue using their existing eligibility checks.

hardware.json records the selected hardware and a same-model FP32 timing comparison on 256 resident sequences. Timings exclude data preparation and transfers. The benchmark checks CPU and GPU outputs and causal prefix invariance. training.json records training losses, runtime and peak tensor memory. summary.json reports the threshold and five-picks-per-day comparisons. latest_research.csv contains unapproved research scores.

## Offline architecture study

From V1 with the local CUDA environment, run `python architecture_study.py` and then `python architecture_eval.py`. The first command trains all seven configurations twice, replacing study weights under state/architecture_study. Use --resume only after an interrupted run with identical data and settings. The evaluator requires all fourteen checkpoints plus checkpoints/pretrained.npz. It writes metrics.csv and daily.csv under out/architecture_study. Neither command changes the current model or sends alerts.

See [the December 2026 comparison](architecture_results.md) for the protocol and findings.

## Ten-session forecasts

Run `python V1/run.py check --ten` from the repository root. Local refresh and GitHub run this category alongside the five-session forecast. It refits breakout, pullback, reversal and logistic signals with ten-bar labels and ten-session spacing. The close generates a signal. The next tradable entry must be the following session's open, with positive volume and a non-locked range. A hit requires a positive-volume high strictly above 115% of that open on sessions 2–10. The price_hit column separately measures moves from signal close on sessions 1–10. The target column is a close-based reference. Missing or locked entries count as misses after maturity.

Reports live under V1/out/10d15. Nightly generated challengers and explicit administrative holds use registry_10d15.json. Five-day LLM proposals and neural checkpoints stay separate.

### Slack eligibility for both horizons

Each horizon uses its own rolling 365-day history of completed predictions for the same ticker and method. A record passes with at least 10 completed predictions and precision strictly above 90%, or with at least 3 completed predictions and no misses. A streak of three wins cannot erase an earlier miss in that window. Both paths require a fresh close, at least 95% market coverage and a released method with no administrative hold.

One method is sufficient. Other tickers' results cannot qualify or disqualify a signal. Market-wide statistics are diagnostics. The monthly review reports per-ticker results and never pauses a released method based on pooled performance. Experimental code still requires independent review for release. Explicit holds in `paused` take priority over release.

`summary.json` counts distinct tickers in `alerts` and ticker-method pairs in `alert_pairs`. Each row of `alerts.csv` preserves one method's history. Slack groups these rows by ticker within each horizon. Agreements do not multiply the number of observed outcomes or imply an accuracy improvement.

Each Slack line shows wins over completed predictions and the percentage, such as `Historical wins 11/12 (91.67%)`. Perfect records of 3–9 predictions carry the small-sample label `小样本`. Pending predictions and close-based price touches do not count as completed wins.

## Market and sector research

Run `python V1/context_study.py` after both forecast commands. Local refresh and GitHub Actions run this automatically. Reports under V1/out/context feed the supervisor and director when dates match. The study filters existing non-overlapping breakout events without replacing rejected positions. Both horizons retain their original outcomes. Filters cannot publish alerts. The quantitative engineer also screens equivalent formula rankings on 256 fixed synthetic vectors before spending time backtesting them. This is a heuristic.

- The market proxy uses the supplied universe. Breadth measures the share advancing, trend sums 20 equal-weight daily returns, and stress compares ten-day volatility with the prior rolling 80th percentile. Expansion requires positive trend, at least 55% advancing and no stress. Contraction requires negative trend and at most 45% advancing without stress. Remaining valid dates are mixed.
- Each ticker has up to five peers with the highest residual return correlations in 2023–2025, requiring 200 overlapping observations. The selective rule requires expansion, positive mean five-day peer excess return from at least three peers and a top-quintile five-day return in the universe.
- Eastmoney Data Center RPT_LICO_FN_CPD snapshots are stored by observation day under StockData/industries. The industry comparison requires at least two other same-industry stocks and excludes the subject from both industry and market averages. The financial screen requires positive weighted ROE and positive year-over-year revenue and net income growth. Confirmed signals require both screens and the selective rule. Missing snapshots or insufficient evidence prevent confirmation. Never backfill earlier dates with later classifications or financial reports.
- Each comparison.csv reports retained signals, precision, rejected precision, coverage and exploratory paired 95% intervals for precision changes using 2,000 circular resamples of ten consecutive signal dates. Empty intervals indicate insufficient support. No multiple-testing adjustment is applied. Sector and financial comparisons start on observed dates only. GitHub cache eviction can shorten that history. Local snapshots remain in StockData.

## Local prospective evidence

The Windows refresh invokes `python V1/forward.py` after scoring. Only a current Beijing close at or after 15:15 can create a record. The first observation for each date and horizon wins. The local files under V1/state/forward retain research picks, explicit abstentions and unavailable tracks. Keep this directory across upgrades. GitHub runners do not provide the durable history used here. Files are protected from replacement by this program, but remain editable by the machine owner.

The five-session control includes the original pretrained signals. Its volume variant requires three positive-volume sessions below their respective preceding 20-bar means followed by increasing volume on the signal day. GPU results are separated by checkpoint. Both horizons track the four base methods and the context study. Counts refer to stock-method calls, including paused research methods. They are not unique stocks or trade instructions.

Outcomes are recorded once after the entire window matures, using V1 calendar spacing and next-open rules. V1/out/forward reports pending and settled calls separately. A blank precision means no settled calls. Management receives this evidence separately from retrospective scores. These records cannot authorize alerts or override independent review.

Starting with the first new close after the ticker rule was installed, local forward snapshots also freeze which methods passed the historical screen for each ticker. Existing snapshots remain unchanged. Under `V1/out/forward`, `5d_tickers.csv` and `10d_tickers.csv` report settled outcomes for these pairs. The corresponding `5d_agreement.csv` and `10d_agreement.csv` separate solo and corroborated signals within the same pair. These are local research observations, not delivery receipts.

## Ten-session neural research

The local CUDA study uses two seeds per architecture. On a new installation run the following from the repository root with the configured CUDA runtime. Training replaces research weights for these configurations. Normal Windows refreshes only score the stored weights.

```powershell
python V1/architecture_study.py --horizon 10 --models transformer60 gru120
python V1/gpu_ten.py
python V1/neural_audit.py
```

Weights under V1/state/architecture_study/10d15 use pre-2025 training blocks. The target requires a tradable next open and a high strictly above 115% of entry in sessions 2–10. Each architecture averages its two scores. The 990 and 999 policies use the pooled 99th and 99.9th percentiles of 2025 scores, stored per checkpoint set. These percentiles are selection thresholds, not probabilities of success. Consensus requires both scores at or above their 99th percentile. Daily top-five ranking is a separate diagnostic. All policies observe ten-session spacing independently.

V1/out/gpu10 contains exploratory results from 2026 onward. Coverage counts accepted mature calls divided by eligible mature stock dates. The December 22, 2026 study found 161 hits in 386 calls across 137 dates for transformer60_999. Its observed precision was 41.71% with a Wilson lower bound of 36.90% and coverage of 0.23%. The two top-five portfolios differed by 0.71 percentage points in favor of the GRU. The paired ten-date block interval ranged from −2.84 to +4.09 percentage points. The same historical data informed several model comparisons.

The first same-day close after 15:15 Beijing time is recorded once under V1/state/forward/gpu10, separately from the original ledger. The version prefix identifies the weights. The forward.csv report excludes pending calls from precision. V1/out/neural_audit compares historical stock-method support and method-wide bounds for the five- and ten-session neural tracks. A passing historical screen alone cannot trigger an alert. The supervisor receives historical and prospective evidence separately. Weights and forward records stay on the Windows host.

## Visual candlestick research

The existing local Windows research task runs this track after the daily models. With the local GPU environment installed, run the following from V1 to resume the track manually.

```powershell
python -c "import agents, vision; vision.daily(agents)"
```

Each new close triggers one RTX 3060 experiment. The chart designer, visual pattern analyst, CNN researcher, vision Transformer researcher, multimodal researcher and independent vision auditor use GPT-6.3 Astra to review quantitative evidence. Python renders and analyzes the images. The LLM roles receive aggregate measurements. The director and supervisor receive review findings. Checkpoints in memory/vision allow unfinished reviews to resume and identical evidence to be reused. No visual policy can publish a Slack alert or modify a registry.

- vision_gpu.py builds two causal image views per eligible stock from 20 and 60 local bars. Each view has 24 vertical bins and separate rising body, falling body, wick, volume and trailing MA5 planes. The shorter view repeats each column three times. The neural networks see no ticker, date, label or future bar.
- A CNN, residual CNN, patch Transformer and contrastively pretrained CNN compete with a numerical OHLCV Transformer on identical windows. The contrastive model learns agreement under random volume and MA channel masking for 150 steps before fine tuning. The hybrid averages CNN and numerical probabilities. All models use two outputs with separate execution labels.
- The first run samples 3.5% of eligible 2015–2024 windows, requires the entire ten-session outcome by the training cutoff and draws 600 batches of 384 with replacement. Thresholds use a seeded 10% sample of 2025 scores. Local weights and thresholds stay frozen in state/vision. The initial study uses one seed. Changes to architecture, calibration or policy require a new version and a separate forward ledger.
- out/vision/summary.json reports exploratory 2026 and later results for each horizon. The daily top five use a per-method, per-stock cooldown of five or ten exchange sessions. Paired 95% intervals compare daily precision with the numerical control using 5,000 circular ten-session block resamples. They do not adjust for multiple comparisons. Calls and outcomes are in calls_5.csv and calls_10.csv. Files incumbent_5.json and incumbent_10.json compare the daily top five against existing V1 models on common dates. Eligible stock histories can differ.
- The abstention test takes the numerical 99th percentile calls and retains those at or above the 95th percentile of mean visual score. The existing-model comparison applies the same visual cutoff to matched pretrained and transformer60_999 calls. Compare hits, sample sizes and coverage together. These are different signal budgets.
- Only same-day data after 15:15 Shanghai time may enter state/forward/vision. This ledger records experimental calls separately by model and threshold version. Evaluation uses next-open entry, no locked entries, and strict sellable gains above 10% on sessions 2–5 or 15% on sessions 2–10. Immature outcomes stay pending. Survivor selection, unadjusted corporate actions, reused evaluation data and missed closes limit interpretation.

## Local agent research board

Open [the board](http://127.0.0.1:8765/) or [the experiment queue](http://127.0.0.1:8765/?view=experiments) on the research PC. The Windows task StockChinaGPT-V1-Board starts at interactive sign-in. Install or repair only this task with `./collaboration/install.ps1` from V1. The dashboard accepts read-only requests on 127.0.0.1. Other local processes with access to this account or endpoint can read research. Do not expose the port to the network.

- The 48 roles share a SQLite WAL database under state/collaboration/messages.db. Twelve channels include hypotheses, evidence, contradictions, data gaps, failures, market regimes, research candidates, peer review, collaboration, requests, directives and consolidated lessons. Completed checkpoints are imported idempotently. The first import reads up to eight recent records per track. Dates identify the evidence close. A thread can contain later commentary.
- The trusted Python runner assigns roles. Moderation, consolidated summaries and peer reviews have restricted publishers. LLM responses are data. The board never executes supplied code. Research prompts can receive up to three earlier or same-close excerpts with priority for mentions. Search combines SQLite FTS5 with local latent semantic indexing over recent and keyword-matched posts. Embeddings are computed in memory. Auditors and public web researchers receive no board excerpts. Initial votes remain in private local checkpoints. The board publishes only aggregate independent review decisions after all five votes.
- After a successful research cycle the regime analyst, synthesis researcher and chief supervisor conduct one exchange per consistent close. The manager can resume it while research is idle. Each stage has a saved answer and a maximum of three attempts per close. Disagreement across horizons is a reason to test a hypothesis. Supervisor approval only queues an offline replay of allowed filters. Filter order is canonical, duplicate plans are suppressed and priorities range from 1 to 3. A worker claims one task at a time with a 15-minute lease and at most three attempts.
- Snapshot inputs stay local under state/collaboration/snapshots. Both targets use the same filter specification with their own mature execution labels, control arms, stress slice and paired 95% intervals using ten-date blocks. Coverage is relative to breakout calls. Results in the knowledge base are exploratory, including findings from reused dates. Board experiments are CPU-only. Supervisor metrics include attempts, elapsed LLM time, duplicate requests, completed experiments, precision, coverage and uncertainty. Counters begin when instrumentation is enabled.
- The latest 30 completed plans can enter the local forward ledger starting at a later close, only if finished before that session opened. Each has a separate breakout control. No past calls are backfilled. The dashboard separates pending and settled outcomes. No automatic promotion is available from a discussion. Existing GitHub and Slack controls remain the only path for qualified opportunity notifications. No board text, research database or experiment queue is committed to GitHub.

### Forward comparisons on the board

The experiment queue distinguishes an upcoming first eligible close, a recorded close with no calls, pending predictions and settled outcomes. Plans completed at or after 09:30 Shanghai time must wait until a subsequent session. A stock and signal date in the filtered group must match the control's maturity date and result. Duplicate or unmatched calls invalidate the comparison. Coverage is the share of settled breakout calls retained. The change in precision is measured against all settled breakouts recorded for that plan, using the same ten-date block resampling as the historical study. Fewer than 30 control dates or 20 selected dates is insufficient for an interval. A change in settled counts generates one summary reply on the originating thread at the next board sync. The reply is research evidence only.

### Continuous organizational improvement

Open [Organizational discovery](http://127.0.0.1:8765/?view=supervisor) to see the chief's evidence, hypotheses, reviewer decisions, experiments and outcomes. The existing Windows management task refreshes observations every 15 minutes. A distinct, covered market close starts a discovery round even when no alert fired and both working-group trials are full. Both horizon reports must match the ticker universe and the regime report date. The scan waits for a completed close no more than four calendar days old.

The chief supervisor looks for an original question, including problems with its own management. It compares current and prior activity, department coverage, repeated work, experiments reaching review, unanswered mentions, handoff outcomes, delays and dispatch records. It sees the previous proposals and a record of its own last 30 rounds, including abstentions, incomplete reviews and experiments without a verified turn. It may abstain. A missing measurement is unknown. An explicit handoff decline is a recorded disposition. A reflection call only establishes that review began.

The chief and performance auditor work in separate read-only GPT sessions with web search and shell tools disabled. Discovery starts after five public roles have started planning, an hour of observation, or a later calendar date. At most one new proposal and one independent decision are accepted per close. Each stage allows one retry after 30 minutes for an invalid or interrupted answer. These are metered management calls, separate from the 88 daily autonomous research calls. Calls stop during quota cooldown or a pause. Repeated scans reuse the frozen inputs and decisions.

One additional experiment can run at a time. The chief must name an observed metric, direction and minimum change. An independent approval can authorize one of two temporary changes.

- **Planning order** moves one researcher ahead of unprotected peers with the same last completion date. Accepted assignments, oversight priorities, open reviews, mandatory failure work and the oldest-first rotation keep their precedence.
- **Cross-team context** supplies the planner with a count of tools used in up to ten completed plans from a named eligible peer during the prior 14 days. The digest excludes free text and private reviews.

Other changes, including new departments, code or supervisor capabilities, require an independently approved manual engineering request and acceptance test. Generated text cannot execute commands, grant permissions, alter ticker qualification, change alerts or place trades.

Approved trials start on a later close. The supervisor fixes the order as control, trial, trial, control. It requires a saved normal plan for the assigned role and a measurement at or after that turn. Each trial must beat its paired control by the specified minimum. Two further closes must maintain the gain against the control mean before a four-close monitored extension. Missing observations, unavailable participants or weaker results stop the intervention. Queued changes expire after 14 calendar days. Active changes have a 35-day limit from proposal. Short comparisons can guide staffing but cannot establish causality or improved stock prediction accuracy.

The local records live in `state/supervisor/discovery/`. The ledger keeps frozen model inputs, decisions and per-close observations. The dashboard reads `summary.json`. The `exposures` directory records planning turns. Create `PAUSE` in this directory to suspend discovery and interventions. The existing brains pause also applies. Running `python supervisor.py --discover` uses the same review limits as the scheduled manager. The existing `--reconcile` command remains model-free.

### Supervisor-initiated collaboration trials

The management task checks [Supervisor trials](http://127.0.0.1:8765/?view=workflows) every 15 minutes. The organization architect identifies a coordination problem using thread replies, unanswered mentions, earlier decisions, research completion and experiment evidence. The chief can accept or reject a new two-department working group. Approval opens a dedicated lab channel and assigns an analyst and experiment designer from existing roles. Managers, private reviewers, public web researchers and the stress planner cannot take these seats.

Up to two trials with disjoint candidate teams can run concurrently. At most one new proposal and one discussion run per close. Each trial alternates two discussions by the proposed pair with two by the existing pair. Retries reuse the frozen assignment. An independent recount checks the source, filters, dates and outcomes. A usable replay needs at least 100 mature historical calls on 20 dates for each target. Both trial replays must qualify and average precision and coverage cannot fall on either horizon. At equal throughput the new pair must improve precision on both horizons. Missing controls cannot justify a change. A retained pair must repeat the comparison over two follow-up discussions or the prior team returns. Trials and follow-up periods expire after 14 calendar days, even if close data stop updating. These operational comparisons affect discussion assignments only. The portfolio reports prospective results separately.

The hourly chief can also route recent evidence between departments for seven calendar days, up to four active routes and one per recipient. Management checks and board exchanges resume from the local SQLite database. The manager saves a readable copy in state/supervisor/workflows.json. Requests for infrastructure outside the existing capabilities are recorded on the dashboard for engineering. The supervisor has no general code deployment privileges and cannot change validation, risk controls or Slack rules.
