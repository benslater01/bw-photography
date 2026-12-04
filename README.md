# BW Photography automations

Four managers for the business, run automatically on a schedule:

| Manager | What it does |
|---|---|
| **Leads** | Turns Pixieset inquiry emails (and any other website form emails), Instagram DMs and Facebook DMs into Outlook contacts in a **Leads** folder. Auto-replies, sends up to two follow-ups, and tracks each lead's status with a colored Outlook category. |
| **Email** | Sends templated emails from the business mailbox and a daily digest of unread mail. |
| **Scheduling** | Shows open slots from business hours and the Outlook calendar, books sessions (Outlook sends the invite), marks the lead Booked, and emails clients a reminder before their session. |
| **Social** | Publishes a queue of Instagram and Facebook posts (`posts/queue.yaml`) when they come due. Never double-posts. |

It works with Microsoft 365 Email Essentials from GoDaddy. It needs no admin access, app registration or SharePoint: you sign in once as the business mailbox, and everything lives in that mailbox.

## Working with leads in Outlook

- Open **People/Contacts → Leads** in Outlook (desktop, web or phone).
- Each lead's notes show the source, session type, date and their message. Write your own notes under the "Your notes" line and they're kept.
- Change a lead's status by changing its category: **Lead: New, Lead: Contacted, Lead: Followed Up, Lead: Booked, Lead: Lost**. Follow-ups stop once a lead is Booked or Lost.
- Contacts you add to the Leads folder by hand are treated as leads too.

## Setup

### 1. Add two things to GitHub (5 minutes)

1. Copy `config.example.yaml` to `config.yaml` and fill in your details (or ask Claude to). It holds no passwords.
2. In this repository on GitHub, go to **Settings → Secrets and variables → Actions → New repository secret**:
   - Name `TOKEN_KEY`, value: any long random password (25+ characters). It locks your saved sign-in. You never need to type it again.

### 2. Sign in to Microsoft (2 minutes)

1. On GitHub, open the **Actions** tab → **Sign in to Microsoft** → **Run workflow**.
2. Click the run that appears, then the **signin** job, then expand the **Sign in** step. It shows a web address and a code.
3. Open the address, enter the code, sign in with the **business email**, and accept.
4. The run turns green when it's done.
5. Run **Business automations** with the command `setup leads` and dry run **off**. This creates the Leads folder and status categories in Outlook.
6. Run it again with `setup check` to confirm everything connects.

The sign-in refreshes itself every run. If the automations stop for more than a week, or the business email's password changes, a run will fail and say so: just run **Sign in to Microsoft** again.

### 3. Connect Instagram and Facebook

1. Make sure Instagram is a **Business or Creator** account linked to the studio's **Facebook Page**.
2. At <https://developers.facebook.com> create an app (type *Business*) and add the permissions: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `pages_messaging`, `instagram_basic`, `instagram_content_publish`, `instagram_manage_messages`, `business_management`.
3. In Meta Business Settings, create a **System User**, assign it the Page and Instagram account, and generate a token with those permissions. System user tokens don't expire, which is what you want for scheduled jobs.
4. Find the IDs: `GET https://graph.facebook.com/v23.0/me/accounts` gives the Page ID; `GET /{page-id}?fields=instagram_business_account` gives the Instagram user ID.

Reading DMs requires Meta's app review for the messaging permissions. Posting works before that for accounts that have a role on the app.

Then add `META_PAGE_ACCESS_TOKEN` as a repository secret and the two IDs in `config.yaml`.

### What runs when

- **Every hour:** `leads sync`, `social publish-due`
- **Daily around 8am Eastern:** `schedule reminders`, `leads followups`, `email digest`

You can run any command by hand from **Actions → Business automations → Run workflow** (dry run is on by default there, so it only shows what it would do).

Keep this repository **private** (Settings → General → Danger Zone → Change visibility): run logs include lead names. Hourly runs fit within GitHub's free 2,000 minutes a month for private repositories.

## Commands

```
bw login                            # sign in (when running on your own computer)
bw setup check                      # verify mailbox, calendar, contacts and Meta access
bw setup leads                      # create the Leads folder and status categories (once)

bw leads sync                       # capture new inquiries, auto-reply
bw leads import-csv export.csv      # import a CSV of contacts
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

Add `--dry-run` before any command to only print what would be sent or changed.

Emails are plain text files in `templates/`. `$first_name`, `$session_type`, `$booking_link` and `$signature` are filled in automatically.

Pixieset inquiries are recognized by their sender (`pixieset_senders` in `config.yaml`). If you add questions to your inquiry form, add their labels to `FORM_LABELS` in `bw_photography/leads.py`.

## Development

```
pip install -e '.[dev]'
pytest
```
