# FinByz Reach

AI follow-ups, email campaigns, audience segments and subscription consent for ERPNext. FinByz Reach is an engine
that installs on top of [FinByzAI](https://github.com/finbyz/finbyzai), the FinByz AI hub for Frappe, and uses its
AI agents for research and writing.

Publisher: FinByz Tech Pvt Ltd, Ahmedabad, India (https://finbyz.tech). License: GNU GPL v3.

## What it does

### AI follow-ups for Leads and Customers
- **Lead Followup Setting** turns on a daily job (16:00, site time) that finds Leads and Customers with an open
  Opportunity and no recent communication (you set the number of days).
- For each record it runs a **Company Research** and a **Person Research** agent, fills missing company details on the
  record (industry, size, website, LinkedIn) and reads the last notes and emails on the deal.
- The **Followup Email Drafting** agent writes a short follow-up in the record's language. The email is saved as an
  **Outbound Email** and is not sent at once: a job every 10 minutes sends the due ones, so a person can edit, approve
  or cancel first.
- Follow-up drafts for inactive customers are kept in **Inactive Customer Draft** for review.

### Email campaigns
- **Email Campaign Studio**: one page to choose the audience, the email, the sending mailbox, sender name, Reply-To,
  language and sending time, send a test, then schedule, pause, resume or cancel.
- **A/B tests** with two to four versions (subject, content or both). A test share of the audience gets the versions;
  after the test time the version with the better open or click rate goes to the rest.
- **Email campaign report**: sends, deliveries, opens, clicks, bounces and unsubscribes, campaign health and a
  send-time view.
- Every marketing email carries its own unsubscribe and preference links, a view-in-browser page and open tracking.

### Email template builder
- A drag-and-drop email builder (React, served by the app) with sections, shared components, themes, folders,
  revisions, master templates and language versions.
- **AI in the builder**: describe an email and the agents draft it; a row copilot rewrites one section; images can be
  generated through the FinByzAI `email_image` function.

### Audience segments
- **Reach Segment**: saved audiences built from conditions on Leads, Contacts and Customers, with folders, manual
  exclusions, archived segments, member history, size samples and snapshots taken at send time.
- Segments stay current as records and subscription preferences change.

### Subscriptions and consent
- **Subscription topics** with translations, a public sign-up page, double opt-in confirmation, a preference center and
  an unsubscribe page, all in the subscriber's language.
- A consent log of every subscribe, confirm and unsubscribe, with its source.
- **Import opt-ins** from a file, with an import log.
- Hard bounces and complaints go to a suppression list; repeated soft bounces are tracked.

### Mailgun (optional)
- One or more Mailgun accounts, each with its own signed webhook. Delivery, open, click, bounce and complaint events
  update the email status and the campaign numbers.

## Requirements
- Frappe Framework 16 and ERPNext 16
- FinByzAI (`finbyzai`), installed first, with an LLM provider set up in it
- A working outgoing email account (or Mailgun for delivery events)
- The scheduler on (`bench enable-scheduler`)

## Install

```bash
cd frappe-bench
bench get-app https://github.com/finbyz/finbyzai.git --branch version-16
bench get-app https://github.com/finbyz/finbyzreach.git --branch version-16
bench --site your-site install-app finbyzai
bench --site your-site install-app finbyzreach
```

On install the app creates the research and email-drafting AI agents, the email roles, segment folders and the
consent policy. The research agents come with a generic prompt: open each **AI Agent** and describe your own products,
buyers and buying signals in the "Our offering" section.

## Set up
1. In FinByzAI, set up an LLM provider (the research agents need a model with web search).
2. Open **Lead Followup Setting**: turn it on, set the days without activity, pick the email account and the agents.
3. For campaigns, create subscription topics, build a segment, then open **Email Campaign Studio**.
4. For Mailgun, add the account in **Mailgun Settings** and copy the webhook URL into Mailgun.

## Scheduled jobs
| When | Job |
|---|---|
| Every scheduler tick | send due campaign batches, sync email status, campaign metrics, segment changes, A/B decisions |
| Every 10 minutes | send due follow-up emails |
| Daily 16:00 | find stale Opportunities and draft follow-ups |
| Daily | refresh time-based segments, sample segment sizes, expire unconfirmed sign-ups, clean Mailgun receipts |

## Developer notes
See [docs/PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md) and
[docs/how-to/extend-reach-segment-audiences.md](docs/how-to/extend-reach-segment-audiences.md).
Python tests: `bench --site test-site run-tests --app finbyzreach`. Desk JS tests: `yarn test:desk`.

## Support
https://finbyz.tech/contact

## License
GNU General Public License v3.0. See [LICENSE](LICENSE).
