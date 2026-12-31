# Explore and review visits

Use **Explorer** to find a camera visit, listen to calls from the same part of the day and check
what was photographed. A camera visit groups nearby captures of the same species on one camera;
it is not a count of distinct individual birds.

An Unknown bird is usually its own visit, because nothing yet says which bird it was. Once it is
named, by **Analyse all unknowns**, by the photo search or by you, it follows the same rule as every
other capture: within the visit gap of a visit of that species on the same camera, it joins that
visit. **Visits** on the Dashboard can then fall by one, or by two when the capture sat between two
visits, and every capture stays. Under **Visits** the Dashboard says how many of its visits are
Unknown birds, the same number **Top visitors** shows for Unknown bird when Unknown bird appears
there; hover over that line, focus it or tap it for the reason. A legacy group name from an older model ("Great tit and allies") also
shows as Unknown bird, but its captures are grouped like a species, so naming one of them can split
its visit and raise **Visits** instead. A record you added by hand stays its own visit even once it is
named.

**Unresolved** counts captures in the selected Dashboard window that have no species or scored
below the naming threshold. Giving a capture a name at or above the threshold, or confirming a
species yourself, takes it out of **Unresolved**. A batch result below the threshold can join a
visit while the capture still waits for a decision.

**Needs your call** also includes suggestions for species recently seen for the first time.
The line under **Unresolved** tells you how many of those suggestions add to the work waiting.

If a suggested name is wrong, choose **Block this species** to block that name and change the
open capture to **Unknown bird**. The photo and species picker stay open so you can name the
bird. Other captures keep their names. If you leave the dialog, the capture appears in **Needs
your call** while it is inside the Dashboard window. For an older capture, the dialog links to
its record in **Explorer**. You can remove the block in **Settings → Identifying birds**.
Removing it leaves the capture's saved identification as it is.

You can block a wrong name from any capture's record too, wherever the record opens: choose **More
actions → Block this species**. The record shows **Unknown bird** straight away and offers **Undo**
until you save another name or close the record. The action is there for the owner while the name
came from a model. It is not offered on an **Unknown bird**, on a hidden capture, or on a capture a
person has named; use **Pick a different species** for those. If the capture was renamed or hidden
elsewhere before you chose it, nothing is blocked and the record shows what the capture reads now.

After each decision in **Needs your call**, the dialog's header says what was saved, for example
*Saved as Eurasian Tree Sparrow.*, with an **Undo** button. Undo puts that capture back exactly as
it was and takes you back to it in the queue. It works for a species pick, a confirmation,
**Unknown bird**, **Not a bird, hide it** and **Block this species**; undoing a block takes the
species off the blocked list only if that block added it. The line stays until your next decision
or until you close the dialog. If the capture changed after your decision, for example in another
tab or when a video result finished, Undo says so and changes nothing. **Delete permanently**
cannot be undone.

**Skip for now** sends a capture to the back of **Needs your call**. In the walkthrough it comes
round once more after the others; skip it again and it waits for next time. The skip is saved, so
the next time you open the queue, on any device, the captures nobody has looked at come first,
oldest first, and the skipped ones follow in the order you skipped them. A skipped capture is still
waiting and still counted. Deciding, hiding or deleting it clears the skip, and Undo puts the skip
back with the rest of the capture. A capture still leaves the queue when it falls out of the
Dashboard window.

While you work through the queue, the walkthrough checks with YA-WAMF after each decision and
whenever a skip could not be saved where you asked. A capture decided or hidden in another tab
or device leaves the walkthrough, and the summary counts it as no longer waiting. Before it says
the queue is clear, the walkthrough checks once more, and it names any capture still waiting
that it does not hold. **Not a bird, hide it** always hides: on a capture someone already hid, it
changes nothing.

## Always hold a species for review

Some species are easy to confuse. If your model keeps calling House Finches Purple Finch, ask
YA-WAMF to check with you each time. Turn on **Always hold for review** in the species' own view, or
add the species under **Settings → Identifying birds → More options → Always hold for review**. Both
change the same list.

From then on, a new capture named as that species is saved but waits in **Needs your call** with the
reason *You asked to check this species*. Until you decide, it is in none of these:

