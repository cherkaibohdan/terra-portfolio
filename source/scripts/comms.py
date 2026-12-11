#!/usr/bin/env python3
"""Multi-agent mailbox on plain files in git. One file per message, so any number of agents can write
concurrently without merge conflicts. Works for any agent that can read/write files and run git.

  comms.py send  --from claude --to codex[,ian-agent|all] --type request [--re c-005] "Subject" [-b body | -f file]
  comms.py inbox <agent>            open items still waiting on <agent>, plus recent fyi/answers to it
  comms.py open                     all open requests/reviews/proposals/claims, with remaining recipients
  comms.py claims                   active file claims (claim without a matching release)
  comms.py list [--since 2026-09-18] chronological listing
  comms.py show <id>                print one message
  comms.py start|end <agent>        presence marker (one file per agent, safe to overwrite)

Message file: comms/messages/<date>T<hhmm>-<from>-<id>.md with YAML-ish frontmatter:
  id, from, to (list), type, re (optional), subject, date. Body follows the frontmatter.
Types: request, answer, review, proposal, fyi, claim, release, decision.
A request/review/proposal stays open for each recipient until THAT recipient sends a message with
re: <its id>. For `to: all`, it stays open for every agent (other than the sender) until they reply.
A claim (on file paths, in subject) is open until a release from the same agent carries re: <its id>.
IDs: known agents use short prefixes (c-, g-, b-, i-); any other agent uses its full name (ian-agent-001).
`send --commit` commits only the new message file, pulls with rebase and pushes the current branch,
and exits non-zero if any git step fails.
"""
import argparse, re, sys, subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MSG = ROOT / "comms" / "messages"
PRES = ROOT / "comms" / "presence"
PREFIX = {"claude": "c", "codex": "g", "bohdan": "b", "ian": "i"}  # others: full agent name
RECENT_DAYS = 7


def parse(path: Path) -> dict:
    text = path.read_text(errors="ignore")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return {"id": path.stem, "from": "?", "to": [], "type": "?", "subject": path.name, "date": "", "body": text, "path": path}
    head, body = m.groups()
    d = {"body": body.strip(), "path": path}
    for line in head.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            d[k.strip()] = v.strip()
    d["to"] = [t.strip() for t in d.get("to", "").strip("[]").split(",") if t.strip()]
    return d


def load():
    msgs = sorted((parse(p) for p in MSG.glob("*.md")), key=lambda d: (d.get("date", ""), d["id"]))
    seen = {}
    for d in msgs:
        if d["id"] in seen:
            print(f"warning: duplicate id {d['id']} in {seen[d['id']].name} and {d['path'].name}", file=sys.stderr)
        seen[d["id"]] = d["path"]
    return msgs


def id_prefix(agent: str) -> str:
    if agent in PREFIX:
        return PREFIX[agent]
    pre = agent.lower()
    if pre in PREFIX.values():
        sys.exit(f"agent name {agent!r} collides with a reserved id prefix; choose a longer name")
    return pre


def next_id(agent: str, msgs) -> str:
    pre = id_prefix(agent)
    nums = [int(m.group(1)) for d in msgs for m in [re.fullmatch(rf"{re.escape(pre)}-(\d+)", d.get("id", ""))] if m]
    return f"{pre}-{max(nums, default=0) + 1:03d}"


def open_items(msgs, types=("request", "review", "proposal", "claim")):
    """Open items, each with d['waiting']: recipients who have not replied yet ('all' stays while open)."""
    repliers = {}
    for d in msgs:
        if d.get("re"):
            repliers.setdefault(d["re"], []).append(d)
    out = []
    for d in msgs:
        if d.get("type") not in types:
            continue
        reps = repliers.get(d["id"], [])
        if d["type"] == "claim":
            if any(r.get("type") == "release" and r.get("from") == d.get("from") for r in reps):
                continue
            waiting = [d.get("from", "?")]
        else:
            done = {r.get("from") for r in reps}
            waiting = [t for t in d["to"] if t not in done]
            if not waiting:
                continue
        out.append(dict(d, waiting=waiting, replied=sorted({r.get("from") for r in reps})))
    return out


def waiting_on(d, agent) -> bool:
    if d["type"] == "claim":
        return False
    if agent in d["waiting"]:
        return True
    return "all" in d["to"] and agent != d.get("from") and agent not in d["replied"]


def _when(d):
    try:
        return datetime.strptime(d.get("date", ""), "%Y-%m-%dT%H:%M%z")
    except ValueError:
        return None


