"""The credit desk's web service. This file is yours: add your routes at the bottom."""
from fastapi import FastAPI

from given import desk, platform

app = FastAPI(title="Credit desk", lifespan=platform.lifespan)
app.include_router(platform.router)  # GET /ping, GET /readiness, POST /invocations
app.include_router(desk.router)      # GET /desk, the reviewer's screen

# Your routes go below this line.
