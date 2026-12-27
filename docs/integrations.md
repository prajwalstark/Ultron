# Integrations

<!-- Written by scripts/generate_docs.py from the code. Do not edit it by hand. -->

OpenTeammate talks to these apps directly, with your own credentials. No broker sits in between.
Connect an app under **Integrations**, press **Test connection**, and then choose under a
teammate's **Permissions** tab which actions it may use. A new connection gives no teammate access.

Everything on this page is also shown in the app, next to the form that needs it.

## Signing in with OAuth

Some apps only let registered applications sign in. You register OpenTeammate once with your own
account at the app, which is free, and enter the client ID and secret under **Integrations**. The
redirect address to register is your address followed by `/api/integrations/oauth/callback`, for
example `http://localhost:8700/api/integrations/oauth/callback`. The page of each app shows it
ready to copy.

Set `OPENTEAMMATE_PUBLIC_URL` before you register, because the redirect address contains it. Most
apps accept plain `http` only for `localhost`.

## What teammates may do

"Asks you" means the action waits under **Needs you** until you approve, edit or reject it.

## Gmail

Read, sort, draft and send email.

**Sign in with Google**

1. In Google Cloud Console, create a project and enable the Gmail API.
2. Set up the OAuth consent screen. While it is in testing, add your own address as a test user.
3. Create an OAuth client ID of type Web application and add the redirect address shown here.
4. Copy the client ID and client secret into the form.

Register it at <https://console.cloud.google.com/apis/credentials>.

It asks for these permissions: `openid`, `email`, `https://www.googleapis.com/auth/gmail.modify`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Search messages | on its own | on its own | on its own |
| Read message | on its own | on its own | on its own |
| Create draft | never | asks you | on its own |
| Send message | never | asks you | asks you |
| Label message | never | asks you | on its own |
| Trash message | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Outlook

Outlook mail and calendar.

**Sign in with Microsoft**

1. In the Microsoft Entra admin center, open App registrations and choose New registration.
2. Pick the account types you need, and add the redirect address shown here as a Web platform.
3. Under API permissions, add these delegated Microsoft Graph permissions: Mail.ReadWrite, Mail.Send, Calendars.ReadWrite.
4. Under Certificates & secrets, create a client secret. Copy its value and the application (client) ID into the form.

Register it at <https://entra.microsoft.com/>.

It asks for these permissions: `offline_access`, `User.Read`, `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Search messages | on its own | on its own | on its own |
| Read message | on its own | on its own | on its own |
| Create draft | never | asks you | on its own |
| Send message | never | asks you | asks you |
| Categorize message | never | asks you | on its own |
| List events | on its own | on its own | on its own |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Email (IMAP)

Any mailbox, using its IMAP and SMTP servers.

**Address and app password**

1. Find the IMAP and SMTP server names in your provider's help pages.
2. If you use two-step verification, create an app password and enter it here instead of your normal one.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Search messages | on its own | on its own | on its own |
| Read message | on its own | on its own | on its own |
| Create draft | never | asks you | on its own |
| Send message | never | asks you | asks you |
| Flag message | never | asks you | on its own |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Google Calendar

See your schedule, find free time and manage events.

**Sign in with Google**

1. In Google Cloud Console, create a project and enable the Google Calendar API.
2. Set up the OAuth consent screen. While it is in testing, add your own address as a test user.
3. Create an OAuth client ID of type Web application and add the redirect address shown here.
4. Copy the client ID and client secret into the form.

Register it at <https://console.cloud.google.com/apis/credentials>.

It asks for these permissions: `openid`, `email`, `https://www.googleapis.com/auth/calendar.events`, `https://www.googleapis.com/auth/calendar.readonly`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List events | on its own | on its own | on its own |
| Create event | never | asks you | on its own |
| Invite people | never | asks you | asks you |
| Delete event | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Slack

Read channels and post messages as your teammate.

Choose one of these ways to connect.

**Bot token**

1. Open api.slack.com/apps and create an app from scratch in your workspace.
2. Under OAuth & Permissions, add these bot token scopes: channels:read, channels:history, groups:read, groups:history, chat:write, users:read.
3. Install the app to your workspace and paste the bot token here.
4. Invite the app to each channel it should read or post in.

**Add to Slack**

1. Open api.slack.com/apps and create an app from scratch.
2. Under OAuth & Permissions, add the redirect address shown here. Slack requires https.
3. Copy the client ID and client secret from Basic Information into the form.

Register it at <https://api.slack.com/apps>.

It asks for these permissions: `channels:read`, `channels:history`, `groups:read`, `groups:history`, `chat:write`, `users:read`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List channels | on its own | on its own | on its own |
| Read channel | on its own | on its own | on its own |
| Post message | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Microsoft Teams

Read and post in Teams channels and chats.

**Sign in with Microsoft**

1. In the Microsoft Entra admin center, open App registrations and choose New registration.
2. Pick the account types you need, and add the redirect address shown here as a Web platform.
3. Under API permissions, add these delegated Microsoft Graph permissions: Team.ReadBasic.All, Channel.ReadBasic.All, ChannelMessage.Read.All, ChannelMessage.Send, Chat.ReadWrite.
4. Under Certificates & secrets, create a client secret. Copy its value and the application (client) ID into the form.

Register it at <https://entra.microsoft.com/>.

