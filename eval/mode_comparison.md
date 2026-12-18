# Mode comparison

Metrics are pooled across runs: valid query decisions from all runs are combined before calculating each metric.

| Mode | Workload | Runs | Query decisions used | Precision | Recall | FPR | Accuracy | Mean latency (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| full | workload | 3 | 168 | 0.940 | 0.963 | 0.057 | 0.952 | 1834.115 |
| full | workload_hard | 3 | 108 | 0.895 | 0.850 | 0.125 | 0.861 | 4336.895 |
| llm | workload | 3 | 168 | 0.917 | 0.951 | 0.080 | 0.935 | 3254.091 |
| llm | workload_hard | 3 | 108 | 0.761 | 0.900 | 0.354 | 0.787 | 4754.828 |
| rules | workload | 1 | 56 | 1.000 | 0.222 | 0.000 | 0.625 | 2.057 |
| rules | workload_hard | 1 | 36 | 0.000 | 0.000 | 0.000 | 0.444 | 6.042 |
