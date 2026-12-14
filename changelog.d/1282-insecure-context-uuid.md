- Checking a quarantined model profile no longer crashes the Models page when YA-WAMF is
  opened over plain HTTP: the attempt id is generated without `crypto.randomUUID`, which a
  browser only exposes in a secure context, so the check can run on a LAN address again.
