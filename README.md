# BW Photography automations

Four managers for the business, run as scheduled scripts:

| Manager | What it does |
|---|---|
| **Leads** | Pulls website form and Pixieset inquiry notifications (from the inbox), Instagram and Facebook DMs, and CSV exports into one Microsoft List. Auto-replies to new leads, sends up to two follow-ups, tracks status (New, Contacted, Followed Up, Booked, Lost). |
| **Email** | Sends templated emails from the business mailbox and a daily digest of unread mail to the owner. |
| **Scheduling** | Shows open slots from business hours and the Outlook calendar, books sessions (Outlook sends the invite), marks the lead Booked, and emails clients a reminder before their session. |
| **Social** | Publishes a queue of Instagram and Facebook posts (`posts/queue.yaml`) when they come due. Never double-posts. |

Everything runs against the **business Microsoft 365 tenant** through its own Entra app, so it's completely separate from any personal Microsoft account you've connected elsewhere. Leads live in a SharePoint list you can open in Microsoft Lists, Teams or Excel.

## Commands

```
bw setup check                      # verify mailbox, calendar, SharePoint and Meta access
bw setup leads-list                 # create the "Photography Leads" list (once)

bw leads sync                       # capture new inquiries, auto-reply
bw leads import-csv export.csv      # import from your booking platform
bw leads followups                  # nudge leads who haven't replied
bw leads set-status jane@x.com Booked
bw leads report

bw email templates
bw email send inquiry_reply jane@x.com --var first_name=Jane --var session_type="family session"
bw email digest

bw schedule availability family --days 14
bw schedule book family 2026-12-12T10:00 "Jane Doe" jane@x.com
bw schedule reminders

bw social validate
bw social upcoming
bw social publish-due
```

Add `--dry-run` before any command to read real data but only print what would be sent or changed. Try that first.

Emails are plain text files in `templates/`. Edit them freely; `$first_name`, `$session_type`, `$booking_link` and `$signature` are filled in automatically.

## Setup

### 1. Register an app in the business tenant

Sign in to <https://entra.microsoft.com> **as an admin of the business tenant**.

1. **App registrations → New registration.** Name it "BW Automations", single tenant. Copy the *Application (client) ID* and *Directory (tenant) ID*.
2. **Certificates & secrets → New client secret.** Copy the value (shown once).
3. **API permissions → Add → Microsoft Graph → Application permissions:**
   - `Sites.Selected`
   - `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`

   Then **Grant admin consent**.

### 2. Limit the app to the business mailbox (recommended)

Application mail permissions apply to every mailbox in the tenant by default. Scope them to just the business mailbox with Exchange RBAC for Applications. In Exchange Online PowerShell:

```powershell
Connect-ExchangeOnline
New-ServicePrincipal -AppId <client-id> -ObjectId <enterprise-app-object-id> -DisplayName "BW Automations"
New-ManagementScope -Name "BW Mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'hello@yourdomain.com'"
"Application Mail.ReadWrite","Application Mail.Send","Application Calendars.ReadWrite" | % {
  New-ManagementRoleAssignment -App <client-id> -Role $_ -CustomResourceScope "BW Mailbox"
}
```

Then remove the three mail/calendar permissions from the app in Entra (keep `Sites.Selected`), since the RBAC assignment now grants them for that one mailbox only. The `<enterprise-app-object-id>` is under **Enterprise applications**, not App registrations.

### 3. Give the app one SharePoint site

Pick (or create) a SharePoint site for the business, e.g. `yourdomain.sharepoint.com/sites/Studio`. In [Graph Explorer](https://developer.microsoft.com/graph/graph-explorer), signed in as an admin:

```
GET https://graph.microsoft.com/v1.0/sites/yourdomain.sharepoint.com:/sites/Studio
```

Copy the `id` into `config.yaml`. Then grant the app write access to only that site:

```
POST https://graph.microsoft.com/v1.0/sites/{site-id}/permissions
{ "roles": ["write"],
  "grantedToIdentities": [{ "application": { "id": "<client-id>", "displayName": "BW Automations" } }] }
```

### 4. Connect Instagram and Facebook

1. Make sure Instagram is a **Business or Creator** account linked to the studio's **Facebook Page**.
2. At <https://developers.facebook.com> create an app (type *Business*) and add the permissions: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `pages_messaging`, `instagram_basic`, `instagram_content_publish`, `instagram_manage_messages`, `business_management`.
3. In Meta Business Settings, create a **System User**, assign it the Page and Instagram account, and generate a token with those permissions. System user tokens don't expire, which is what you want for scheduled jobs.
4. Find the IDs: `GET https://graph.facebook.com/v23.0/me/accounts` gives the Page ID; `GET /{page-id}?fields=instagram_business_account` gives the Instagram user ID.

Reading DMs requires Meta's app review for the messaging permissions. Posting works before that for accounts that have a role on the app.

### 5. Configure and test

```
pip install -e .
cp config.example.yaml config.yaml    # fill in mailbox, site id, form senders, hours, session types, Meta IDs
cp .env.example .env                  # fill in secrets (never committed)
bw setup check
bw setup leads-list
bw --dry-run leads sync
```

For `website_form_senders` and `pixieset_senders`, open a recent notification and copy the sender address. Pixieset notifications must arrive in the business mailbox: set it as the notification email in Pixieset, or forward them there with an Outlook rule (then the sender will be whoever forwards them). If an inquiry form uses unusual question labels, add them to `FORM_LABELS` in `bw_photography/leads.py`.

### 6. Turn on the schedule

`.github/workflows/automations.yml` runs:

- **every 30 minutes:** `leads sync`, `social publish-due`
- **daily around 8am Eastern:** `schedule reminders`, `leads followups`, `email digest`

To enable it, commit your `config.yaml` (it holds no secrets) and add repository secrets under **Settings → Secrets and variables → Actions**: `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `META_PAGE_ACCESS_TOKEN`. You can run any command by hand from the **Actions** tab (dry run is on by default there).

Keep this repository private.

## Development

```
pip install -e '.[dev]'
pytest
```
