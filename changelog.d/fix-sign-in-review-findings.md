- Turning off owner sign-in now turns off Google, GitHub, and OpenID Connect single sign-in
  at the same time from both Settings and the API, heals installs that already had a hidden
  provider switch left on, and never silently reopens a provider when sign-in is turned back
  on ([docs/features/authentication.md](docs/features/authentication.md)).
- Single sign-in now works when your feeder is served under a sub-path (such as
  `https://example.com/birds`) by matching the SSO cookie path to the configured public
  address and preventing doubled slashes from producing protocol-relative redirects
  ([docs/api.md](docs/api.md)).
- Configured public addresses (`Share Link Base URL`, `Instance address`, and the legacy email
  dashboard address) now reject query strings, fragments, and embedded credentials with a
  clear message, while existing installs with an older bad address saved still start and can
  save other settings.
- Importing a preferences-only settings backup no longer fails when an environment variable
  leaves a host auth or SSO setting malformed, and the password reset form now names a short
  or invalid reset code instead of showing password rules, moves focus to the confirm field
  when passwords do not match, handles malformed reset tokens without a server error, and
  labels the OpenID Connect client secret in all nine languages after browser Back/Forward.
