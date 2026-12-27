- If you run a development build, **Audio history** loads its spectrograms quickly for visitors
  again. Before showing each one, YA-WAMF checks that the recording may be shared, and since the
  audio species index was added that check had been reading the whole audio history. A page of
  spectrograms could then hold up the rest of the app for several seconds. Released versions and
  signed-in owners were not affected.
