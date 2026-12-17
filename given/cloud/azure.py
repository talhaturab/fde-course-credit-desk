"""Your desk on Microsoft Foundry Agent Service, as a hosted agent, in your own Azure subscription. THE COURSE HAS NOT RUN THIS.

    python given/cloud/azure.py up            prints every command, and runs none
    python given/cloud/azure.py up --run      runs them: about 20 to 30 minutes, most of it waiting
    python given/cloud/azure.py call --run    asks the deployed desk to assess APP-0009
    python given/cloud/azure.py down --run    deletes everything, lists what is left, and fails when something is

Written from Microsoft's documentation on 18 December 2026. The names of the commands were checked against the help of Azure CLI
2.94.1, and those of the Python package against azure-ai-projects 2.12.1, without an account. You need: Docker, the Azure CLI signed in
(az account show), and on your laptop: pip install -r requirements-clouds.txt
"""
import json
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from given.cloud.common import ROOT, settings, start  # noqa: E402

REGION, GROUP, AGENT, TAG, PROJECT, CONNECTION = "swedencentral", "credit-desk-friday", "credit-desk", "friday", "desk", "desk-secrets"
AZ, KEPT = ("az",), ROOT / "runs" / "azure-name.txt"  # some names must be unique in the whole world, so ours ends in random letters


def unique(c) -> str:
    if KEPT.exists():
        return KEPT.read_text().strip()
    name = "creditdesk" + secrets.token_hex(4)
    if c.run:
        KEPT.parent.mkdir(exist_ok=True)
        KEPT.write_text(name)
    return name


def endpoint(name: str) -> str:
    return f"https://{name}.services.ai.azure.com/api/projects/{PROJECT}"


def client(name: str):
    try:
        from azure.ai.projects import AIProjectClient
        from azure.identity import DefaultAzureCredential
    except ImportError:
        sys.exit("On your laptop: pip install -r requirements-clouds.txt")
    return AIProjectClient(endpoint=endpoint(name), credential=DefaultAzureCredential())


def up(c) -> None:
    name = unique(c)
    sub = c.do("Which subscription is this?", *AZ, "account", "show", "--query", "id", "-o", "tsv") or "SUBSCRIPTION"
    if c.run and input(f"   Make these things in subscription {sub}, {REGION}? Type yes: ").strip() != "yes":
        sys.exit("Nothing was made.")
    image = f"{name}.azurecr.io/{AGENT}:{TAG}"
    c.do("One group for everything, so that everything can be deleted together", *AZ, "group", "create", "--name", GROUP, "--location", REGION)

    c.say("The image")
    c.do("A place for images", *AZ, "acr", "create", "--resource-group", GROUP, "--name", name, "--sku", "Basic")
    c.do("Sign Docker in to it", *AZ, "acr", "login", "--name", name)
    c.do("Build for the cloud's chip, and push", "docker", "buildx", "build", "--platform", "linux/amd64", "-t", image, "--push", str(ROOT))

    c.say("The run state: a Postgres outside the agent")
    password = secrets.token_urlsafe(32)
    c.do("The smallest one, with a long random password, open to the internet because we do not know the agent's address. For an evening with made-up data", *AZ,
         "postgres", "flexible-server", "create", "--resource-group", GROUP, "--name", f"{name}-db", "--location", REGION, "--tier", "Burstable", "--sku-name", "Standard_B1ms",
         "--storage-size", "32", "--version", "17", "--admin-user", "desk", "--public-access", "0.0.0.0-255.255.255.255", "--yes", flag="--admin-password @", secret={"raw": password})
    c.do("A database in it", *AZ, "postgres", "flexible-server", "db", "create", "--resource-group", GROUP, "--server-name", f"{name}-db", "--database-name", "desk")

    c.say("Foundry: an account, a project in it, and the secrets as a connection of the project")
    c.do("The account", *AZ, "cognitiveservices", "account", "create", "--resource-group", GROUP, "--name", name, "--location", REGION, "--kind", "AIServices", "--sku", "S0",
         "--custom-domain", name, "--allow-project-management", "--yes")
    who = c.do("The project", *AZ, "cognitiveservices", "account", "project", "create", "--resource-group", GROUP, "--name", name, "--project-name", PROJECT, "--location", REGION,
               "--query", "identity.principalId", "-o", "tsv") or "PROJECT_IDENTITY"
    url = f"postgresql://desk:{password}@{name}-db.postgres.database.azure.com:5432/desk?sslmode=require"
    c.do("The class key and the database's address. After this nobody can read them back, only use them", *AZ, "cognitiveservices", "account", "project", "connection", "create",
         "--resource-group", GROUP, "--name", name, "--project-name", PROJECT, "--connection-name", CONNECTION, flag="--file ", secret={
             "properties": {"category": "CustomKeys", "authType": "CustomKeys", "target": "_", "credentials": {"keys": {"openrouter": settings().get("OPENROUTER_API_KEY", ""), "database": url}}}})
    c.do("The project may pull the image, and no more", *AZ, "role", "assignment", "create", "--assignee-object-id", who, "--assignee-principal-type", "ServicePrincipal", "--role", "AcrPull",
         "--scope", f"/subscriptions/{sub}/resourceGroups/{GROUP}/providers/Microsoft.ContainerRegistry/registries/{name}")

    c.say("The agent. The Azure CLI has no command for it, so the Python package makes it")
    env = {"APP_PORT": "8088", "PYTHONNOUSERSITE": "1", "MAX_STEPS": "20", "MODEL_FALLBACK": settings().get("MODEL_FALLBACK", ""),
           "OPENROUTER_API_KEY": "${{connections.%s.credentials.openrouter}}" % CONNECTION, "DATABASE_URL": "${{connections.%s.credentials.database}}" % CONNECTION}
    print("   project.agents.create_version(agent_name=%r, definition=HostedAgentDefinition(protocol INVOCATIONS 2.0.0, cpu=1, memory=2Gi, image=%s,\n       environment_variables=%s))" % (AGENT, image, json.dumps(env)))
    if c.run:
        from azure.ai.projects.models import AgentEndpointProtocol, ContainerConfiguration, HostedAgentDefinition, ProtocolVersionRecord
        agents = client(name).agents
        made = agents.create_version(agent_name=AGENT, definition=HostedAgentDefinition(
            protocol_versions=[ProtocolVersionRecord(protocol=AgentEndpointProtocol.INVOCATIONS, version="2.0.0")], cpu="1", memory="2Gi",
            container_configuration=ContainerConfiguration(image=image), environment_variables=env))

        def ready() -> bool:
            version = agents.get_version(agent_name=AGENT, agent_version=made.version)
            if version["status"] == "failed":
                sys.exit(f"   Foundry could not start it: {version['error']}. Do not forget: down --run")
            return version["status"] == "active"
        c.wait("the version is active", ready)
    print("\nAZURE up: done. It costs money until you run: python given/cloud/azure.py down --run" if c.run else "\nAZURE up: printed only, nothing was made")


