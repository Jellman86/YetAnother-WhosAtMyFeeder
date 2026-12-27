- **Health** now lists only what is measured wrong right now, each problem with what to do about
  it, and the sidebar counts the same problems. A problem leaves the list by itself once its check
  passes, so the old **Dismiss**, **Show dismissed**, **Earlier incidents** and **Clear error
  history** controls are gone, along with the warning history this browser used to keep.
- **Recent capture logs** on Health lists the newest bird and Garden captures with **All**,
  **Birds** and **Garden** filters, or birds alone while Garden animals is off. Each row says whether its log was recorded step by step or
  rebuilt from what was saved, and flags a capture where a step failed or was held back; select one
  to open its diagnostic log.
- **System snapshot** replaces **Diagnostics export**: select **Generate fresh snapshot** to have
  the server build one JSON file of every part's state, the connections, the problems measured now,
  the host's load and the newest capture logs, then view, copy or download it. Nothing is read until
  you ask. Diagnostics an earlier version saved in this browser are offered once for download or
  removal. See [Capture current evidence for a report](docs/troubleshooting/diagnostics.md#capture-current-evidence-for-a-report).
