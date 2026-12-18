- Closing a video while it is still loading no longer replaces the whole page with "This page
  stopped working". The player now stops everything it was waiting for when it closes, so a late
  answer about the clip or a share link cannot break the page, and a closed player no longer
  tries to play again in the background.
- A clip you started keeps its sound when the player switches to another copy of it, to the full
  clip, or after Retry, and pausing a clip that is still loading keeps it paused. Only a browser
  that refuses to start sound makes the player start muted.
