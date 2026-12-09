# Deployment and recovery runbook

## Production status — 9 December 2026

The WordPress-to-static migration is complete. The [first production release](https://github.com/MarianaRodrigo1/greens/actions/runs/48376273217)
passed CI, protected FTPS publication, and public checksum/HTTP checks. The
`production` environment has its exact branch restriction and dedicated FTPS
secrets; `DEPLOY_ENABLED=true` enables automatic releases. The original WordPress
files, unchanged database, and verified full-account backup remain on the hosting
server outside the web root. The retired Softaculous registration was removed
without deleting files, the database, or its user.

For routine work, commit or merge into **production**, then open [Actions → Website
CI and production](https://github.com/MarianaRodrigo1/greens/actions/workflows/site.yml)
and select the newest run for that branch. Both **validate** and **publish** must
succeed. Check [deployment.json](https://greenbar.pt/deployment.json) for the live
SHA and workflow link. The setup and first-migration instructions below are for
recreating this configuration or performing disaster recovery.

## Verified hosting baseline — 9 December 2026

- Site: https://greenbar.pt/; `www` redirects to the apex.
- cPanel: https://cpanel122.dnscpanel.com:2083/; document root `/home/greenba1/public_html`.
- A record: `185.12.116.122`; `www` is a CNAME to `greenbar.pt`; no conflicting AAAA.
- Authoritative DNS: `dns1`–`dns4.host-redirect.com`. Do not change website DNS.
- Email uses external MX servers and `mail2.mailbox.pt`; leave mail DNS and routing alone.
- FTPS: `cpanel122.dnscpanel.com:21`. `ftp.greenbar.pt` does not resolve.
- TLS certificate validation and protected data channels are mandatory. No plaintext fallback.
- GitHub default branch stays `main`; the live-release branch is `production`.

## Owner setup before any hosting operation

The repository owner must configure
https://github.com/MarianaRodrigo1/greens/settings/environments:

1. Create environment `production`.
2. Set deployment branches/tags to **Selected branches and tags**, and add the
   exact **branch** `production`. Do not add a tag policy with that name.
3. Leave required reviewers and wait timers off, as agreed for automatic releases.
4. Add environment secrets `DEPLOY_FTPS_USER` and `DEPLOY_FTPS_PASSWORD` for the
   dedicated website-only FTP account. Never add the cPanel administrator password.
5. At repository Actions variables, set `DEPLOY_ENABLED` to `false` initially.

Create the FTP account in cPanel with its directory set to
`/home/greenba1/public_html`, not the home directory. Suggested login:
`githubdeploy@greenbar.pt`; use a newly generated password. Keep the password in a
password manager and the environment secret. Its FTP root must be `/`.

Verify environment branch policies and secret names before enabling deployments.
An environment implicitly created by a workflow has no branch restrictions and is
not a completed setup. Repository-level secrets are not a substitute.

## First migration: WordPress to static files

Keep `DEPLOY_ENABLED=false` throughout these steps. Keep an operator in cPanel
until the first static release passes public smoke checks.

1. In HTTP Cache Manager, change `greenbar.pt` from Static to Disabled. Allow up to
   30 minutes for the setting to take effect; the HTTP preflight must pass afterward.
   Mutable asset filenames use `Cache-Control: no-cache` for revalidation.
2. Run **Website CI and production** manually on branch **production**, operation
   **preflight**. It verifies passive protected FTPS transfers, replacement renames,
   real public maintenance responses, and staging restrictions without changing
   WordPress files. Do not proceed if it fails.
3. Create and verify a cPanel full-account backup in the home directory, outside
   `public_html`. It must include the WordPress database, uploads, configuration,
   and original hidden files. Keep this backup on the hosting server, as requested
   for this migration. Verify it by extracting a copy into a new private directory
   outside the web root and checking the WordPress files and SQL dump. Never
   commit or upload the backup to GitHub or export it to another destination
   without the owner's explicit authorization.
4. Record the current production SHA and the successful CI artifact for it. Avoid
   further production commits until bootstrap completes; preparation records this
   exact SHA.
5. Run the workflow manually on **production**, operation **prepare**, checking
   **backup_verified** only after step 3. This installs the new maintenance gate and
   records the prepared SHA. Confirm public requests return 503 with Retry-After.
6. In cPanel, move the retired WordPress files/directories into a dated archive
   outside the document root. Preserve `.deploy`, `.well-known`, `cgi-bin`, the new
   `.htaccess`, `maintenance.html`, Pure-FTPd's `.ftpquota`, and the host's `.nocache`
   marker. The original WordPress `.htaccess` must
   already be in the verified backup. Keep the database intact. All legacy
   WordPress files, including old dotfiles and logs, must leave the document root;
   bootstrap refuses unexpected files.
7. Remove the WordPress installation **from Softaculous registration only**. Do not
   use **Remove Completely** and do not delete the database. Softaculous automatic
   upgrades were disabled and cPanel had no cron jobs at assessment time.
8. Run operation **bootstrap** on the same production SHA. The validated package
   includes all eight preserved PDFs at their original URLs. The script stages and
   re-downloads every file for checksum verification, retains its archive, then
   publishes under maintenance and runs public checks.
9. Verify the homepage and privacy page on desktop/mobile and check a real menu PDF.
   If bootstrap fails, maintenance stays on; use WordPress restoration below.
10. Only after bootstrap succeeds, set repository variable `DEPLOY_ENABLED=true`.
    Make the next reviewed production commit and verify its automatic deployment
    and `https://greenbar.pt/deployment.json` SHA. No per-release approval is needed.

## Normal releases

A direct commit or merged PR that updates `production` runs validation and deploys
the exact validated archive. Opening a PR does not deploy. A failed CI run has no
hosting credentials and cannot alter the live site.

The publisher serializes against rollback jobs and also acquires `.deploy/lock` on
the server. It refuses to overwrite unexpected edits to managed live files. It
skips a superseded commit before starting hosting changes. Do not cancel an active
publication; a newer release waits. GitHub may replace intermediate pending runs
with the newest pending run.

Files are staged below `.deploy/incoming/<sha>`. Successful archives are retained
below `.deploy/releases/<sha>/site.tar.gz`; the five most recent successful SHAs
are listed in `.deploy/state.json`. Deployment storage is denied over HTTP. Only
public static files and release metadata belong there; never store database
backups or credentials there. GitHub retains the tested package artifact for 90 days.

Maintenance is controlled by `.deploy/maintenance` and returns HTTP 503 with
`Retry-After: 60`. The ACME challenge path is exempt. All changed files publish
while that marker exists. `.htaccess` is replaced without an intentional gap;
the new configuration honors the same marker. Existing cPanel-managed paths are
outside the deployment manifest and are not deleted.

The script checks live file checksums, security/cache headers, canonical redirects,
legacy URL/menu redirects, custom 404 behavior, and private-path protection. A
publication or health-check failure restores the previous successful static
archive. A failed restoration leaves maintenance enabled and prints operator
instructions. Check the workflow result and summary rather than assuming a push
means deployment succeeded.

## Manual static rollback

1. Set repository variable `DEPLOY_ENABLED=false` to pause forward releases.
2. Cancel queued publication runs; allow any active publisher to finish. Do not
   remove the server lock while a workflow is active.
3. Choose a full successful SHA from `.deploy/state.json` (`previous` or `retained`).
4. Run the workflow on **production**, operation **rollback**, with **release_sha**.
   This job does not depend on the current source passing validation.
5. Verify the workflow succeeds and public `deployment.json` reports that SHA.
6. Fix/revert the bad production code before setting `DEPLOY_ENABLED=true` again.
   Dispatch **deploy** or push a new production commit to publish the correction.

Rollback is also allowed to restore the current retained SHA to repair detected
file drift. It never accepts an arbitrary branch or an unretained release.

## WordPress restoration / emergency recovery

The first bootstrap cannot automatically restore WordPress: its backup contains
private database/configuration data outside the FTPS account's permitted root.

1. Pause automatic deployments with `DEPLOY_ENABLED=false`.
2. Ensure no publishing workflow remains active. Leave maintenance enabled while
   repairing an incomplete static release. If a failed connection prevented the
   maintenance marker from being created, inspect the live site immediately.
3. For WordPress restoration, use cPanel to restore the archived WordPress files
   and **original** `.htaccess` into `public_html`; restore the matching database
   backup if needed. The unchanged original database may be reused after verifying
   it belongs to that backup. Keep email and `.well-known` data intact.
4. Confirm PHP/WordPress and its canonical redirects work. The original `.htaccess`
   replaces the static maintenance/retired-PHP rules; remove leftover static
   `index.html` so WordPress's `index.php` handles `/`. Restore the prior cache and
   Softaculous registration only if WordPress is becoming the live site again.
5. For a static recovery with a stuck lock, inspect `.deploy/lock/owner.json`, the
   corresponding workflow run, and server state. Only after confirming no live
   publisher exists, remove that exact lock directory in cPanel and dispatch a
   retained-release rollback. Never blindly delete `.deploy` or a maintenance marker.
6. Remove maintenance only after the selected complete release is restored and
   public checks pass. Record the failure and the recovered SHA in the incident notes.

## Credentials and lifecycle

Use the cPanel user interface to rotate the dedicated FTPS password, then update
the environment secret and run **preflight**. Keep the cPanel administrator login
outside Actions. Rotate the administrator password shared for initial setup once
the handover is complete. Do not put credentials in command arguments, workflow
files, URLs, logs, artifacts, or this repository.

Retain the original WordPress backup outside the web root until the owner
separately retires it. Do not change DNS or email configuration during release
cleanup. If the hosting provider changes its FTP certificate/hostname or Apache
handling, re-run preflight before another publication.
