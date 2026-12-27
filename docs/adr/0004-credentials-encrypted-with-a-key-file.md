# 4. Credentials are encrypted with a key outside the database

Date: 2026-12-26. Status: accepted.

## Context

The application needs mail passwords and tokens at any time, also at night without anybody present.
So it has to be able to decrypt them by itself. The database is what gets copied, dumped and leaked
most easily.

## Decision

Credentials are encrypted with AES-256-GCM. The key is in a file next to the data, readable only by
the application, or in `OPENTEAMMATE_SECRET_KEY`. The identity of the row is part of the encryption,
so a value copied to another row does not decrypt. The key file can hold several keys, which makes
`openteammate rotate-key` possible. The interface can replace a credential but never read one.

## Consequences

- A copy of the database alone reveals no credential.
- A backup needs the key to be useful, and therefore contains it. The documentation says so clearly.
- Whoever controls the server while it runs can use the credentials. That is true for every system
  that works without a person present.

## Rejected

- **Deriving the key from the password of the user**: nothing could run while nobody is signed in.
- **Requiring a vault or a cloud key service**: one more service to run, or a paid one.
