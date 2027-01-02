# Workbench GitHub App setup

## Decision record

| Decision | Implementation boundary |
| --- | --- |
| Dedicated identity | Use a private GitHub App named `airsign-bot` owned by the Workbench maintainer. Keep code and review in this repository. The requested slug is provisional until GitHub accepts it. |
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

## Next gates

- **12.2** Verify live identity and exact grants in a trusted context, then run a read-only issue pilot. Check changed identities, suspensions, partial reads and duplicate deliveries. No secrets in PR jobs or client processes.
- **12.3** Review the policy and permission change separately before enabling any write. Exercise dry runs, public-output checks, replay protection and an emergency stop. Start with one reviewed template. Keep assignments, closures and code changes behind human review.
- **Rollback** Suspend the installation and stop dependent workflows. Revoke any issued credentials separately. This offline checker creates no installation, credential or stored state.

GitHub references include [registration parameters](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-using-url-parameters), [App metadata](https://docs.github.com/en/rest/apps/apps) and [installation inventory](https://docs.github.com/en/rest/apps/installations).
