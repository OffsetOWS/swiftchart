# SwiftChart Telegram Trading Agent — Phase 1

This is a separate Telegram polling service. It does not import `bot.main`, start the existing alert loops, use the existing bot token, or write the existing bot state file.

Runtime flow:

`Telegram trading-agent bot -> SwiftChart backend services -> Hermes AIAgent -> AWS Bedrock`

For current news, X, or breaking-market requests, a bounded Grok Responses API call with X Search and Web Search enriches the prompt before Hermes/Bedrock runs. Grok failures do not replace Bedrock and do not stop the turn.

Create a dedicated Python 3.11-3.13 environment, install `requirements.txt`, copy
`trading_agent_bot/.env.example` to `trading_agent_bot/.env`, fill the credentials,
and validate everything with:

```bash
trading_agent_bot/.venv/bin/python -m trading_agent_bot.check_setup
```

When every check passes, run:

```bash
python -m trading_agent_bot.main
```

AWS authentication uses boto3's standard credentials chain. On AWS, prefer an instance/task role limited to Bedrock model invocation. No OpenRouter configuration is used.
