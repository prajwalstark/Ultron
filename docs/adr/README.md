# Decisions

Each file records one decision that is not obvious from the code: what the situation was, what was
decided, what follows from it, and what was rejected. A decision that changes gets a new file, and
the old one says which one replaced it.

1. [The queue is a table in the database](0001-queue-in-the-database.md)
2. [Permission is decided without the model](0002-the-model-does-not-decide.md)
3. [A sandbox container that gives each command its own user](0003-sandbox-with-one-user-per-command.md)
4. [Credentials are encrypted with a key outside the database](0004-credentials-encrypted-with-a-key-file.md)
5. [Integrations talk to each app directly](0005-integrations-without-a-broker.md)
6. [Memory is a few Markdown files](0006-memory-as-readable-files.md)
