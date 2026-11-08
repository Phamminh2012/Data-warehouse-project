"""Telegram alert for failed Airflow tasks. Silent no-op when the bot is not configured."""
import os
import re

import requests


def telegram_on_failure(context: dict) -> None:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    ti = context["task_instance"]
    error = re.sub(r"(api_?key=)[^&\s'\"]+", r"\1***", str(context.get("exception")), flags=re.I)  # defence in depth
    text = (f"Pipeline failed\nDAG: {ti.dag_id}\nTask: {ti.task_id}\nRun: {context['run_id']}\n"
            f"Error: {error[:500]}")
    try:  # an alert failure must never mask the original task error
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text}, timeout=10)
    except requests.RequestException:
        pass
