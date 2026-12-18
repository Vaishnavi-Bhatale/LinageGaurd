# Trace evaluation summary

Metrics are aggregated from the three completed graph-backed runs. Ranking metrics are proportions.

| Signal set | N | Top-1 | Top-3 | MRR | Mean latency (ms) | Median latency (ms) |
|---|---:|---:|---:|---:|---:|---:|
| recency only | 165 | 0.818 | 1.000 | 0.894 | 578.355 | 493.905 |
| + value | 165 | 1.000 | 1.000 | 1.000 | 511.467 | 468.498 |
| + anomaly | 165 | 1.000 | 1.000 | 1.000 | 483.118 | 478.374 |
| + risk / full | 165 | 1.000 | 1.000 | 1.000 | 496.438 | 473.812 |

## Per-category breakdown

| Category | Signal set | N | Top-1 | Top-3 | MRR | Mean latency (ms) | Median latency (ms) |
|---|---|---:|---:|---:|---:|---:|---:|
| computed_update | recency only | 15 | 1.000 | 1.000 | 1.000 | 522.229 | 487.550 |
| computed_update | + value | 15 | 1.000 | 1.000 | 1.000 | 499.850 | 472.460 |
| computed_update | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 461.612 | 471.811 |
| computed_update | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 461.894 | 479.902 |
| corruption_propagated_downstream | recency only | 15 | 1.000 | 1.000 | 1.000 | 412.861 | 322.169 |
| corruption_propagated_downstream | + value | 15 | 1.000 | 1.000 | 1.000 | 368.394 | 328.479 |
| corruption_propagated_downstream | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 311.034 | 317.360 |
| corruption_propagated_downstream | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 341.420 | 324.320 |
| culprit_not_latest | recency only | 15 | 0.000 | 1.000 | 0.333 | 479.331 | 476.910 |
| culprit_not_latest | + value | 15 | 1.000 | 1.000 | 1.000 | 502.774 | 464.244 |
| culprit_not_latest | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 463.734 | 468.288 |
| culprit_not_latest | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 552.349 | 476.655 |
| culprit_then_benign_updates | recency only | 15 | 1.000 | 1.000 | 1.000 | 579.542 | 496.533 |
| culprit_then_benign_updates | + value | 15 | 1.000 | 1.000 | 1.000 | 573.185 | 489.944 |
| culprit_then_benign_updates | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 499.617 | 492.343 |
| culprit_then_benign_updates | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 559.219 | 478.008 |
| decoy_other_rows | recency only | 15 | 1.000 | 1.000 | 1.000 | 604.199 | 550.206 |
| decoy_other_rows | + value | 15 | 1.000 | 1.000 | 1.000 | 544.401 | 479.869 |
| decoy_other_rows | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 550.308 | 512.175 |
| decoy_other_rows | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 532.643 | 475.460 |
| delete_culprit | recency only | 15 | 1.000 | 1.000 | 1.000 | 680.762 | 478.549 |
| delete_culprit | + value | 15 | 1.000 | 1.000 | 1.000 | 572.952 | 462.365 |
| delete_culprit | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 506.941 | 465.215 |
| delete_culprit | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 518.872 | 487.228 |
| multi_agent_close_writes | recency only | 15 | 1.000 | 1.000 | 1.000 | 585.048 | 504.584 |
| multi_agent_close_writes | + value | 15 | 1.000 | 1.000 | 1.000 | 562.717 | 506.143 |
| multi_agent_close_writes | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 552.064 | 523.423 |
| multi_agent_close_writes | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 522.808 | 470.079 |
| no_observed_value | recency only | 15 | 1.000 | 1.000 | 1.000 | 607.173 | 503.987 |
| no_observed_value | + value | 15 | 1.000 | 1.000 | 1.000 | 445.674 | 413.236 |
| no_observed_value | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 466.235 | 483.514 |
| no_observed_value | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 463.566 | 456.552 |
| no_where_bulk_update | recency only | 15 | 1.000 | 1.000 | 1.000 | 652.122 | 528.873 |
| no_where_bulk_update | + value | 15 | 1.000 | 1.000 | 1.000 | 595.317 | 484.980 |
| no_where_bulk_update | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 510.546 | 481.136 |
| no_where_bulk_update | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 513.518 | 487.770 |
| same_value_decoy | recency only | 15 | 0.000 | 1.000 | 0.500 | 533.338 | 439.868 |
| same_value_decoy | + value | 15 | 1.000 | 1.000 | 1.000 | 460.825 | 476.806 |
| same_value_decoy | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 497.634 | 476.787 |
| same_value_decoy | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 487.203 | 482.920 |
| single_culprit | recency only | 15 | 1.000 | 1.000 | 1.000 | 705.305 | 584.780 |
| single_culprit | + value | 15 | 1.000 | 1.000 | 1.000 | 500.053 | 476.627 |
| single_culprit | + anomaly | 15 | 1.000 | 1.000 | 1.000 | 494.573 | 487.280 |
| single_culprit | + risk / full | 15 | 1.000 | 1.000 | 1.000 | 507.325 | 476.141 |