It asks for these permissions: `offline_access`, `User.Read`, `Team.ReadBasic.All`, `Channel.ReadBasic.All`, `ChannelMessage.Read.All`, `ChannelMessage.Send`, `Chat.ReadWrite`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List channels | on its own | on its own | on its own |
| Read channel | on its own | on its own | on its own |
| Post message | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Discord

Read channels and post messages through a bot.

**Bot token**

1. Open discord.com/developers/applications and create an application.
2. Under Bot, turn on Message Content Intent, then reset and copy the token.
3. Under OAuth2, make an invite link with the bot scope and the permissions View Channels, Read Message History and Send Messages. Open it to add the bot to your server.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List channels | on its own | on its own | on its own |
| Read channel | on its own | on its own | on its own |
| Post message | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Telegram

Send messages and read what people write to your bot.

**Bot token**

1. In Telegram, message @BotFather, send /newbot and follow the steps.
2. Paste the token it gives you here.
3. Send your new bot a message, so it is allowed to write to you.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Read messages | on its own | on its own | on its own |
| Send message | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## GitHub

Issues, pull requests, code and CI results.

Choose one of these ways to connect.

**Personal access token**

1. On GitHub, open Settings, Developer settings, Personal access tokens, Fine-grained tokens.
2. Choose only the repositories your teammates should reach.
3. Allow Contents, Issues and Pull requests (read and write) and Actions and Metadata (read).
4. Create the token and paste it here.

**Sign in with GitHub**

1. On GitHub, open Settings, Developer settings, OAuth Apps and create a new app.
2. Use the redirect address shown here as the authorization callback URL.
3. Copy the client ID and a new client secret into the form.

Register it at <https://github.com/settings/developers>.

It asks for these permissions: `repo`, `read:user`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List repositories | on its own | on its own | on its own |
| List issues | on its own | on its own | on its own |
| Read issue | on its own | on its own | on its own |
| List pull requests | on its own | on its own | on its own |
| Read pull request | on its own | on its own | on its own |
| Read path | on its own | on its own | on its own |
| List ci runs | on its own | on its own | on its own |
| Create issue | never | asks you | asks you |
| Comment | never | asks you | asks you |
| Update issue | never | asks you | on its own |
| Create pull request | never | asks you | asks you |
| Merge pull request | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## GitLab

Issues and merge requests, on gitlab.com or your own server.

Choose one of these ways to connect.

**Access token**

1. In GitLab, open your profile's Preferences, Access tokens and add a new token.
2. Give it the api scope (or read_api if teammates should only read).
3. Paste the token here. Change the server address if you host GitLab yourself.

**Sign in with GitLab**

1. In GitLab, open Preferences, Applications and add a new application.
2. Use the redirect address shown here and select the api scope.
3. Copy the application ID and secret into the form.

Register it at <https://gitlab.com/-/user_settings/applications>.

It asks for these permissions: `api`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List projects | on its own | on its own | on its own |
| List issues | on its own | on its own | on its own |
| List merge requests | on its own | on its own | on its own |
| Read item | on its own | on its own | on its own |
| Create issue | never | asks you | asks you |
| Comment | never | asks you | asks you |
| Create merge request | never | asks you | asks you |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Jira

Search, create, comment on and move issues in Jira Cloud.

**API token**

1. Open id.atlassian.com, Security, API tokens and create a token.
2. Enter your site address, the email address of your Atlassian account, and the token.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Search issues | on its own | on its own | on its own |
| Read issue | on its own | on its own | on its own |
| Create issue | never | asks you | asks you |
| Comment | never | asks you | asks you |
| Move issue | never | asks you | on its own |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Linear

Search, create, comment on and update Linear issues.

Choose one of these ways to connect.

**API key**

1. In Linear, open Settings, Security & access, and create a personal API key.
2. Limit it to the teams and permissions your teammates need, then paste it here.

**Sign in with Linear**

1. In Linear, open Settings, API and create a new OAuth application.
2. Use the redirect address shown here, then copy the client ID and secret into the form.

Register it at <https://linear.app/settings/api>.

It asks for these permissions: `read`, `write`.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| List issues | on its own | on its own | on its own |
| Read issue | on its own | on its own | on its own |
| Create issue | never | asks you | asks you |
| Comment | never | asks you | asks you |
| Move issue | never | asks you | on its own |

An autonomous teammate can be allowed to send without asking, per action, under **Permissions**.

## Notion

Search, read and write pages that you share with the integration.

Choose one of these ways to connect.

**Internal integration**

1. Open notion.so/profile/integrations and create an internal integration.
2. Copy its secret here.
3. In Notion, open each page your teammates should reach and add the integration under Connections.

**Sign in with Notion**

1. Open notion.so/profile/integrations and create a public integration.
2. Use the redirect address shown here, then copy the client ID and secret into the form.

Register it at <https://www.notion.so/profile/integrations>.

| Action | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Search | on its own | on its own | on its own |
| Read page | on its own | on its own | on its own |
| Create page | never | asks you | on its own |
| Append to page | never | asks you | on its own |

## Anything else

- **Custom tools** call one HTTP address each, with your own key. Add them under **Integrations**, **Custom tool**.
- **MCP servers** bring whole sets of tools. See [MCP servers](mcp.md).
- **Webhooks** let any app start a task. See [Automations](automations.md).
