# Security Policy

## Reporting a Vulnerability

Please do **not** open a public issue for security problems.

Report privately to **webmaster@semek.org**. Include:

- What the problem is and what an attacker could achieve.
- Steps to reproduce, or a proof of concept.
- Affected version, commit, or deployment.

You can expect an acknowledgement within a few days. Once a fix is available,
the issue is disclosed in `CHANGELOG.md` under `Security`.

## What zeile defends against

Every markdown file is untrusted. Document JavaScript is off, the HTML is sanitized, the
page carries a Content-Security-Policy, and a clicked link reaches the system only as
`http`, `https` or `mailto`, or after you confirm opening a local file (see `README.md`,
Security). With the opt-in `--enable-mermaid`, `mmdc` (and the Chromium it starts) is the
one external process: it runs in a user-private directory with a minimal environment and an
empty Puppeteer config that stops Puppeteer's upward config search, and on a timeout the
whole process tree, including the detached browser, is killed (Linux; elsewhere only the
process group). `mmdc` itself is not sandboxed: enable the flag only for documents you trust.

## Supported Versions

Only the latest released version receives security fixes, unless stated
otherwise in the project README.
