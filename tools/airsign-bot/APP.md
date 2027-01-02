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

The owner has already registered `airsign-bot`. For this installation skip registration and use the offline evidence check. The registration steps below are for initial setup only.

Run from `tools/airsign-bot` after [installation](README.md).

```sh
.venv/bin/python -m airsign_bot.app_setup registration
```

1. Check that GitHub is signed in as the intended personal owner, abhinavtie2008 (ID 245568536). Review the generated [registration form](https://github.com/settings/apps/new?name=airsign-bot&url=https%3A%2F%2Fgithub.com%2Fabhinavtie2008%2Fairsign-workbench&public=false&webhook_active=false&request_oauth_on_install=false&issues=read). It is editable. If the name is taken, pause and update the expected identity through review before installation.
2. Confirm owner-only installation, Issues read-only and automatic Metadata read-only. Leave all other permissions unset. Disable webhooks, event subscriptions, device flow and user authorization. No callback, external host or private key is needed for this check.
3. Register once. Generate a private key before installing and keep the downloaded PEM outside every checkout and synced folder, readable only by the owner. Under Install App, choose the owner's account and select only airsign-workbench. If GitHub requires broader access, stop. Record the numeric App ID from settings and installation ID from the installation page separately.
4. Check the installation scope and settings against the evidence format below. Suspend or uninstall if scope drifts. Never paste a PEM, secret, token or full API response into a repository, command argument or chat.

## Offline evidence check

Start with this deliberately incomplete template. Replace every placeholder from independent evidence. The only valid null is an explicitly observed `suspended_at` for an unsuspended installation. Never infer it from a missing field. Stop if any value is unknown.

```json
{
  "installation": {
    "id": null, "app_id": null, "app_slug": null,
    "account": {"id": null, "login": null, "type": null},
    "repository_selection": null, "permissions": null,
    "suspended_at": null, "events": null
  },
  "total_count": null,
  "repositories": [{"id": null, "full_name": null, "private": null, "fork": null}],
  "owner_only": null, "webhooks_enabled": null, "oauth_on_install": null
}
```

| Fields | Where the owner checks them |
| --- | --- |
| CLI App ID and installation ID | Read the numeric App ID in Developer settings → GitHub Apps → airsign-bot. Read the separate installation ID from the installed App configuration URL. Do not substitute the Client ID. |
| All fields inside `installation` | Copy the listed fields from the [App installation response](https://docs.github.com/en/rest/apps/apps#get-an-installation-for-the-authenticated-app) for the selected installation. Include the account identity, exact grants, event subscriptions and suspension timestamp. |
| `total_count` and `repositories` | Use the complete [installation inventory](https://docs.github.com/en/rest/apps/installations#list-repositories-accessible-to-the-app-installation) across all pages with no token-level repository filter. Record the four listed fields for every repository. |
| `owner_only` | In the App registration settings, verify that only the owning account can install it. |
| `webhooks_enabled` | Read the Webhook Active checkbox in the App settings. |
| `oauth_on_install` | Read the checkbox requesting user authorization during installation in the App settings. |

Obtain API evidence through a trusted owner-controlled client. The offline checker does not fetch it. Do not include credentials or raw responses in the file.

Save the projection in a private location outside the checkout. Pass the independently recorded numeric IDs in App, installation order.

```sh
.venv/bin/python -m airsign_bot.app_setup check "$APP_ID" "$INSTALLATION_ID" < "$HOME/workbench-installation.json"
```

The checker reads up to 64 KiB and emits a status without the input. Exit 0 means that the supplied snapshot matched. Exit 1 indicates a mismatch or invalid data. Exit 2 indicates incorrect usage. A match cannot prove authenticity, freshness or live access. Never use it as authorization.

## Next gates

- **12.2** Verify live identity and exact grants in a trusted context, then run a read-only issue pilot. Check changed identities, suspensions, partial reads and duplicate deliveries. No secrets in PR jobs or client processes.
- **12.3** Review the policy and permission change separately before enabling any write. Exercise dry runs, public-output checks, replay protection and an emergency stop. Start with one reviewed template. Keep assignments, closures and code changes behind human review.
- **Rollback** Suspend the installation and stop dependent workflows. Revoke any issued credentials separately. This offline checker creates no installation, credential or stored state.

GitHub references include [registration parameters](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-using-url-parameters), [App metadata](https://docs.github.com/en/rest/apps/apps) and [installation inventory](https://docs.github.com/en/rest/apps/installations).
