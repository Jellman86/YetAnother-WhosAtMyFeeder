- Checking a large model on a small machine no longer says "Validation failed" after a minute while
  the check is still running. YA-WAMF now waits for it to finish, even behind a reverse proxy that
  gives up sooner, and an AI analysis gets the same extra time.
