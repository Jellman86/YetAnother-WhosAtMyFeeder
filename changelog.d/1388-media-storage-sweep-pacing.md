- A large photo and video cache with a storage or per-species limit no longer keeps a small computer
  busy every five minutes (#1388). When a storage check takes 5 seconds or longer, the next one now
  waits longer, up to an hour, and a cache that is already full keeps that wait too. Each check also
  reads the cache folders once instead of four times. Quick checks still run every five minutes while
  new media is saved, and hourly when none is.
- The trade-off: between checks a slow cache can go over its limits. The storage limit can be passed by
  about 2% plus what is saved while the next check waits to start, and a species can stay over its
  number of captures for up to an hour. **Clear cached files** applies both limits at once. See
  [when limits are applied](docs/setup/configuration.md#data).
- One unreadable `.meta.json` file no longer stops the whole storage check, and that capture's cached
  photos and clips are kept. Photos set aside by an interrupted cleanup go back within five minutes instead
  of waiting for the next check.
- `MEDIA_STORAGE_LIMIT_SWEEP_INTERVAL_SECONDS` sets the usual five-minute interval, from 30 seconds to a day.
