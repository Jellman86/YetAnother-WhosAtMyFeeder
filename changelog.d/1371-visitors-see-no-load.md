- Visitors who aren't signed in no longer see how busy your computer is. The CPU, GPU and Disk
  meters in the sidebar are now yours alone, and the addresses behind them no longer tell a visitor
  anything about load: `/api/system-telemetry` is for the owner only, and `/health` and
  `/api/classifier/status` leave out queues, timings and worker figures unless you are signed in
  (#1371). Container health checks and uptime monitors that read `/health` for its answer or its
  `status` keep working. **If a script reads more than that, such as `db_pool` or
  `event_pipeline`, send the owner's [bearer token](docs/api.md#authentication).** Nothing changes
  when sign-in is off.
- The old API key (`YA_WAMF_API_KEY`) now counts as the owner while public access is on, as it
  already did with public access off. Before, a script using it was answered as a visitor on pages
  visitors can also read.
