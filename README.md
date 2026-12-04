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

### 1. Create the app in Microsoft (about 10 minutes)

Use an **admin account for the business Microsoft 365**, in a private/incognito browser window so you aren't signed in as anyone else.

1. Go to <https://entra.microsoft.com> and sign in.
2. In the left menu: **Entra ID → App registrations → + New registration**.
3. Name: `BW Automations`. Leave everything else as is. Click **Register**.
4. On the page that opens, copy these two into a note:
   - **Application (client) ID**
   - **Directory (tenant) ID**
5. Left menu: **Certificates & secrets → + New client secret**. Description `automations`, expiry **24 months**, click **Add**.
6. Copy the **Value** column right away (it's hidden once you leave the page). This is a password: keep it private.
7. Left menu: **API permissions → + Add a permission → Microsoft Graph → Application permissions**. Search for and tick each of these, then click **Add permissions**:
   - `Mail.ReadWrite`
   - `Mail.Send`
   - `Calendars.ReadWrite`
   - `Sites.ReadWrite.All`
8. Click **Grant admin consent for (your business)** and confirm. Each permission should show a green tick.

Put a reminder in your calendar to make a new secret before it expires.

### 2. Limit it to the business mailbox (only if others have mailboxes)

As set up above, the app could read any mailbox in your Microsoft 365. If the business mailbox is the only one, skip this step. If other people have mailboxes, ask whoever manages your Microsoft 365 to run the commands below (Exchange Online PowerShell), or ask Claude to walk you through it.

```powershell
Connect-ExchangeOnline
New-ServicePrincipal -AppId <client-id> -ObjectId <enterprise-app-object-id> -DisplayName "BW Automations"
New-ManagementScope -Name "BW Mailbox" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'hello@yourdomain.com'"
"Application Mail.ReadWrite","Application Mail.Send","Application Calendars.ReadWrite" | % {
  New-ManagementRoleAssignment -App <client-id> -Role $_ -CustomResourceScope "BW Mailbox"
}
```

Then remove `Mail.ReadWrite`, `Mail.Send` and `Calendars.ReadWrite` from the app's API permissions in Entra. The object ID is under **Enterprise applications → BW Automations**.

### 3. Pick the SharePoint site (about 5 minutes)

This is where the leads list will live.

1. Go to <https://www.office.com>, open **SharePoint**, and open the business site (or click **+ Create site → Team site**, name it `Studio`).
2. Copy the address from your browser, up to the site name. For example: `https://yourbusiness.sharepoint.com/sites/Studio`
3. Put it in `config.yaml` as `sharepoint_site`.

`Sites.ReadWrite.All` lets the app use every SharePoint site in your business. For tighter control, use `Sites.Selected` instead and grant the one site through Graph Explorer (`POST /sites/{site-id}/permissions` with `roles: ["write"]` for the app).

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
