# scd2-validator benchmark

Engine: DuckDB · Python 3.12.3 · median of 3, in-memory, dim+fact validated together.

| Keys | Dim rows | Median | Rows/sec |
|-----:|---------:|-------:|---------:|
| 30,000 | 106,200 | 0.11s | 933,167 |
| 150,000 | 531,000 | 0.45s | 1,179,944 |
| 600,000 | 2,124,000 | 1.90s | 1,116,706 |
| 1,500,000 | 5,310,000 | 5.00s | 1,061,524 |

```mermaid
xychart-beta
    title "Validation wall-clock vs dimension size"
    x-axis "Dim rows" ["106k", "531k", "2124k", "5310k"]
    y-axis "Seconds (median of 3)" 0 --> 6
    line [0.114, 0.45, 1.902, 5.002]
```
