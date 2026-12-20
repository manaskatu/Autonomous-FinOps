# Autonomous FinOps Agent

Cloud cost and AI (GenAI) FinOps on Amazon Bedrock AgentCore and Amazon Nova. One CloudFormation stack, no containers, no account-specific values:
you supply a domain, a Route 53 zone and an admin email, and the same solution is built in any AWS account.

See **DEPLOYMENT.md** for the step-by-step guide. Quick start:

```
pip install boto3
aws sts get-caller-identity                      # confirm you are in the right account
python scripts/deploy.py --domain finops.example.com --admin-email you@example.com
```

## What you get
- Chat page ("Ask the agent"): a Supervisor plus seven specialist agents (Amazon Nova Lite and Pro) that read the account through AgentCore Gateway.
- Dashboard, scored recommendations (L1 recommend only, L2 one-click approval, L3 autonomous), AI spend, activity trail, guardrails and a "How it works" page.
- A separate executor Lambda that is the only identity able to change resources (tag finops-managed=true, never env=prod).
- Tagging Agent that drafts an evidence-based tag plan for approval.
- Self sign-up with email confirmation, an `admins` group for write actions, and a login-history table.

## Layout
```
infra/template.yaml          CloudFormation stack (all resources)
scripts/deploy.py            build zips, upload, deploy stack, publish site
scripts/teardown.py          remove everything this project created
scripts/tests/               validation scripts (permissions, API, UI)
backend/app/                 Lambda code (API, worker, tools, executor, scheduler, login audit)
agent/                       AgentCore Runtime code (supervisor, specialists, Gateway client, Memory)
frontend/                    static site (no build step)
docs/diagrams.py, docs/img/  architecture and flow diagrams
deploy.config.example.json   copy to deploy.config.json to avoid typing options
```

## Parameters (nothing else is hard-coded)
| Option / parameter | Meaning |
|---|---|
| `--domain` / DomainName | Site host name inside your hosted zone |
| `--admin-email` / AdminEmail | First administrator; gets the temporary password |
| `--hosted-zone-id` / HostedZoneId | Optional; found automatically from the domain |
| `--app-name` / AppName, AppId | Prefix for all named resources (lets you run two copies side by side) |
| InferencePrefix | Nova inference profile prefix (us, eu, apac); derived from the region |
| `--daily-chat-limit` | Questions per user per day (default 100) |

Account id, region names inside ARNs, bucket names and the Cognito domain are all derived from the credentials and the stack.
The only fixed values are AWS-defined constants: the CloudFront hosted zone id used for Route 53 aliases, the single global endpoint of Cost Explorer
(us-east-1) and the tag keys that are part of the product (`finops-managed`, `finops-delete-after`, `finops-snapshot`, `finops-pre-delete`).

## Constraints
- Stack region must be **us-east-1** (the CloudFront certificate is created in the stack region). `deploy.py` checks this.
- Amazon Nova Lite and Pro must be available to the account in Bedrock.
- Python 3.13 and pip on the workstation (zips are built for Linux arm64 without Docker).
