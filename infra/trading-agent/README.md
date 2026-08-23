# SwiftChart Trading Agent AWS deployment

This stack deploys only the separate, read-only Telegram trading agent. It does not deploy or modify the existing Telegram alert bot.

Resources are limited to `us-east-1`: an outbound-only VPC, one ECS Fargate task, CDK-managed ECR image assets, an encrypted EFS volume for agent/session state, Secrets Manager integration, least-privilege Bedrock permissions, and CloudWatch logs.

The runtime secret is named `swiftchart/trading-agent/runtime`. Values are synchronized from the ignored local `.env` files before deployment. Never commit those files.

Commands:

```bash
cd infra/trading-agent
../../trading_agent_bot/.venv/bin/python ../../scripts/sync_trading_agent_secret.py
npm ci
CDK_DEFAULT_ACCOUNT=123677443213 CDK_DEFAULT_REGION=us-east-1 AWS_PROFILE=swiftchart-agent npx cdk synth --strict
CDK_DEFAULT_ACCOUNT=123677443213 CDK_DEFAULT_REGION=us-east-1 AWS_PROFILE=swiftchart-agent npx cdk diff
CDK_DEFAULT_ACCOUNT=123677443213 CDK_DEFAULT_REGION=us-east-1 AWS_PROFILE=swiftchart-agent npx cdk deploy --require-approval never
```
