#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { SwiftChartTradingAgentStack } from "../lib/swiftchart-trading-agent-stack.js";

const app = new cdk.App();
const account = process.env.CDK_DEFAULT_ACCOUNT;
const region = process.env.CDK_DEFAULT_REGION ?? "us-east-1";

if (!account) {
  throw new Error("CDK_DEFAULT_ACCOUNT is required");
}
if (region !== "us-east-1") {
  throw new Error(`SwiftChart trading agent must deploy in us-east-1, received ${region}`);
}

new SwiftChartTradingAgentStack(app, "SwiftChartTradingAgent", {
  env: { account, region },
  description: "Read-only SwiftChart Telegram trading agent on ECS Fargate",
  terminationProtection: true,
});
