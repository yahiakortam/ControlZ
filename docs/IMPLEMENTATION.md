# ControlZ expansion acceptance plan

The release gates are observable behavior, not claims about universal undo.

1. Recovery reliability: real filesystem tests, restarts and process interruption,
   permission/storage failures, concurrent conflicts, content hash verification.
2. Automatic coverage: discover user folders/projects, explicit indexing and gaps,
   permission guidance, no protection claim before a durable baseline exists.
3. Version storage: compressed shared chunks, configurable budgets and retention,
   current-baseline pinning, clear expiration and capacity reporting.
4. Meaningful actions: persistent operation groups, bulk project changes, app and
   Homebrew inventories, configuration/manifests with evidence and unknown actor.
5. Action recovery: complete preview, conflict preflight, durable recovery journal,
   restart/resume, explicit preservation of displaced data for replacement mode.
6. Investigations: local before/after comparison, time-window evidence, configuration
   versions, app/package history without unsafe uninstall or shell execution.
7. Validation: repeatable disposable workload and performance report, in-app health
   metrics and integrity audit. A bounded soak test does not prove long-term battery
   impact or production reliability; those require sustained real-world trials.
