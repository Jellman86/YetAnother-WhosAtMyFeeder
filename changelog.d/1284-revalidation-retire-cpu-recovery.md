- Re-checking a quarantined model profile now retires the temporary CPU recovery worker
  and clears its degraded status as soon as the profile passes. Health, classifier status,
  and subsequent inference telemetry now return to the revalidated accelerator instead of
  staying stuck on the pre-check CPU recovery snapshot (#1284).
