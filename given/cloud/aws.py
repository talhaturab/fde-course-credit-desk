"""Your desk on Amazon Bedrock AgentCore Runtime, in your own AWS account. THE COURSE HAS NOT RUN THIS.

    python given/cloud/aws.py up            prints every command, and runs none
    python given/cloud/aws.py up --run      runs them: about 15 to 25 minutes, most of it waiting
    python given/cloud/aws.py call --run    asks the deployed desk to assess APP-0009
    python given/cloud/aws.py down --run    deletes everything, lists what is left, and fails when something is

Written from AWS's documentation on 18 December 2026. The names of the operations and their fields were checked against
boto3 1.45.3, without an account. You need: Docker, version 2 of the AWS CLI, signed in as a user who may make roles (aws sts get-caller-identity).
"""
import json
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from given.cloud.common import settings, start  # noqa: E402

REGION, NAME = "eu-west-1", "credit-desk"
RUNTIME, ROLE, SECRET, TAG = "credit_desk", f"{NAME}-runtime", f"{NAME}/settings", "friday"
AWS = ("aws", "--region", REGION, "--output", "text")
LOGS = f"/aws/bedrock-agentcore/runtimes/{RUNTIME}"


def account(c) -> str:
    return c.do("Which account is this?", *AWS, "sts", "get-caller-identity", "--query", "Account") or "ACCOUNT"


def runtime_id(c) -> str:
    return c.do("Find the runtime", *AWS, "bedrock-agentcore-control", "list-agent-runtimes", "--query",
                f"agentRuntimes[?agentRuntimeName=='{RUNTIME}'].agentRuntimeId | [0]", ok_to_fail=True).replace("None", "") or ("" if c.run else "RUNTIME_ID")


