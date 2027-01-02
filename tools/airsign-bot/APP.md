# Workbench GitHub App setup

## Decision record

| Decision | Implementation boundary |
| --- | --- |
| Dedicated identity | Use a private GitHub App named `airsign-bot` owned by the Workbench maintainer. Keep code and review in this repository. The pilot expects App ID 6506863 and installation ID 200502001. |
| Bounded autonomy | Start with read-only issue metadata. Future automation may use reviewed templates for informational comments and reminders and a fixed allowlist of labels. Assignment and closure need separate human approval. This setup enables no writes. |
| Hybrid intelligence | Deterministic analysis works without a model. Local models and explicit per-task cloud opt-in are future options. A model cannot grant permissions or approve an action. |
| One repository | Only abhinavtie2008/airsign-workbench, ID 1518064886. Reject all-repository installations, forks and changes of owner or visibility pending review. |

Existing Actions retain their own identity. Registering the App does not change the failure watcher or start a listener. The current policy continues to govern all operations. Never allow automatic PR approval, merge, release or permission changes.

## Phase 12.1 — Owner setup

Run from `tools/airsign-bot` after [installation](README.md).

```sh
.venv/bin/python -m airsign_bot.app_setup registration
```

1. Check that GitHub is signed in as the intended personal owner, abhinavtie2008 (ID 245568536). Review the generated [registration form](https://github.com/settings/apps/new?name=airsign-bot&url=https%3A%2F%2Fgithub.com%2Fabhinavtie2008%2Fairsign-workbench&public=false&webhook_active=false&request_oauth_on_install=false&issues=read). It is editable. If the name is taken, pause and update the expected identity through review before installation.
2. Confirm owner-only installation, Issues read-only and automatic Metadata read-only. Leave all other permissions unset. Disable webhooks, event subscriptions, device flow and user authorization. No callback, external host or private key is needed for this check.
3. Register once. Generate a private key before installing and keep the downloaded PEM outside every checkout and synced folder, readable only by the owner. Under Install App, choose the owner's account and select only airsign-workbench. If GitHub requires broader access, stop. Record the numeric App ID from settings and installation ID from the installation page separately.
4. Check the installation scope and settings against the evidence format below. Suspend or uninstall if scope drifts. Never paste a PEM, secret, token or full API response into a repository, command argument or chat.

## Offline evidence check

The following is a synthetic example. Substitute the observed values, including both sample IDs. Prefer an independently captured, complete inventory. Copy only the named fields from GitHub settings and installation metadata. Use the total repository count across all pages. The three boolean settings are owner observations. An unknown value is grounds to stop.

```json
{
  "installation": {
    "id": 22, "app_id": 11, "app_slug": "airsign-bot",
    "account": {"id": 245568536, "login": "abhinavtie2008", "type": "User"},
    "repository_selection": "selected",
    "permissions": {"metadata": "read", "issues": "read"},
    "suspended_at": null, "events": []
  },
  "total_count": 1,
  "repositories": [
    {"id": 1518064886, "full_name": "abhinavtie2008/airsign-workbench", "private": false, "fork": false}
  ],
  "owner_only": true, "webhooks_enabled": false, "oauth_on_install": false
}
```

Save the projection in a private location outside the checkout. Pass the independently recorded numeric IDs in App, installation order.

```sh
.venv/bin/python -m airsign_bot.app_setup check 11 22 < "$HOME/workbench-installation.json"
```

The checker reads up to 64 KiB and emits a status without the input. Exit 0 means that the supplied snapshot matched. Exit 1 indicates a mismatch or invalid data. Exit 2 indicates incorrect usage. A match cannot prove authenticity, freshness or live access. Never use it as authorization.

## Phase 12.2 — Read-only pilot

Confirm the owner-only, webhook and OAuth settings manually before each test. The pilot cannot attest to every UI setting. Use only independently reviewed code on protected main. No PR, MCP client, model or Python package needs a key.

### First run on the owner's computer

From the repository root with Node.js 22 or newer, substitute the absolute path of the original private file. On Windows restrict access using file security settings. On Linux and macOS use owner-only permissions (chmod 600).

```powershell
node .\tools\airsign-bot\app-pilot.mjs --key-file "C:\Private\airsign-bot.pem"
```

Only the path goes on the command line. Never pass key contents. To test offline without credentials, run `node --test tools/airsign-bot/app-pilot.test.mjs` instead.

The pilot signs a short-lived App JWT and checks the App, sole installation, account, grants, events and suspension. A metadata-only token checks the entire installation inventory before a second token can read Workbench issues. Both must show only the expected public non-fork. The script requests revocation of each received token in a finally block. The only POST and DELETE requests manage installation tokens.

Exit 0 requires `status=ok` and `writes_enabled=false`. Compare open_issues, unassigned and blocked (status:blocked) with the GitHub Issues tab. Pull requests are excluded. Consistent duplicate numbers count once. Missing label or assignee evidence and conflicting counts across pages suppress the entire report. Counts can shift during pagination. The read stops without a report beyond five pages of 100 entries or 4 MiB per response. GitHub can return issue bodies, which are discarded in memory. No issue text, tokens, raw errors or artifacts are published.

Exit 1 returns a refusal stage. Check file access and key format for configuration or signing. Check identity, grants, clock and repository selection for app through repository. For issues, check API availability and size limits. Never widen permissions to bypass a refusal. A cleanup failure, interrupted run or lost token response can leave a token valid until expiry. Suspend the installation and investigate before retrying. Rotate the key if exposure is suspected.

### Optional manual Actions run

1. After independent review and merge, protect main. Create the [environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments) `airsign-bot-read` under repository Settings → Environments. Allow only the selected branch main, no tags. Require a trusted reviewer, preferably a second maintainer with self-review prevented. Disable administrator bypass. If protection is unavailable, keep the pilot local.
2. Add the complete PEM as environment secret `AIRSIGN_APP_PRIVATE_KEY` only there. Review every workflow using that environment before approving any deployment. Never create a repository-wide key.
3. Set the repository Actions variable `AIRSIGN_PILOT_ENABLED` to `true` for the test. As the owner, dispatch **AirSign Bot read-only pilot** on main. Verify the workflow and current commit before approval. A skipped job is not evidence. A rerun is refused, so dispatch a new run after fixing any problem.
4. Check the final status and counts. Treat all logs as public. Remove the variable after testing. To stop, also cancel queued and running pilots, remove the environment secret and suspend the installation. Removing the variable alone cannot stop a running job.

## Next gates

- **12.3** Review the policy and permission change separately before enabling any write. Exercise dry runs, public-output checks, replay protection and an emergency stop. Start with one reviewed template. Keep assignments, closures and code changes behind human review.
- **Rollback** Suspend the installation and stop dependent workflows. Revoke any issued credentials separately. This offline checker creates no installation, credential or stored state.

GitHub references include [registration parameters](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-using-url-parameters), [App metadata](https://docs.github.com/en/rest/apps/apps) and [installation inventory](https://docs.github.com/en/rest/apps/installations).
