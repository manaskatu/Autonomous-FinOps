# Deployment guide

This guide builds the Autonomous FinOps Agent in a new AWS account from the build zip. Replace the example values with your own.

## 1. Prerequisites
| Need | Check |
|---|---|
| AWS credentials for the target account with rights to create IAM roles, Lambda, DynamoDB, Cognito, API Gateway, CloudFront, ACM, Route 53 records, S3, SNS, EventBridge and Bedrock AgentCore resources (an administrator role is simplest) | `aws sts get-caller-identity` shows the right account |
| A **public Route 53 hosted zone** for your domain (the site name must be inside it) | `aws route53 list-hosted-zones` |
| Region **us-east-1** | `aws configure get region` or set `AWS_DEFAULT_REGION=us-east-1` |
| Amazon Nova Lite and Pro usable in Bedrock | `aws bedrock-runtime converse --model-id us.amazon.nova-lite-v1:0 --messages '[{"role":"user","content":[{"text":"hi"}]}]' --inference-config '{"maxTokens":10}'` |
| Python 3.13 and pip, AWS CLI v2 | `python --version`, `aws --version` |
| Cost Explorer enabled (default once the account has billing data); Compute Optimizer opt-in is optional and free | |

## 2. Deploy
```
unzip finops-agent-<version>.zip && cd finops-agent-<version>
pip install boto3
python scripts/deploy.py --domain finops.example.com --admin-email you@example.com
```
Optional: `--app-name`, `--hosted-zone-id`, `--profile`, `--daily-chat-limit` (see `python scripts/deploy.py --help`), or copy `deploy.config.example.json` to `deploy.config.json`.

The script: builds `backend.zip` and `agent.zip` for Linux arm64 / Python 3.13 (no Docker), creates the bucket `<app-name>-artifacts-<account-id>`, uploads the zips, runs `aws cloudformation deploy` (stack name = app name), publishes the site and invalidates CloudFront.
First deployment takes 10 to 15 minutes (certificate validation and CloudFront). Later deployments take 1 to 3 minutes.

Re-publish only the site: `python scripts/deploy.py frontend`. Update code or the template: `python scripts/deploy.py infra`. Settings of the last run are remembered in `build/deploy.settings.json`.

## 3. First sign-in and checks
1. Open the confirmation email from Amazon SNS sent to the admin address and confirm the subscription (needed for action notices).
2. Cognito emails a temporary password to the admin address. Open `https://<your domain>`, choose **Sign in**, set a new password. The badge in the left panel shows **Admin**.
3. Guardrails & settings: review autonomy mode, daily cap, grace days and required tags.
4. Overview > **Scan now**. After 1 to 3 minutes review Recommendations.
5. Anyone can use **Create account** (email confirmation). New users are **Viewers**; make someone an admin with
   `aws cognito-idp admin-add-user-to-group --user-pool-id <UserPoolId> --username <email> --group-name admins` (UserPoolId is in `build/outputs.json`).

## 4. Validate (optional)
```
python scripts/tests/create_test_users.py        # throwaway viewer + admin
python scripts/tests/check_api_endpoints.py      # all endpoints, CORS
python scripts/tests/check_permissions.py        # viewer must get 403 on every change
pip install playwright && python scripts/tests/check_ui.py
python scripts/tests/create_test_users.py --delete
```

## 5. Daily schedule
The EventBridge rule `<app-name>-daily` is created **DISABLED**; admins scan with the Scan now button. To enable the 06:00 UTC daily scan:
`aws events enable-rule --name <app-name>-daily` (or set `State: ENABLED` in `infra/template.yaml` and redeploy).

## 6. Running a second copy in the same account
Use a different `--app-name` (for example `finops-dev`) and `--domain`. All names derive from the app name, so nothing collides.

## 7. Tear down
```
python scripts/teardown.py                       # asks you to type the stack name
```
It empties the site bucket, deletes the stack (15 to 25 minutes), deletes the artifact bucket and the AgentCore log groups.
Before deleting, export audit data if you need it (`aws dynamodb export-table-to-point-in-time`, PITR is on).
Deleting the stack does not undo what the agent already did: restore deleted volumes from snapshots tagged `finops-pre-delete`, and remove tags added by approved tag plans if you want.
Check for leftovers:
```
aws lambda list-functions --query "Functions[?starts_with(FunctionName,'<app-name>')].FunctionName"
aws dynamodb list-tables --query "TableNames[?starts_with(@,'<app-name>')]"
aws s3 ls | grep <app-name>
aws route53 list-resource-record-sets --hosted-zone-id <zone> --query "ResourceRecordSets[?contains(Name,'<your domain>')]"
```

## 8. Estimated monthly cost (list prices, estimates)
About 13 USD at light use (3 users, 150 questions, 8 scans), about 60 USD at medium use, about 255 USD at heavy use.
About 85 percent is AWS Cost Explorer API requests (0.01 USD each); Nova tokens, AgentCore and Lambda are small. Raise the cache times in
`backend/app/api.py` (1800 and 3600 seconds) to cut the Cost Explorer share. Per chat question about 0.04 USD, per scan about 0.18 USD.

## 9. Troubleshooting
| Symptom | Cause and fix |
|---|---|
| `deploy.py`: "No public Route 53 hosted zone found" | Create the zone or pass `--hosted-zone-id` |
| Stack update fails: AgentCore runtime "process exited unexpectedly" | Python error in `agent/`; run `python -m compileall agent` |
| Certificate stays pending | The domain is not in the hosted zone, or the zone is not delegated from the registrar |
| Sign-in loops back to the login page | The domain you open must equal `--domain` (callback URL) |
| Pages show 'Failed to fetch' or 'Cannot reach the service' | The browser calls the API on the site's own domain (CloudFront sends `/api/*` to API Gateway), so `config.json` must have `apiUrl` set to an empty string. Re-run `deploy.py frontend`. If it persists, the user's network is blocking the site or Cognito domain |
| Model access denied | Enable Amazon Nova Lite and Pro in Bedrock model access for the region |

## 10. What is not hard-coded
No account ids, domain names, e-mail addresses, hosted zone ids, bucket names or user pool ids appear in the code. They come from your credentials,
command-line options and CloudFormation outputs. `scripts/package.py` fails if it finds any when building the zip.
