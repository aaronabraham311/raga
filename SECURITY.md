# Security policy

Raga is experimental. Include the affected release or commit in a report; security fixes are developed on the current `main` branch. Older versions do not have a published maintenance commitment.

## Report a vulnerability privately

Open [Security Advisories](https://github.com/aaronabraham311/raga/security/advisories) and use **Report a vulnerability** when that button is available. This sends a private report to the repository maintainers. GitHub's [private-reporting instructions](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately) explain the process.

If the button is absent, this repository has not made that private reporting route available. Open an [issue requesting a private security contact](https://github.com/aaronabraham311/raga/issues/new), and include only the contact request. Do not post vulnerability details, credentials, private recordings, or a working exploit in a public issue, discussion, or pull request. Wait for an agreed private channel before sharing the report.

Include:

- The affected commit or release, operating system, and dependency versions.
- A minimal reproduction using synthetic or otherwise shareable data.
- The expected and observed behavior, impact, and any relevant configuration with secrets removed.
- Whether the issue involves local file access, the browser/API boundary, imported audio or bundles, model-written code, or remote generation.

Test with data and environments you control. Preserve enough evidence to reproduce the issue without sending private libraries, provider tokens, or unrelated job traces. Use a disposable demo library for application testing; do not run untrusted or saved model programs directly on your host.

## Scope and expectations

Raga's local library and player are distinct from remote processing. Real generation can send audio to Modal and model providers through OpenRouter. See [the README](README.md#generate-an-arrangement) for that boundary and the associated costs.

The repository does not currently offer a response-time guarantee or a bug bounty. Security reports about third-party services or dependencies may also need to reach their maintainers through those projects' reporting channels.