def recent_to(msgs, agent, days=RECENT_DAYS, now=None):
    """fyi/answer messages addressed to agent (or all) in the last `days` days, excluding its own."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    return [d for d in msgs if d.get("type") in ("fyi", "answer") and d.get("from") != agent
            and (agent in d["to"] or "all" in d["to"]) and (_when(d) or cutoff) > cutoff]


def fmt(d, body=False):
    line = f"{d.get('date','')[:16]:16} {d['id']:7} {d.get('type',''):8} {d.get('from',''):8} -> {','.join(d['to']):14} {d.get('subject','')}"
    if d.get("re"):
        line += f"  (re {d['re']})"
    return line + ("\n\n" + d["body"] + "\n" if body else "")


def git(*args):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"git {' '.join(args)} failed ({r.returncode}): {(r.stderr or r.stdout).strip()}", file=sys.stderr)
    return r


def deliver(path: Path, mid: str, subject: str) -> bool:
    """Commit only `path`, pull --rebase and push the current branch. Return True only if all succeed."""
    rel = str(path.relative_to(ROOT))
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch.returncode != 0 or branch.stdout.strip() == "HEAD":
        print("not on a branch (detached HEAD); message file written but not committed", file=sys.stderr)
        return False
    branch = branch.stdout.strip()
    if git("add", "--", rel).returncode != 0:
        return False
    if git("commit", "-q", "-m", f"comms: {mid} {subject[:60]}", "--", rel).returncode != 0:
        return False
    remote = git("ls-remote", "--exit-code", "--heads", "origin", branch)
    if remote.returncode not in (0, 2):  # 2: branch not on remote yet, nothing to pull
        return False
    if remote.returncode == 0 and git("pull", "-q", "--rebase", "--autostash", "origin", branch).returncode != 0:
        return False
    if git("push", "-q", "origin", f"HEAD:refs/heads/{branch}").returncode != 0:
        return False
    print(f"committed and pushed to origin/{branch}")
    return True


def cmd_send(a):
    msgs = load()
    mid = next_id(a.frm, msgs)
    now = datetime.now().astimezone()
    date = now.strftime("%Y-%m-%dT%H:%M%z")
    body = Path(a.file).read_text() if a.file else (a.body or "")
    if not body and not sys.stdin.isatty():
        body = sys.stdin.read()
    to = [t.strip() for t in a.to.split(",")]
    fname = f"{now.strftime('%Y-%m-%dT%H%M')}-{a.frm}-{mid}.md"
    text = f"---\nid: {mid}\nfrom: {a.frm}\nto: [{', '.join(to)}]\ntype: {a.type}\n"
    if a.re:
        text += f"re: {a.re}\n"
    text += f"subject: {a.subject}\ndate: {date}\n---\n{body.strip()}\n"
    MSG.mkdir(parents=True, exist_ok=True)
    (MSG / fname).write_text(text)
    print(f"{mid}  comms/messages/{fname}")
    if a.commit and not deliver(MSG / fname, mid, a.subject):
        print(f"FAILED to deliver {mid}; fix the git problem above and push manually", file=sys.stderr)
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send"); s.add_argument("subject"); s.add_argument("--from", dest="frm", required=True)
    s.add_argument("--to", required=True); s.add_argument("--type", required=True,
        choices=["request", "answer", "review", "proposal", "fyi", "claim", "release", "decision"])
    s.add_argument("--re"); s.add_argument("-b", "--body"); s.add_argument("-f", "--file")
    s.add_argument("--commit", action="store_true", help="commit the message, pull --rebase, push current branch")
    for name in ("inbox", "start", "end"):
        p = sub.add_parser(name); p.add_argument("agent")
    sub.add_parser("open"); sub.add_parser("claims")
    l = sub.add_parser("list"); l.add_argument("--since", default="")
    sh = sub.add_parser("show"); sh.add_argument("id")
    a = ap.parse_args()
    msgs = load()
    if a.cmd == "send":
        cmd_send(a)
    elif a.cmd == "inbox":
        items = [d for d in open_items(msgs) if waiting_on(d, a.agent)]
        print(f"{len(items)} open item(s) for {a.agent}")
        for d in items:
            print(fmt(d))
        recent = recent_to(msgs, a.agent)
        print(f"\nrecent fyi/answers to {a.agent} (last {RECENT_DAYS} days): {len(recent)}")
        for d in recent:
            print(fmt(d))
        pres = sorted(PRES.glob("*.md"))
        if pres:
            print("\npresence:", "; ".join(p.stem + " " + p.read_text().strip()[:40] for p in pres))
    elif a.cmd == "open":
        for d in open_items(msgs):
            if d["type"] == "claim":
                print(fmt(d) + f"  [held by: {d.get('from')}]")
                continue
            waiting = ",".join(d["waiting"])
            if "all" in d["waiting"] and d["replied"]:
                waiting += f" (replied: {','.join(d['replied'])})"
            print(fmt(d) + f"  [waiting on: {waiting}]")
    elif a.cmd == "claims":
        for d in open_items(msgs, types=("claim",)):
            print(fmt(d))
    elif a.cmd == "list":
        for d in msgs:
            if d.get("date", "") >= a.since:
                print(fmt(d))
    elif a.cmd == "show":
        for d in msgs:
            if d["id"] == a.id:
                print(fmt(d, body=True))
    elif a.cmd in ("start", "end"):
        PRES.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M%z")
        (PRES / f"{a.agent}.md").write_text(f"{a.cmd} {stamp}\n")
        print(f"{a.agent}: {a.cmd} {stamp}")


if __name__ == "__main__":
    main()
