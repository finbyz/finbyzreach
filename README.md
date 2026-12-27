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
- **✉️ Context-Aware Email Drafting**: Analyzes the prospect's background research alongside recent CRM activities (CRM Notes, past Emails) to generate incredibly contextual, human-like follow-up emails via the Email Agent.
- **⚡ Automated Outbound Queuing**: Emails are securely drafted as Frappe `Communication` records and queued for dispatch, supporting custom email accounts and signatures.
- **🔗 Deep FinByz AI Integration**: Leverages `finbyzai`'s `AgentService` to dynamically route research queries to the best LLMs available.

## ⚙️ How It Works (The Workflow)

> The daily 4 PM lead follow-up was removed on 26 Dec 2026. Nothing sends follow-ups to Leads automatically.

1. **Research**: the Research button on a Lead, Customer or Contact fills in company or person details.
2. **Campaigns and segments**: emails to a segment go out through Email Campaign Studio, with consent checked at send time.
3. **Outreach**: a Contact added to an AI Email Campaign gets drafted emails, sent by the 10-minute job unless the address opted out.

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
- `Person Research Agent` (Recommended LLM: Perplexity or GPT-4o with Search tools).
- `Company Research Agent`.
- `Email Drafting Agent`.

### 2. Followup Settings
Navigate to **Lead Followup Setting** (or Followup Settings) in Frappe Desk:
Map your configured AI Agents, such as the Person Research Agent.

## ⏱️ Scheduled Jobs

Finbyzreach relies on Frappe's scheduler to operate autonomously:
- `*/10 * * * *` (Every 10 Minutes): Runs the `enqueue_outbound_emails` job to dispatch drafted communications.

*Ensure your bench scheduler is active (`bench enable-scheduler`).*

## 🤝 Contributing

We welcome contributions! Please ensure your code adheres to standard Frappe formatting and that any new AI agent integrations remain decoupled via the `AgentService`.

## 📄 License

This project is licensed under the **MIT** License.
