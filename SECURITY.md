# Security

Fumes holds API keys. Some of them (OpenAI and Anthropic Admin keys) can manage a whole
organisation.

## Reporting a vulnerability

Use GitHub's **Report a vulnerability** button on this repository (Security tab) to send a private
report. Please do not open a public issue for a security problem. Include what an attacker needs,
what they get, and steps to reproduce; never include a real key.

## What Fumes protects, and from whom

- **Keys** are stored only in Windows Credential Manager (`Fumes/<provider>`), never in a file or a
  log, never shown back, and sent only to their own provider's fixed HTTPS API host. A key that
  looks like another provider's is refused on every path. Any program running as your Windows user
  can read your credentials; Fumes cannot protect against malware on your account.
- **Network answers are untrusted**, from providers and from an optional remote feed: HTTPS only for
  keys, no redirects followed, bounded size and total time, numbers must be finite and sane, text is
  drawn as plain text, and an answer echoing a key is scrubbed before it is stored or shown.
- **A bad value never takes the app down.** Under PyQt6 an exception escaping any Qt callback would
  abort the process; Fumes installs its own exception hook and guards every paint, so the worst case
  is one blank frame.
- **Claude Code's sign-in** is the one credential Fumes reads that you did not give it. For the Claude
  limits it reads the access token in `~/.claude/.credentials.json`, sends it in one HTTPS request to
  `api.anthropic.com` (no redirects followed), and drops it. It is never written, logged, shown,
  refreshed or sent to another host, and an expired one is left for Claude Code to renew. The token can
  use your Claude subscription, so this is a real grant of trust: `limits_use_signin = false` turns it
  off, and Fumes then only asks the Claude Code program.
- **The Claude limits poll** starts one program Fumes chose itself: `claude -p /usage`, every five
  minutes, when limits are read on this computer. The program is taken from `~/.local/bin` or an
  absolute PATH folder, never the current folder; on Windows only a real `claude.exe`, never a `.cmd`
  shim. It gets a fixed argument list, no shell, a time limit and an output cap, and what it prints is
  treated as untrusted. `limits_poll_minutes = 0` turns it off.
- **Command providers** run a program you configured yourself, as a list of arguments with no shell,
  no console, its own key only (as `FUMES_KEY`), bounded output and a timeout. Batch files are
  refused, because Windows passes their arguments through `cmd.exe`. Commands are never taken from a
  remote feed.
- **Updates** happen only when you choose **Check for updates** and then **Install and restart**. Fumes asks
  GitHub's API for this repository's latest release, builds the download address itself, follows redirects
  only to GitHub's own hosts over HTTPS, and refuses a file whose size or SHA-256 differs from GitHub's
  answer, or a zip with any unexpected path. Only a higher version is offered. No key is read or sent. The
  checksum comes from GitHub too, so it catches a damaged or swapped download, not a compromised GitHub
  account: Fumes does not check the build attestation for you. Windows SmartScreen does not see files
  Fumes downloads itself.
- **Releases** are built by `.github/workflows/release.yml` on GitHub's runners from the tagged
  source, with every action pinned to a commit and every Python package to its PyPI hash, a SHA-256
  file beside each zip and, for the public repository, a build provenance attestation
  (`gh attestation verify <zip> --repo dsqr84/fumes`). The programs are not code-signed.

## Reviews

Before the first public release (v0.1.0) the code had a security review covering key storage and
handling, outbound HTTP, untrusted rendering, local code execution, the files Fumes reads and writes,
Windows integration (autostart, single-instance pipe, the Claude Code status line command), the
release pipeline and dependency pinning, and the AI setup prompt and skills. It was done twice,
independently: once by Claude (Anthropic) and once by GPT-6.1 (OpenAI, through Codex). Every
finding was fixed, with a test that fails without the fix, except two known limits:

- A command provider's own child processes are not contained: one that keeps the output pipe open
  can outlive the provider's timeout (Fumes no longer waits for it). A Windows Job Object would close
  this.
- Plain `http://` is accepted for an optional remote feed (which carries figures, never keys) so a
  feed on a private network works; use `https://` anywhere else.
