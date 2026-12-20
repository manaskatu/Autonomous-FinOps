# Autonomous-FinOps

Autonomous FinOps Agent: cloud cost and AI (GenAI) FinOps on Amazon Bedrock AgentCore and Amazon Nova.

- **[finops-agent/](finops-agent/)** - the full solution: CloudFormation template, Lambda and AgentCore code, static site, deploy / teardown / package scripts, validation scripts and diagrams.
  - Start with [finops-agent/README.md](finops-agent/README.md) and [finops-agent/DEPLOYMENT.md](finops-agent/DEPLOYMENT.md).
  - Deploy into any AWS account: `python scripts/deploy.py --domain finops.example.com --admin-email you@example.com` (run inside `finops-agent/`).
- **Autonomous FinOps Agent Design.docx** - the design the solution implements.

No account ids, domains or e-mail addresses are stored in the code; they come from your AWS credentials and deploy options.