- the Dashboard's visits and counts, Explorer, the Leaderboard, statistics and daily totals;
- what guests and public pages see;
- the eBird export, BirdWeather, the Frigate sub-label and the Home Assistant sensors;
- alerts, unless you turn on **Send alerts for held captures** (see
  [Notifications](notifications.md#captures-held-for-review)).

What you can do with a waiting capture:

- **Confirm** it. It joins your history, and every count, straight away. The next capture of that
  species still waits for you.
- **Pick another species**, for example House Finch. It joins your history under that name.
- **Not a bird, hide it**. It stays out of your history.

**Undo** puts the capture back in the queue. A held capture waits however old it is, unlike the other
captures in **Needs your call**, and can be opened from there or by its link. History cleanup does not
delete it or its photograph while it waits, and neither does the policy for events Frigate has lost.
You can submit it to iNaturalist once you have confirmed or renamed it.

When you decide about a capture so old that cleanup has already turned its day into
[daily totals](favourites.md#daily-totals-keep-the-counts), the capture is added to that day's count.

The hold follows the name the capture ends up with. If the video check renames a waiting capture to a
species you do not hold, it joins your history without a decision; if the check renames a capture to
a species you hold, it leaves your history and waits. Once you have confirmed or named a capture
yourself, it is never held again.

Turning the hold on or off changes new captures only. Captures already in your history stay there,
and captures already waiting still need your decision after you turn it off. Species are matched by
scientific name, common name, synonym and taxonomy ID, so the display language makes no difference.
Only the capture's own name counts: a held species found as a second bird in a capture of another
species does not hold that capture.

## Show what was seen and heard

1. Open **Explorer** and choose a time range. Use **Cameras** and the other filters to narrow the
   camera visits when needed. Explorer starts on **All time** and **Visits**, then reopens on the
   time range and the **Visits** or **Captures** choice you last made in that browser. A custom
   range keeps the exact days you chose. The other filters are not remembered, so one left over
   from last time never hides captures. A link that carries any filter, or opens one record, shows
   exactly what it says and leaves your saved choice as it was.
   One such link is in the species details you open from the **Leaderboard**: under **Recent
   captures**, it lists that species' visits here for the period the Leaderboard was showing.
   Explorer lists the visits still stored, so days removed by history cleanup stay in the
   Leaderboard's counts only. Its **Last 24 hours** goes back exactly 24 hours, up to an hour
   further than the Leaderboard's, which starts on the hour.
2. Turn on **Heard calls** to include stored BirdNET-Go calls between the visits. On a desktop it
   is in the row of controls above the list; on a phone it opens with **Filters**, under **View**.
   It starts off and this device remembers the choice.
3. Each heard band gives its time span and species counts. Choose **Show calls** for the strongest
   call of each species, then play it or move through its spectrogram. Arrow keys move the
   playhead one second.
4. Open a visit to inspect its captures. A visit is always named by its own species. When one of
   its captures also holds another species, a note under the name says so, for example **Also in
   one capture: Common Wood-Pigeon**; choose it to open that capture and inspect each bird. The
   **Multiple bird species** filter points each visit at a capture that holds them.
5. A record is one capture. Its photo options and its **Full clip** (the recording Frigate kept
   around that capture, by the seconds set under **Settings → Cameras & connection**) belong to
   that capture alone. The full clip states its length once YA-WAMF has measured it; a clip cut
   before the seconds were changed keeps its own length. When the capture is part of a longer visit, the record says **Part of a
   visit** with the visit's number of captures and its time span, whether it was opened here or
   from the Dashboard field log.

![A heard band between camera visits showing three European Robin calls from 08:30 to 08:34 and a Show calls control; the count tile appears when no spectrogram is retained](../images/explorer-heard-calls.png)

![An expanded Dunnock visit listing three captures with individual Visit photo links and their confidence scores](../images/explorer-captures.png)

Calls that confirm a camera visit are counted on that visit rather than repeated in a heard band.
A nearby call is supporting context, not proof that the photographed bird made it. The full
listening history is **Audio history** in the sidebar, shown where BirdNET-Go is connected.

Heard bands require time order. They are hidden with a camera filter, with visit-only filters
(**Favourites**, **Hidden**, **Multiple species**, **Matching call**), or with a group of species;
choose a single species to see its calls. The page explains the active restriction. If calls are
truncated, narrow the date range. If a spectrogram or clip has expired upstream, the visit and
stored call information remain available. A call-loading failure does not remove camera visits.

## Read the page

- **The count** has a line of its own under the search. It gives the visits that match your
  filters, and adds Garden visits on the page, captures waiting for their automatic check or calls
  heard only when there are some.
- **Days on this page** appears when a page holds visits from more than one day. Each day shows
  how many of the page's visits fall on it; choose one to narrow the page to that day.
- **Cards** and **List** change how visits are drawn. A card shows the photograph, the time, the
  confidence, the names, the day and the camera. Weather is in the record, which you open from the
  card.
- **The numbers beside the filters** count what choosing each one would show: in the chosen
  period, as **Visits** or **Captures** (the unit is named beside **All species**, and read out with
  each number), and under the other filters you have chosen. A list is never narrowed by its own
  choice, so every species stays listed while one is chosen, with **0** for a species not seen in
  the period. **Hidden** appears once anything has been hidden, counts the hidden records under the
  other filters, and lists the species and cameras those records hold. The numbers are read after
  the results, so they never slow the page. While they are read the list says **Counting…**: under
  new filters each number waits in a placeholder; on another page of the same filters the last
  numbers stay in view until the new ones arrive. If they cannot be read, the list says so and
  **Refresh options** tries again.
- **Filters**, on a phone or with the desktop rail hidden, opens the filters as a sheet over the
  page. Each choice applies at once; **Close**, `Escape` or a tap outside returns you to the
  results, with keyboard focus back on **Filters**.
- **Multi-select** lets an owner choose several captures to reclassify, tag or delete. **Done** on
  the selection bar leaves it. On a phone **Multi-select** opens with **Filters**, under **View**;
  **Cards** and **List** stay beside the **Filters** button.
- A time, a confidence or a status word on a card or row is a button named by the words it shows.
  Hover, focus or tap it for what it means.

## Search the Explorer

The search box finds things by name, so you do not need to scroll the species list. On a desktop
it sits at the start of the Explorer's header row, before the view switch, and stays
there when you hide the filters. On a phone it sits above the results and the **Filters**
button. Press `/` anywhere on the page that is not a text field to jump to it, and `Escape` to
clear it. Each result is one line: the name, the other name in italics, its rank, and its count.
The result **Enter** would choose is tinted and marked with a return arrow.

| Type | It finds |
|---|---|
| A bird or animal name, in your language, in English or the scientific name | The species seen here, with its detections and Garden captures |
| A genus, family or order, such as "tits" or "Paridae" | That group, and every species of it seen here |
| Part of a camera name | The cameras the Explorer already offers you |
| A day such as "yesterday", "2 Nov" or "2026-11-02" | That day, set as the time window |
| A Frigate event ID or a Garden capture ID | The record itself, which opens |

Choosing a species applies the same species filter as the list. Choosing a genus, family or order
applies a **group** filter, shown as a token such as **Family: Tits**, and it covers every species of
that group in the chosen visitors. A species and a group are one choice: picking one replaces the
other. A group that holds only Garden animals switches the visitors to **Garden animals**, and a
group of birds to **Birds**, so the result is not empty. If you later switch to visitors the group
does not have, the group filter is removed and the page says so, rather than leaving an empty page.

- Results come from the species and history you may see. A public visitor is never offered a hidden
  detection, a record outside the shared history window, an unconfirmed Garden capture or a camera
  name the owner does not share. A record you cannot open is reported as no record with that ID,
  the same as one that does not exist.
- A group filter is part of the address (`taxon`), so reloading or sharing the link keeps it. A
  link that names a group the catalogue does not know shows **Chosen group of species** and
  matches nothing; its token removes it.
- The search shows names and counts only. It loads no photographs, clips or spectrograms, and it
  asks the server only for two or more characters, once you pause typing.
- While the species catalogue cannot be searched the box says so, and cameras and the species
  already listed are still found.
- A group filter hides **Heard calls**, which describe single species: choose one species to see
  its calls.
- The box is a labelled combobox: the arrow keys move through results while focus stays in the
  box, `Enter` chooses and the number of results is announced. Its keyboard focus is a solid ring
  drawn inside the box, so it is complete even where the box meets the edge of a narrow screen.
- Opening a record takes a moment to read. If you choose something else meanwhile, another record
  or a filter, the earlier record is not opened and says nothing: only your latest choice acts.

## Keep, reload and share a view

The address of the Explorer states its filters: the visitors (birds, Garden animals or both), the
Garden review state, the time window with any custom dates, the species or group of species, the camera,
**Favourites**, **Audio matches**, **Multiple species**, **Hidden**, whether visits or captures are
shown, and the page. Reloading the page, or opening a copied link, shows the same view.

- A custom window is labelled **From** and **To**, and its filter token names the dates, for
  example **1 Oct to 28 Oct**. The year is added when it is not this year. A pinned date format in
  Settings is used instead.
- Each change replaces the address rather than adding a history entry. **Back** returns to the
  page you opened the Explorer from, not to each filter you tried on the way, and **Forward**
  returns to the Explorer with the filters you left it with.
- A link is checked before use. A value the filters could not hold, such as an impossible date, a
  window that ends before it starts or a page that is not a whole number, is ignored and the rest
  of the link applies. Your next change rewrites the address without it.
- **Hidden**, **Multiple species** and the Garden review state are owner filters. A link cannot
  turn them on for a public visitor.
- A shared clip link keeps its own part of the address while you change filters.
- **Clear all** removes the filters from the address. How results are shown (visits or captures)
  stays, as it does on screen.

## While new captures arrive

The page you are reading stays as it is while your feeder is busy: nothing fades, moves or reloads
by itself, and an open record, your selection and your place are kept.

- **Show new captures** appears above the list when captures that may match your filters have
  arrived. Choose it to read the first page again with them on it. It gives no number, because they
  have not been counted yet. Captures your filters leave out are ignored.
- **Refresh list** appears when a change may have altered which captures belong on the page, or their
  order: a capture on it changed, an earlier one was named and now belongs there, or your connection
  to YA-WAMF dropped for a while. It reads the same page again.
- A capture renamed, confirmed or checked elsewhere changes on the page where it is.
- A capture hidden or deleted elsewhere is replaced by a note in the same place and leaves your
  selection. So is one whose clip check names a species you [hold for
  review](#always-hold-a-species-for-review): the note says it now waits in **Needs your call**.

If the first page is empty, a matching capture appears on it without being asked for.

## Loading, failures and empty pages

The Explorer never reports an empty history or a count it has not measured:

- While the first page loads, placeholder cards or rows stand where the results will appear, and
  the count stays blank. They stand still when your device asks for reduced motion.
- While a newer page or filter loads, the results already shown are dimmed and marked busy until
  the new ones arrive.
- If the visits cannot be loaded, the page says **The visits could not be loaded. Your history is
  unchanged.** with **Try again**, and the count reads **Count unavailable**. Results already on
  screen stay, dimmed, beneath the message.
- An empty page under filters says the filters match nothing and offers **Clear all filters**;
  only an unfiltered empty page says no visits are recorded yet.
- Changing page returns to the top of the results and moves focus to the count, which a screen
  reader announces.

## Select several captures

Owners can choose **Multi-select** to act on several captures at once. Selection works on
individual captures, so visits are shown as captures while it is on. Each card shows an empty
circle that fills with a check, and a ring, when chosen; the photo and name stay clear. A screen
reader hears each card as a toggle such as "Select Dunnock, 21:40, pressed". The bar above the
results counts what is chosen, for example **2 captures selected**.

Public visitors see only the audio, camera labels, photographs and history that the owner shares.
Turning **Heard calls** on cannot bypass those [public-access settings](authentication.md#public-access-the-guest-view).
Media is proxied; a BirdNET-Go token is not sent to the browser.

## Check a doubtful identification

The Leaderboard's **Needs a check** opens a sheet of suspect species and their photographed visits.
These flags identify records worth checking; absence from nearby eBird reports is not proof of a
wrong species, and a confident model can still be wrong.

1. Review the crops under **What the camera saw**. Visits start selected; leave out any you do not
   want to change.
2. Confirm the existing species, choose the suggested alternative or search by common or
   scientific name. The picker also offers this feeder's regular visitors.
3. For a non-bird, confirm **It really is…** when appropriate or use **Not a bird** to hide the
   selected visits. Hiding is recoverable and does not delete the original records.
4. Continue through the species and read the final summary. **Skip for now** leaves a decision
   for later.

A rename applies to every capture of the selected visits, including visits with more than 50
captures. It also teaches personalised identification, so the sheet offers no undo for a rename.
Check the selected scope before applying an answer. Owner confirmations and corrections are
protected from routine automatic reclassification. A confirmed species shows **Owner confirmed** on
its card or row. On a grouped visit that means at least one capture was confirmed, which may not be
the one on the card.

For a single photo, **Find more birds** and **Scan again** keep counting separate from its primary
identification. See [video and photo evidence](video-analysis.md#check-a-photograph-and-count-the-birds).
To keep an important capture and its available media, see [Favourites](favourites.md).
