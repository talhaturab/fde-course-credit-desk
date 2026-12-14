"""Starts the web server. The Dockerfile runs this: python -m given.serve

The port comes from APP_PORT, so the same image listens on 8080 on a laptop and
on AgentCore Runtime, and on 8088 on Foundry Agent Service.
"""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",  # every network interface, not only localhost: a container needs this
        port=int(os.environ.get("APP_PORT", "8080")),
        reload=os.environ.get("DEV") == "1",
    )
