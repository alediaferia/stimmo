---
description: Check in Chrome that a new stimmo release is live, and close its release:verify issue
---

# Release live check

Every release (`release.yml`) ends by filing one open issue labelled `release:verify`, titled
`Live check: vX.Y.Z`. The check itself runs in a browser on the owner's machine through Claude in
Chrome, because Cloudflare's bot protection answers CI runners and cloud sessions with 403. A
scheduled task runs this procedure; it can also be run by hand after any release.

## Steps

1. List open issues in `alediaferia/stimmo` labelled `release:verify` (`gh api`, REST). None:
   say "No release to check." and stop. Several: check only the newest tag and close the older
   ones as superseded, saying which release superseded them.
2. Load the Claude in Chrome tools in one ToolSearch call, get the tab context, and open a new
   tab. If Chrome is not reachable (the machine is off, the extension is not connected), leave
   the issue open, say so in one line, and stop: the next run retries.
3. Open `https://stimmo.it/it/` and run in the page:

   ```js
   const stamp = (document.querySelector('.stamp') || {}).textContent;
   const paths = ['/it/', '/en/', '/it/zones', '/it/milano/brera-prezzi-al-mq',
                  '/it/costi-acquisto-casa-milano', '/sitemap.xml', '/robots.txt'];
   const codes = {};
   for (const p of paths) codes[p] = (await fetch(p, {cache: 'no-store'})).status;
   ({stamp, codes})
   ```

4. Close the tab.
5. Judge:
   - **Pass**: `stamp` is `stimmo · vX.Y.Z · Milano` for the issue's tag, and every code is 200.
     Comment the result on the issue (the stamp and the codes) and close it.
   - **Not yet**: the stamp shows the previous version and the release is less than 30 minutes
     old. Leave the issue open; the next run retries.
   - **Fail**: the stamp is still the previous version 30 minutes after the release (the VPS
     probably rolled back an unhealthy container), or any page is not 200. Comment the evidence
     on the issue, keep it open, and open (or comment on) the issue titled
     `main CI failing: Release live check` with labels `ci-failure`, `loop:product`, `tier:t1`,
     assigned to `alediaferia`, so the release loop's gates pause automatic releases and the CI
     triage picks it up. Never roll anything back yourself.

The repository is public: comments carry the stamp, the paths and the status codes only.

## Output

One line: the tag and pass / not yet / fail, with the issue link.
