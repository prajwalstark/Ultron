# 6. Memory is a few Markdown files

Date: 2026-12-26. Status: accepted.

## Context

Teammates should remember preferences and facts between tasks. What they remember influences
everything they do later, which makes memory worth attacking and worth checking.

## Decision

Memory is Markdown: `SOUL.md`, `MEMORY.md`, `USER.md` and `PROJECT.md`. Notes are single lines with a
date. They are part of the prompt up to a limit, and users can read, edit, export and delete them.
Text that looks like a credential is refused. Writes take a lock, and an edit names the version it is
based on.

## Consequences

- Anybody can see why a teammate "knows" something, and correct it.
- There is no index to build, no embedding model to run, and a backup is a copy of files.
- It suits hundreds of notes and not a library. Large amounts of knowledge belong in a project, in
  files or behind an integration, where a teammate searches when it needs to.

## Rejected

- **A vector database**: finds similar text, hides what is in it, and needs one more model.
- **Remembering whole conversations**: collects private things that nobody asked to keep.
