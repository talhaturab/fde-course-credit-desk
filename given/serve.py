"""Starts the web server. The Dockerfile runs this: python -m given.serve

The port comes from APP_PORT, so the same image listens on 8080 on a laptop and
on AgentCore Runtime, and on 8088 on Foundry Agent Service.
"""
import os

import uvicorn


def fetch_secrets() -> None:
    """Friday: on AWS the class key and the database's address with its password lie in Secrets Manager, as one JSON object
    under the name SECRET_ID. They are read here, at the start, with the rights of the runtime's own role. Nobody puts them
    into the image or into the runtime's settings. On Azure the platform fills the settings itself; on a laptop SECRET_ID is empty."""
    name = os.environ.get("SECRET_ID")
    if not name:
        return
    import json

    import boto3
    values = json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=name)["SecretString"])
    os.environ.update({k: str(v) for k, v in values.items() if k in ("OPENROUTER_API_KEY", "DATABASE_URL")})


if __name__ == "__main__":
    fetch_secrets()
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",  # every network interface, not only localhost: a container needs this
        port=int(os.environ.get("APP_PORT", "8080")),
        reload=os.environ.get("DEV") == "1",
    )
