# V1 architecture study, December 21, 2026

The original 24-bar checkpoint retained the highest observed precision on both measures. The 120-bar GRU gained 41 hits over the 60-bar Transformer in the daily ranking and trailed the original by nine. It beat the original in five of twelve months, including a partial December in the comparison. The estimated GRU difference versus the original was −0.79 percentage points with a 95% paired block bootstrap interval of −3.93 to +2.18 points. This sample leaves the ordering uncertain.

| Model | Bars | Parameters per model | Daily top five hits / 1,145 | Precision | Cutoff hits / picks | Precision |
|---|---:|---:|---:|---:|---:|---:|
| Original | 24 | 10,357 | 496 | 43.32% | 1,342 / 3,158 | 42.50% |
| GRU | 120 | 114,837 | 487 | 42.53% | 1,530 / 3,918 | 39.05% |
| Wide Transformer | 120 | 614,293 | 485 | 42.36% | 1,370 / 3,261 | 42.01% |
| Wide Transformer | 60 | 606,613 | 472 | 41.22% | 1,603 / 3,969 | 40.39% |
| Transformer | 60 | 105,877 | 446 | 38.95% | 1,367 / 3,469 | 39.41% |
| Transformer | 240 | 117,397 | 445 | 38.86% | 1,796 / 4,559 | 39.39% |
| Transformer | 120 | 109,717 | 442 | 38.60% | 1,566 / 4,223 | 37.08% |
| Temporal convolution | 120 | 226,581 | 428 | 37.38% | 1,790 / 4,516 | 39.64% |

## Protocol

- Ran on an RTX 3060 Laptop GPU. Each new configuration averaged probabilities from seeds 351 and 782. The original is a single existing checkpoint with a different training recipe. All models scored the same eligible rows from the 751-stock universe.
- Used 1,325,520 bars from 2015–2024 in shared 240-bar blocks split to the required length. Each new model had two epochs of next-bar return, range and volume prediction and two supervised epochs, with 15,360 bars per full batch. Standard Transformers used width 64 and two layers. Wide models used width 128 and three layers. The GRU used two layers and the causal convolution used six dilated layers.
- Required 240 prior bars and positive signal-day volume. Each cutoff was the pooled 99th percentile of that model’s 2025 scores. The separate daily ranking took five eligible names regardless of cutoff. Both policies skipped the following four sessions for each selected name.
- Evaluated 229 signal dates from January 5 through December 14 using closes through December 21. A hit required a tradable next open under V1 rules and a high strictly above 110% of that open in sessions two through five. Locked or missing entries counted as misses. This measures a price crossing. Execution, costs and realized returns were outside the study.
- The CSV includes individual seeds and pairs. Delta, low and high compare daily precision to the corresponding 60-bar Transformer using 5,000 circular ten-session block resamples. For the direct GRU comparison above, apply architecture_eval.interval to the daily GRU pair minus the original. Intervals are exploratory and unadjusted for multiple comparisons.

Longer history alone produced no consistent improvement. The wider 120-bar Transformer was the strongest new cutoff model. Repeated evaluation on 2026 data limits conclusions. Keep the current checkpoint and require fresh forward evidence before promotion. No model reached 90%.
