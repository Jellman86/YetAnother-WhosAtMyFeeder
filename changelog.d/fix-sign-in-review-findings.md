- Turning off owner sign-in now also turns off Google, GitHub and OpenID Connect sign-in. Before, a
  provider left on behind the hidden switch could block later saves and came back when you turned
  sign-in on again. An install already in that state puts itself right the next time you save. See
  [docs/features/authentication.md](docs/features/authentication.md).
- Single sign-in now works when your public address has a path, such as `https://example.com/birds`
  behind a proxy.
- Public addresses in Settings no longer accept a user name and password, a query string or a
  fragment, and say which part to remove. If you already saved one like that, YA-WAMF still starts
  and your other settings still save, but links and single sign-in ignore it until you correct it.
- Importing a backup that holds only preferences no longer fails because of a mistake in this
  install's own sign-in settings.
- The password reset form names a cut-off or invalid reset code instead of repeating the password
  rules, and moves to the second password field when the two differ.
- A request with malformed text gets a clear refusal instead of a server error.
