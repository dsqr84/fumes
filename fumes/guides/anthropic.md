# Anthropic API

Fumes reads your **API-key spend** from Anthropic's cost report. This is the pay-as-you-go API, not a
Claude Pro or Max subscription (those show in the Claude limits cell instead). Anthropic has no
balance API, so you enter your current credit once and Fumes counts it down.

## Get an Admin key

The cost report is part of the Admin API, which needs an **Admin key** (it starts with
`sk-ant-admin`). An ordinary API key (`sk-ant-api…`) is refused.

**An individual account has no Admin API.** If you signed up to the Claude Console on your own, your
account is an individual one: there is no Admin keys page, and the cost report is refused even with
the right key. Convert it to a team first; you can be its only member.

1. **Convert to a team:** open [Settings → Organization](https://platform.claude.com/settings/organization)
   and follow the prompt to turn your individual account into a team (organisation).
2. **Create the Admin key:** as the team's admin, open
   [Settings → Admin keys](https://platform.claude.com/settings/admin-keys), create a key named `Fumes`,
   pick an expiry date, and copy it.
3. Paste it into the key field here and choose **Test**.

## Limit this key

- **There are no permissions to choose.** Every Console Admin key has full access. It can manage
  your organisation as well as read costs, and Anthropic offers no read-only kind.
- **Set an expiry date.** A key that expires limits how long a leak can last. When it runs out,
  Fumes shows Anthropic as not connected until you save a new key.
- **Use it for Fumes alone.** Named `Fumes`, it can be revoked without breaking anything else.
- **Where it goes.** Fumes only calls the cost report with it, keeps it in Windows Credential
  Manager and sends it only to `api.anthropic.com`.

## Enter your credit

Open [Billing](https://platform.claude.com/settings/billing), copy your **credit balance**, and enter
it under **Credit balance** here. Fumes subtracts the cost report's spend from then on; enter it
again after each top-up.

The cost report covers finished days only (they end at midnight UTC). Anything you spent on the day you
enter the balance, before entering it, is subtracted again once that day is reported, so the balance can
read low. Entering it early in the UTC day keeps the difference small.
