"""Webhook hosting is retired. Each SwiftChart bot has one polling process."""
raise RuntimeError("Webhook mode is disabled. Stop the old webhook host and run python -m bot.main in polling mode.")