def call(c) -> None:
    url = f"{endpoint(unique(c))}/agents/{AGENT}/endpoint/protocols/invocations?api-version=v1"
    print(f"\n   POST {url}\n   with your own Microsoft sign-in as the token. Without one the answer is 401.")
    if c.run:
        import urllib.request
        from azure.identity import DefaultAzureCredential
        request = urllib.request.Request(url, json.dumps({"action": "assess", "application_id": "APP-0009"}).encode(), {
            "Content-Type": "application/json", "Authorization": "Bearer " + DefaultAzureCredential().get_token("https://ai.azure.com/.default").token})
        print(urllib.request.urlopen(request, timeout=300).read().decode())


def down(c) -> None:
    name = unique(c)
    if c.run and input(f"   Delete the group {GROUP} with everything in it? This cannot be undone. Type delete: ").strip() != "delete":
        sys.exit("Nothing was deleted.")
    print(f"\n   project.agents.delete(agent_name={AGENT!r}, force=True)")
    if c.run:
        try:
            client(name).agents.delete(agent_name=AGENT, force=True)
        except Exception as err:  # the group takes it along in any case
            print(f"   {type(err).__name__}: it may be gone already")
    c.do("The group, with everything in it: some ten minutes", *AZ, "group", "delete", "--name", GROUP, "--yes", ok_to_fail=True)
    c.do("A deleted Foundry account is kept for a while in case you regret it. Remove that too", *AZ, "cognitiveservices", "account", "purge", "--name", name, "--resource-group", GROUP, "--location", REGION, ok_to_fail=True)
    c.say("What is left?")
    group = c.do("", *AZ, "group", "exists", "--name", GROUP)
    kept = c.do("", *AZ, "cognitiveservices", "account", "list-deleted", "--query", f"[?name=='{name}'].name", "-o", "tsv", ok_to_fail=True)
    if c.run:
        left = [w for w, there in (("the group", group != "false"), ("the deleted account", bool(kept))) if there]
        print(f"\nAZURE down: left={len(left)}")
        if left:
            sys.exit(f"Still there: {', '.join(left)}. Wait a few minutes and run this again.")
        KEPT.unlink(missing_ok=True)


if __name__ == "__main__":
    what, cloud = start(__doc__)
    {"up": up, "call": call, "down": down}[what](cloud)
