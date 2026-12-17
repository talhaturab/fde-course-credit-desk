# The image the credit desk runs in. The same Dockerfile serves a laptop,
# AgentCore Runtime and Foundry Agent Service; each gets a build for its chip.
FROM python:3.12-slim

# Python prints at once, and writes no .pyc files into the folder you edit.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /srv

# The packages first: this layer is rebuilt only when requirements.txt changes.
COPY requirements.txt .
# Friday: a cloud build may add packages, for example --build-arg EXTRA_PACKAGES=boto3==1.45.3. Empty on a laptop.
ARG EXTRA_PACKAGES=""
RUN pip install --no-cache-dir -r requirements.txt $EXTRA_PACKAGES

# Then the code.
COPY . .

# The port is read from APP_PORT when the server starts (given/serve.py).
# 8080 is AgentCore Runtime's port; Foundry's agent definition sets APP_PORT=8088.
EXPOSE 8080

# A list, not a string: the server is then process 1 and receives the stop signal.
CMD ["python", "-m", "given.serve"]