def up(c) -> None:
    me = account(c)
    registry, image = f"{me}.dkr.ecr.{REGION}.amazonaws.com", f"{me}.dkr.ecr.{REGION}.amazonaws.com/{NAME}:{TAG}"
    if c.run and input(f"   Make these things in account {me}, {REGION}? Type yes: ").strip() != "yes":
        sys.exit("Nothing was made.")
    c.say("The image")
    c.do("A place for images", *AWS, "ecr", "create-repository", "--repository-name", NAME)
    word = c.do("A short-lived password for that place", *AWS, "ecr", "get-login-password")
    c.do("Sign Docker in to it (the password goes in by pipe, not on the command line)", "docker", "login", "--username", "AWS", "--password-stdin", registry, stdin=word)
    c.do("Build for the cloud's chip, and push", "docker", "buildx", "build", "--platform", "linux/amd64", "--build-arg", "EXTRA_PACKAGES=boto3==1.45.3", "-t", image, "--push", ".")

    c.say("The run state: a Postgres outside the runtime")
    vpc = c.do("Your default network", *AWS, "ec2", "describe-vpcs", "--filters", "Name=is-default,Values=true", "--query", "Vpcs[0].VpcId") or "VPC_ID"
    group = c.do("A firewall for the database", *AWS, "ec2", "create-security-group", "--group-name", f"{NAME}-db", "--description", "credit desk, one evening", "--vpc-id", vpc, "--query", "GroupId") or "SG_ID"
    c.do("Open it to the internet, because we do not know the runtime's address. For an evening with made-up data. At a client: a private network", *AWS,
         "ec2", "authorize-security-group-ingress", "--group-id", group, "--protocol", "tcp", "--port", "5432", "--cidr", "0.0.0.0/0")
    password = secrets.token_urlsafe(32)
    c.do("The database itself: the smallest, encrypted, no backups, with a long random password", *AWS, "rds", "create-db-instance", flag="--cli-input-json file://", secret={
        "DBInstanceIdentifier": NAME, "DBInstanceClass": "db.t4g.micro", "Engine": "postgres", "AllocatedStorage": 20, "DBName": "desk", "MasterUsername": "desk",
        "MasterUserPassword": password, "PubliclyAccessible": True, "StorageEncrypted": True, "BackupRetentionPeriod": 0, "VpcSecurityGroupIds": [group]})
    c.do("Wait for it: some ten minutes", *AWS, "rds", "wait", "db-instance-available", "--db-instance-identifier", NAME)
    host = c.do("Its address", *AWS, "rds", "describe-db-instances", "--db-instance-identifier", NAME, "--query", "DBInstances[0].Endpoint.Address") or "HOST"

    c.say("The two secrets: the class key, and the database's address with its password")
    arn = c.do("Into Secrets Manager", *AWS, "secretsmanager", "create-secret", "--name", SECRET, "--query", "ARN", flag="--secret-string file://", secret={
        "OPENROUTER_API_KEY": settings().get("OPENROUTER_API_KEY", ""), "DATABASE_URL": f"postgresql://desk:{password}@{host}:5432/desk?sslmode=require"}) or "SECRET_ARN"

    c.say("What the runtime may do: pull this image, read this secret, write its own logs. Nothing else")
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                     "Condition": {"StringEquals": {"aws:SourceAccount": me}}}]}
    may = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], "Resource": f"arn:aws:ecr:{REGION}:{me}:repository/{NAME}"},
        {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": arn},
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"], "Resource": f"arn:aws:logs:{REGION}:{me}:log-group:/aws/bedrock-agentcore/runtimes/*"}]}
    role = c.do("A role that only AgentCore can take", *AWS, "iam", "create-role", "--role-name", ROLE, "--assume-role-policy-document", json.dumps(trust), "--query", "Role.Arn") or "ROLE_ARN"
    c.do("Its four permissions", *AWS, "iam", "put-role-policy", "--role-name", ROLE, "--policy-name", "desk", "--policy-document", json.dumps(may))

    c.say("The runtime")
    artifact = json.dumps({"containerConfiguration": {"containerUri": image}})
    c.do("Create it. Nobody outside your account can call it: every call must be signed with AWS credentials", *AWS, "bedrock-agentcore-control", "create-agent-runtime",
         "--agent-runtime-name", RUNTIME, "--agent-runtime-artifact", artifact, "--role-arn", role, "--network-configuration", '{"networkMode":"PUBLIC"}',
         "--platform-version", "V2", "--cpu-configurations", '[{"architecture":"X86_64"}]', "--lifecycle-configuration", '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}',
         "--environment-variables", json.dumps({"SECRET_ID": SECRET, "AWS_DEFAULT_REGION": REGION, "MODEL_FALLBACK": settings().get("MODEL_FALLBACK", ""), "MAX_STEPS": "20"}))
    rid = runtime_id(c)
    status = (*AWS, "bedrock-agentcore-control", "get-agent-runtime", "--agent-runtime-id", rid, "--query", "status")
    c.wait("the runtime is READY (it starts the container once and keeps a picture of it)", lambda: c.do("Ready?", *status) == "READY")
    c.do("Since 30 June 2026 a runtime can be called only with version 2 of its metadata service. Creating one has no field for it, so it is switched on afterwards", *AWS,
         "bedrock-agentcore-control", "update-agent-runtime", "--agent-runtime-id", rid, "--agent-runtime-artifact", artifact, "--role-arn", role, "--network-configuration", '{"networkMode":"PUBLIC"}',
         "--platform-version", "V2", "--cpu-configurations", '[{"architecture":"X86_64"}]', "--metadata-configuration", '{"requireMMDSV2":true}', "--lifecycle-configuration", '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}',
         "--environment-variables", json.dumps({"SECRET_ID": SECRET, "AWS_DEFAULT_REGION": REGION, "MODEL_FALLBACK": settings().get("MODEL_FALLBACK", ""), "MAX_STEPS": "20"}))
    c.wait("READY again", lambda: c.do("Ready?", *status) == "READY")
    print("\nAWS up: done. It costs money until you run: python given/cloud/aws.py down --run" if c.run else "\nAWS up: printed only, nothing was made")


def call(c) -> None:
    me, rid = account(c), runtime_id(c)
    c.do("One folder, through AWS's door. The answer is written to aws-answer.json", *AWS, "bedrock-agentcore", "invoke-agent-runtime", "--agent-runtime-arn", f"arn:aws:bedrock-agentcore:{REGION}:{me}:runtime/{rid}",
         "--runtime-session-id", "credit-desk-friday-" + secrets.token_hex(12), "--content-type", "application/json", "--cli-binary-format", "raw-in-base64-out",
         "--payload", '{"action":"assess","application_id":"APP-0009"}', "aws-answer.json")


def down(c) -> None:
    me, rid = account(c), runtime_id(c)
    if c.run and input(f"   Delete the credit desk in account {me}, {REGION}? This cannot be undone. Type delete: ").strip() != "delete":
        sys.exit("Nothing was deleted.")
    quiet = {"ok_to_fail": True}
    if rid:
        c.do("The runtime", *AWS, "bedrock-agentcore-control", "delete-agent-runtime", "--agent-runtime-id", rid, **quiet)
    c.do("The database, with no last copy", *AWS, "rds", "delete-db-instance", "--db-instance-identifier", NAME, "--skip-final-snapshot", "--delete-automated-backups", **quiet)
    c.do("The secret, at once", *AWS, "secretsmanager", "delete-secret", "--secret-id", SECRET, "--force-delete-without-recovery", **quiet)
    c.do("The images", *AWS, "ecr", "delete-repository", "--repository-name", NAME, "--force", **quiet)
    c.do("The role's permissions", *AWS, "iam", "delete-role-policy", "--role-name", ROLE, "--policy-name", "desk", **quiet)
    c.do("The role", *AWS, "iam", "delete-role", "--role-name", ROLE, **quiet)
    c.do("Wait until the database is gone: its firewall cannot go before it", *AWS, "rds", "wait", "db-instance-deleted", "--db-instance-identifier", NAME, **quiet)
    group = c.do("Find its firewall", *AWS, "ec2", "describe-security-groups", "--filters", f"Name=group-name,Values={NAME}-db", "--query", "SecurityGroups[0].GroupId", **quiet).replace("None", "")
    if group or not c.run:
        c.do("The firewall", *AWS, "ec2", "delete-security-group", "--group-id", group or "SG_ID", **quiet)
    logs = c.do("Find the logs", *AWS, "logs", "describe-log-groups", "--log-group-name-prefix", LOGS, "--query", "logGroups[].logGroupName", **quiet).split()
    for name in logs:
        c.do("The logs", *AWS, "logs", "delete-log-group", "--log-group-name", name, **quiet)
    c.say("What is left?")
    left = {"runtime": runtime_id(c),
            "database": c.do("", *AWS, "rds", "describe-db-instances", "--db-instance-identifier", NAME, "--query", "DBInstances[0].DBInstanceStatus", **quiet),
            "secret": c.do("", *AWS, "secretsmanager", "describe-secret", "--secret-id", SECRET, "--query", "Name", **quiet),
            "images": c.do("", *AWS, "ecr", "describe-repositories", "--repository-names", NAME, "--query", "repositories[0].repositoryName", **quiet),
            "role": c.do("", *AWS, "iam", "get-role", "--role-name", ROLE, "--query", "Role.RoleName", **quiet),
            "firewall": c.do("", *AWS, "ec2", "describe-security-groups", "--filters", f"Name=group-name,Values={NAME}-db", "--query", "SecurityGroups[0].GroupId", **quiet).replace("None", ""),
            "logs": c.do("", *AWS, "logs", "describe-log-groups", "--log-group-name-prefix", LOGS, "--query", "logGroups[].logGroupName", **quiet)}
    if c.run:
        still = {k: v for k, v in left.items() if v}
        print(f"\nAWS down: left={len(still)} {still or ''}")
        sys.exit(f"Still there: {', '.join(still)}. Wait two minutes and run this again." if still else 0)


if __name__ == "__main__":
    what, cloud = start(__doc__)
    {"up": up, "call": call, "down": down}[what](cloud)
