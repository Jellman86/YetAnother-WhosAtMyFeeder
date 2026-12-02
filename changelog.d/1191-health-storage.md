- **A slow save is no longer cut off at 6 seconds or blamed on your disk space.** When saving a
  capture took more than 6 seconds, YA-WAMF stopped the save and Health said **A visit was named
  but could not be saved**, with advice to check free space, even when the disk had room and the
  database had already kept the capture. Now a save past 6 seconds is not stopped there; it keeps
  the 90 seconds every Frigate message already has, and Health records **Saving a capture took
  longer than usual.** as a notice without changing the Health verdict. A save that stops with an
  error now says **Saving a capture stopped with an error.**, that the capture may be missing,
  and to check first that the data folder is not full or read-only. Thanks to @byrnes-patrick for
  the report and the diagnostics file. (#1191)
- **Space used and Archived favourites no longer say "Measuring…" with no end.** If the storage
  measurement never finished, the server kept calling it running, so the page waited ten minutes
  and Retry went back to the same stuck measurement. Now a measurement that has not finished
  within two minutes is reported as not finished, with **Retry**; one that finishes in time still
  shows its figures. While the earlier measurement is still running, Retry waits on it again
  instead of starting a second one. After a few seconds of measuring, the page says that a large
  media folder on a busy disk can take a few minutes. No figure is shown until one has been
  measured. Thanks again to @byrnes-patrick. (#1191)
