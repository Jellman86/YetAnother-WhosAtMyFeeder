- **Needs your call no longer says "Saving the skip." for ever.** When the server refused a skip
  because the capture had just been decided or hidden in another tab, and the capture then came
  back into the queue, the summary kept saying it was saving. It now says the skip was not saved,
  so that capture may come first again next time.
- **Undoing a block lets the capture leave the walkthrough.** After **Block this species** and
  **Undo**, a capture decided or hidden in another tab stayed on screen with its buttons until the
  walkthrough ended. It now leaves as soon as the queue no longer lists it.
- **Needs your call answers faster on a long history.** The queue is read again after every
  decision, and that read now goes straight to the window's captures instead of walking the whole
  history: under 1 ms instead of about 40 ms on 200,000 captures.
- **The species picker opens faster, and never offers a species you blocked.** "Seen at this
  feeder" is ranked from one index instead of every capture, three to four times faster on a long
  history. A recorded name that the name lookup only now recognises as a blocked species is left
  out, so a click on it can no longer be refused.
- **Audio history no longer says "No calls match" while it still counts calls.** Hiding the last
  call on a page left an empty list under a non-zero total while the list was read again, and after
  a failed refresh. The page now says no calls are left on this page and that the list is being
  read again, or how to read it again.
- **Old Settings addresses for Health open Health straight away.** `/settings#health` and
  `/settings/#health` took several seconds and could stall, because Settings rewrote the address in
  a loop. With unsaved changes, Settings now asks once before leaving.
