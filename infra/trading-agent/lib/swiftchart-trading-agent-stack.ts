import * as path from "node:path";
import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as efs from "aws-cdk-lib/aws-efs";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as secretsmanager from "aws-cdk-lib/aws-secretsmanager";
import { Construct } from "constructs";

const RUNTIME_SECRET_NAME = "swiftchart/trading-agent/runtime";
const RUNTIME_SECRET_KEYS = [
  "TRADING_AGENT_TELEGRAM_BOT_TOKEN",
  "TRADING_AGENT_ALLOWED_USER_IDS",
  "TRADING_AGENT_ALLOWED_CHAT_IDS",
  "OANDA_API_KEY",
  "OANDA_ACCOUNT_ID",
  "OANDA_ENV",
  "OANDA_BASE_URL",
  "XAI_API_KEY",
  "XAI_API_BASE_URL",
  "TRADING_AGENT_GROK_MODEL",
  "TRADING_AGENT_GROK_TIMEOUT_SECONDS",
  "CMC_API_KEY",
] as const;

export class SwiftChartTradingAgentStack extends cdk.Stack {
  public constructor(scope: Construct, id: string, props: cdk.StackProps) {
    super(scope, id, props);

    const vpc = new ec2.Vpc(this, "Vpc", {
      maxAzs: 2,
      natGateways: 0,
      restrictDefaultSecurityGroup: true,
      subnetConfiguration: [
        {
          name: "Public",
          subnetType: ec2.SubnetType.PUBLIC,
          cidrMask: 24,
        },
      ],
    });

    const cluster = new ecs.Cluster(this, "Cluster", {
      vpc,
      containerInsightsV2: ecs.ContainerInsights.ENABLED,
    });

    const fileSystem = new efs.FileSystem(this, "StateFileSystem", {
      vpc,
      encrypted: true,
      lifecyclePolicy: efs.LifecyclePolicy.AFTER_14_DAYS,
      performanceMode: efs.PerformanceMode.GENERAL_PURPOSE,
      throughputMode: efs.ThroughputMode.BURSTING,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    const accessPoint = fileSystem.addAccessPoint("StateAccessPoint", {
      path: "/trading-agent",
      createAcl: { ownerUid: "10001", ownerGid: "10001", permissions: "0750" },
      posixUser: { uid: "10001", gid: "10001" },
    });

    const taskDefinition = new ecs.FargateTaskDefinition(this, "TaskDefinition", {
      cpu: 512,
      memoryLimitMiB: 1024,
      runtimePlatform: {
        cpuArchitecture: ecs.CpuArchitecture.ARM64,
        operatingSystemFamily: ecs.OperatingSystemFamily.LINUX,
      },
    });
    taskDefinition.addToTaskRolePolicy(
      new iam.PolicyStatement({
        actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
        resources: ["arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-pro-v1:0"],
      }),
    );

    taskDefinition.addVolume({
      name: "AgentState",
      efsVolumeConfiguration: {
        fileSystemId: fileSystem.fileSystemId,
        transitEncryption: "ENABLED",
        authorizationConfig: {
          accessPointId: accessPoint.accessPointId,
          iam: "ENABLED",
        },
      },
    });

    const runtimeSecret = secretsmanager.Secret.fromSecretNameV2(
      this,
      "RuntimeSecret",
      RUNTIME_SECRET_NAME,
    );
    const logGroup = new logs.LogGroup(this, "LogGroup", {
      logGroupName: "/ecs/swiftchart-trading-agent",
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    const container = taskDefinition.addContainer("TradingAgent", {
      image: ecs.ContainerImage.fromAsset(path.resolve(__dirname, "../../.."), {
        file: "Dockerfile.trading-agent",
        platform: cdk.aws_ecr_assets.Platform.LINUX_ARM64,
      }),
      logging: ecs.LogDrivers.awsLogs({
        logGroup,
        streamPrefix: "agent",
      }),
      stopTimeout: cdk.Duration.seconds(60),
      environment: {
        AWS_REGION: "us-east-1",
        AWS_DEFAULT_REGION: "us-east-1",
        ENVIRONMENT: "production",
        LIVE_TRADING_ENABLED: "false",
        EXECUTION_AUTOTRADE_ENABLED: "false",
        DATABASE_URL: "sqlite:////state/swiftchart.db",
        TRADING_AGENT_AWS_REGION: "us-east-1",
        TRADING_AGENT_BEDROCK_MODEL_ID: "amazon.nova-pro-v1:0",
        TRADING_AGENT_STATE_PATH: "/state/trading-agent.db",
        TRADING_AGENT_LOG_PATH: "/state/logs/trading-agent.log",
        TRADING_AGENT_HERMES_HOME: "/state/hermes",
        TRADING_AGENT_MAX_TOOL_ITERATIONS: "4",
        TRADING_AGENT_MAX_RESPONSE_TOKENS: "512",
        TRADING_AGENT_TOOL_TIMEOUT_SECONDS: "12",
        TRADING_AGENT_HERMES_TIMEOUT_SECONDS: "45",
        TRADING_AGENT_CACHE_TTL_SECONDS: "20",
        TRADING_AGENT_RELEVANT_HISTORY_MESSAGES: "8",
        TRADING_AGENT_ZONE_NEAR_PERCENT: "0.003",
      },
      secrets: Object.fromEntries(
        RUNTIME_SECRET_KEYS.map((key) => [key, ecs.Secret.fromSecretsManager(runtimeSecret, key)]),
      ),
    });
    container.addMountPoints({
      sourceVolume: "AgentState",
      containerPath: "/state",
      readOnly: false,
    });
    runtimeSecret.grantRead(taskDefinition.obtainExecutionRole());
    fileSystem.grantReadWrite(taskDefinition.taskRole);

    const taskSecurityGroup = new ec2.SecurityGroup(this, "TaskSecurityGroup", {
      vpc,
      allowAllOutbound: true,
      description: "Outbound-only security group for Telegram polling agent",
    });
    fileSystem.connections.allowDefaultPortFrom(taskSecurityGroup, "NFS from agent task");

    const service = new ecs.FargateService(this, "Service", {
      cluster,
      taskDefinition,
      desiredCount: 1,
      assignPublicIp: true,
      platformVersion: ecs.FargatePlatformVersion.VERSION1_4,
      securityGroups: [taskSecurityGroup],
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      circuitBreaker: { rollback: true },
      minHealthyPercent: 0,
      maxHealthyPercent: 100,
    });

    new cdk.CfnOutput(this, "ClusterName", { value: cluster.clusterName });
    new cdk.CfnOutput(this, "ServiceName", { value: service.serviceName });
    new cdk.CfnOutput(this, "LogGroupName", { value: logGroup.logGroupName });
    new cdk.CfnOutput(this, "RuntimeSecretName", { value: RUNTIME_SECRET_NAME });
  }
}
