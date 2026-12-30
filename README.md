<div align="center">
  <h1>Finbyzreach 🚀</h1>
  <p><strong>AI-Powered Smart CRM Outreach, Enrichment, and Automated Follow-ups for Frappe</strong></p>
</div>

## 🌟 Overview

Developer references: [project architecture](docs/PROJECT_ARCHITECTURE.md) and [extending Reach Segment audiences](docs/how-to/extend-reach-segment-audiences.md).

**Finbyzreach** supercharges your Frappe CRM by automating the most tedious parts of sales: researching prospects and writing highly personalized follow-up emails. Built on top of [FinByz AI](https://github.com/finbyz/finbyzai), Finbyzreach acts as an autonomous Sales Development Representative (SDR) operating directly within your ERPNext / Frappe environment.

It intelligently detects stalled Opportunities, autonomously researches the target Company and Person using AI Agents (like Perplexity), analyzes past CRM activities, and drafts hyper-personalized outbound emails-all running seamlessly in the background.

## ✨ Key Features

- **🧠 Autonomous Prospect Research**: Automatically enriches `Lead`, `Customer`, and `Contact` records with missing data (Industry, Employee Count, Location, LinkedIn Profiles, and detailed company overviews) using dedicated Research AI Agents.
- **⏱️ Smart Stale-Opportunity Detection**: A daily scheduled job evaluates all open Opportunities. If no communication has occurred within a configured threshold (e.g., 5 days), it flags the record for follow-up.
- **✉️ Context-Aware Email Drafting**: Analyzes the prospect's background research alongside recent CRM activities (CRM Notes, past Emails) to generate incredibly contextual, human-like follow-up emails via the Email Agent.
- **⚡ Automated Outbound Queuing**: Emails are securely drafted as Frappe `Communication` records and queued for dispatch, supporting custom email accounts and signatures.
- **🔗 Deep FinByz AI Integration**: Leverages `finbyzai`'s `AgentService` to dynamically route research queries to the best LLMs available.

## ⚙️ How It Works (The Workflow)

1. **Trigger Evaluation**: At 4:00 PM daily, the `smart_followup` job scans for `Lead` or `Customer` records with open `Opportunity` documents lacking recent communication.
2. **Context Gathering & Enrichment**:
   - The **Person Research Agent** investigates the contact's background and LinkedIn profile.
   - The **Company Research Agent** investigates the company, updating the CRM record with missing firmographic data (Industry, Size, Website).
3. **Activity Compilation**: The system gathers the last 5 `CRM Note`s and `Communication`s to understand the exact context of the deal.
4. **Email Generation**: The **Email Agent** takes the prospect research and activity history, invoking the LLM to draft a highly personalized, context-aware email.
5. **Draft & Send**: The resulting email is attached to the target record and queued for the 10-minute outbound mail dispatcher.

## 🚀 Installation

### Prerequisites
Finbyzreach requires **FinByz AI** to function. Ensure `finbyzai` is installed on your bench first.

### Setup

```bash
cd $PATH_TO_YOUR_BENCH

# Fetch the application from the repository
bench get-app https://github.com/finbyz/finbyzreach.git --branch main

# Install the application on your target site
bench --site [your-site-name] install-app finbyzreach
```

## 🛠️ Configuration Guide

### 1. Configure the AI Agents
Ensure you have created the required agents in the **AI Agent** doctype (provided by `finbyzai`):
- `Company Research Agent` and `Person Research Agent`: optional, used only when web research is off or fails.
- `Email Drafting Agent`.

The web research runs on Frappe Flow. It needs a **Flow Model** with a working API key and `finbyzai_flow_run_as`
in the site config (a user with only the Flow User role).

### 2. AI Settings
All settings are on one page, **AI Settings**:
1. **Company & Research**: who we are and what we sell, web research on or off, and its model. The page says what is missing.
2. **Campaigns & Follow-up**: the sending account, the follow-up of open opportunities (off by default) and the follow-up of inactive customers.

## ⏱️ Scheduled Jobs

Finbyzreach relies on Frappe's scheduler to operate autonomously:
- `00 16 * * *` (Daily at 4:00 PM): Runs the `smart_followup.run_followup_job` to identify stale opportunities, conduct research, and draft emails.
- `*/10 * * * *` (Every 10 Minutes): Runs the `enqueue_outbound_emails` job to dispatch drafted communications.

*Ensure your bench scheduler is active (`bench enable-scheduler`).*

## 🤝 Contributing

We welcome contributions! Please ensure your code adheres to standard Frappe formatting and that any new AI agent integrations remain decoupled via the `AgentService` or a `FlowTask`.

## 📄 License

This project is licensed under the **MIT** License.
