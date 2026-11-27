# rc-eval results

Each run writes `results/<run-id>/`: `meta.json` (set, data, configurations, models, code version, times),
`cases.jsonl` (one record per case × configuration, with cost), `summary.json`, `report.md`, and `work/`
(the research workspaces the run built). Run folders are local and git-ignored; quote a result by its run id.
