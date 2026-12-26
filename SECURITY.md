# Security

## Reporting a problem

Please report security problems privately, through GitHub: on the repository page open
**Security → Report a vulnerability**. Don't open a public issue for them. You'll get an
answer, and a fix will be released and credited (if you want) once it's ready.

Useful to include: the version (`openwarframe version`), your OS, what an attacker could do,
and the steps to reproduce it. Never include your account ID, inventory file, game log or
anything from `logs/` without looking at it first.

## What OpenWarframe is careful about

- **The game session key.** Reading the game's session (Windows, opt-in) finds a key that can
  download your inventory. It is used for one request and never saved; logs mask it, along
  with account IDs (in the app's logs, `-v` output and saved reward screens).
- **API keys for cloud models (Ask, optional).** They are kept in Windows Credential Manager or
  the macOS Keychain, never in the app's files or backups, and are not sent back to the page.
  Each goes only to its own provider, over HTTPS and without following redirects; a key that
  looks like another provider's is refused before it is sent. Logs mask them.
- **The local app server.** It listens on 127.0.0.1 only, answers only requests addressed to
  it by name (DNS rebinding), checks the Origin of every change, can't be framed, and serves
  a Content-Security-Policy whose scripts need a nonce that changes with every page load.
  Every change must also carry a token that is new each launch and known only to the page
  the server served (and to a second launch of the app, through the lock file). Refused requests are noted in the log (at most once a minute),
  as are consent changes, session reads and update installs.
- **Files from elsewhere.** Inventory files and data from warframe.market and the community
  exports are treated as untrusted: values are checked and escaped; exported spreadsheets
  never contain formulas from game data.
- **Releases.** Built by GitHub Actions with read-only tokens and actions pinned to commits;
  each zip has a SHA-256 checksum on the release page. The builds are not code-signed.

## Known limits

- **Updates trust GitHub.** The in-app updater downloads only from this repository's GitHub
  releases (it refuses other addresses, and downloads redirected away from GitHub) and checks
  the file against the release's SHA-256 list. The list comes from the same release, so this
  catches broken downloads, not a compromised GitHub account. Signed releases would need a
  signing key kept outside GitHub; until then, the protection is the repository's own
  security (two-factor sign-in, protected tags).
- **Console profiles over plain HTTP.** The public profile endpoints for console platforms
  sometimes refuse HTTPS. The app then retries over plain HTTP, but only when HTTPS could not
  connect at all, never after an HTTPS answer or a certificate problem. The data is the public
  profile, and everything read from it is checked and escaped like any other outside data.
- **Build tool versions.** The install script pins the uv installer version, and the release
  build pins uv and Inno Setup. The built app's Python packages come from `uv.lock`, with
  hashes. A source install (`install.ps1`) uses the `constraints.txt` attached to the
  release, which pins every version but carries no hashes: constraint files can't.

## Supported versions

Only the latest release gets fixes. The app tells you when a newer one is out.
