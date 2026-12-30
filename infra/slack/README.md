# Slack and Teams alerts

Code: `backend/app/notifications/` (`chat.py`, `slack_app.py`, `channels/`). Every secret goes to the token vault (`infra/vault/README.md`): its master key must exist first.

## How each service is connected

| | Slack | Teams |
| --- | --- | --- |
| Mode | CutCosts application installed with OAuth, scope `incoming-webhook` only | Workflows webhook, created by the customer, who pastes its address |
| What we can do | Post in the one channel chosen on the Slack page. Nothing to read | Post in the one channel of the workflow. Nothing to read |
| Secrets stored | The webhook address of each channel, and the token of the workspace, used only to revoke | The address of each channel |
| Disconnecting | Erased here. With the last channel of a workspace, `auth.revoke` removes the token and its webhooks at Slack | Erased here. Microsoft documents no way to cancel it from outside: the customer deletes the workflow |

Not chosen: `chat:write` in Slack (its token is not limited to one channel), Microsoft Graph (no normal message without a signed-in user), a Teams bot (an application to install in every team), Office 365 connectors (stopped in May 2026).

## Create the Slack application

One per environment, on <https://api.slack.com/apps>, "From scratch":

1. **OAuth & Permissions**, Redirect URLs: `https://staging.cutcosts.tech/dashboard/settings/slack` (or `https://cutcosts.tech/...` in production).
2. **Incoming Webhooks**: on. Bot Token Scopes must list `incoming-webhook` and nothing else: a connection with more rights is refused.
3. **Manage Distribution**: activate public distribution, or only our own workspace can install it.
4. Put the client id and secret in `SLACK_CLIENT_ID` and `SLACK_CLIENT_SECRET`, set `ENABLED_TOKEN_SERVICES=slack,teams`, then deploy.

## Open it to a plan

The plan decides, with `subscription_plans.has_chat_alerts`. It is false on every plan until Growth exists. To try it **in staging only**:

```sql
UPDATE subscription_plans SET has_chat_alerts = true WHERE name = 'starter';
```

## To check with real accounts before production

The documentation does not settle these points:

- Slack: installing twice in one workspace keeps both webhooks working, and `auth.revoke` stops both.
- Slack: two CutCosts organizations connected to the same workspace probably share one token. Disconnecting one would then stop the other: its channels would show as not working and its alerts go to the owners by email.
- Teams: the host of the addresses given today. Accepted: `*.api.powerplatform.com` and `*.logic.azure.com`, with a `sig` parameter (`channels/teams.py`).
- Teams: what a deleted or stopped workflow answers. 401, 403, 404 and 410 mark the channel as not working at once; anything else after five tries.
