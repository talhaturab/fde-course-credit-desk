"""Sends approved Slack messages to the real channel. It runs only in the container that holds the token:

    docker compose run --rm sender                 what is waiting, then it asks before it sends
    docker compose run --rm sender ACT-1a2b3c      this one only

Your own app/executor.py does the work. Memos and customer records stay with the fakes: docker compose exec app python -m given.show execute
"""
import asyncio
import sys

from given import db, slack


def waiting(only: list[str]) -> list[dict]:
    with db.connect() as conn:
        return conn.execute("select id, application_id, payload::json->>'text' as text, approved_by from actions where kind = 'slack' and "
                            "(status = 'approved' or (status = 'sending' and claim_until < now())) and run_id not in (select run_id from eval_runs) "
                            "and (%s::text[] is null or id = any(%s)) order by created_at", (only or None, only or None)).fetchall()


async def main() -> None:
    if not slack.real():
        raise SystemExit("There is no Slack token here. Put SLACK_BOT_TOKEN and SLACK_CHANNEL_ID in .env, then: docker compose run --rm sender")
    from app import executor
    rows = waiting(sys.argv[1:])
    if not rows:
        raise SystemExit("No approved Slack message is waiting.")
    print(f"These go to the class's real channel ({slack.sent_today()} of {slack.MOST_A_DAY} sent today):")
    for r in rows:
        print(f"  {r['id']}  approved by {r['approved_by']}: {r['text'][:110]}")
    if input("Type send to send them: ").strip() != "send":
        raise SystemExit("Nothing was sent.")
    for r in rows:
        out = await executor.run_one(r["id"], executor.executor_id())
        with db.connect() as conn:
            status = conn.execute("select status from actions where id = %s", (r["id"],)).fetchone()["status"]
            why = conn.execute("select detail->>'error' as error from audit where subject = %s order by id desc limit 1", (r["id"],)).fetchone()
        said = out.get("external_id") or f"{out.get('reason')}{': ' + why['error'] if why and why['error'] else ''}"
        print(f"SLACK {r['id']} status={status} {said}")


if __name__ == "__main__":
    asyncio.run(main())
