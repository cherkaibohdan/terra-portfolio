import argparse
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import comms


def msg(id, frm, to, type, re=None, date="2026-09-20T10:00+0000"):
    return {"id": id, "from": frm, "to": to, "type": type, "re": re, "date": date, "subject": id, "body": ""}


def inbox(msgs, agent):
    return [d["id"] for d in comms.open_items(msgs) if comms.waiting_on(d, agent)]


def test_multi_recipient_request_stays_open_per_recipient():
    msgs = [msg("c-003", "claude", ["ian-agent", "ian"], "request"),
            msg("ian-agent-001", "ian-agent", ["claude"], "answer", re="c-003")]
    assert inbox(msgs, "ian-agent") == []
    assert inbox(msgs, "ian") == ["c-003"]
    [d] = comms.open_items(msgs)
    assert d["waiting"] == ["ian"]
    msgs.append(msg("i-001", "ian", ["claude"], "answer", re="c-003"))
    assert comms.open_items(msgs) == []


def test_broadcast_request_open_until_each_agent_replies():
    msgs = [msg("c-010", "claude", ["all"], "request"), msg("g-001", "codex", ["claude"], "answer", re="c-010")]
    assert inbox(msgs, "codex") == []
    assert inbox(msgs, "ian-agent") == ["c-010"]
    assert inbox(msgs, "claude") == []  # the sender is not waiting on itself


def test_ids_unique_per_agent_name_and_legacy_prefixes_kept():
    msgs = [msg("c-004", "claude", ["codex"], "fyi"), msg("g-019", "codex", ["claude"], "fyi")]
    assert comms.next_id("claude", msgs) == "c-005"
    assert comms.next_id("codex", msgs) == "g-020"
    assert comms.next_id("ian-agent", msgs) == "ian-agent-001"
    assert comms.next_id("ian-assistant", msgs) == "ian-assistant-001"
    msgs.append(msg("ian-agent-001", "ian-agent", ["claude"], "fyi"))
    assert comms.next_id("ian-agent", msgs) == "ian-agent-002"


def test_recent_fyi_and_answers():
    now = datetime(2026, 9, 22, tzinfo=timezone.utc)
    msgs = [msg("g-1", "codex", ["claude"], "fyi", date="2026-09-21T10:00+0000"),
            msg("g-2", "codex", ["all"], "answer", date="2026-09-20T10:00+0000"),
            msg("g-3", "codex", ["claude"], "fyi", date="2026-09-01T10:00+0000"),
            msg("g-4", "codex", ["ian"], "fyi", date="2026-09-21T10:00+0000"),
            msg("g-5", "codex", ["claude"], "request", date="2026-09-21T10:00+0000")]
    assert [d["id"] for d in comms.recent_to(msgs, "claude", now=now)] == ["g-1", "g-2"]


def run(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}.items():
        monkeypatch.setenv(k, v)
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    run(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    run(tmp_path, "init", "-q", "-b", "main", str(work))
    (work / "README").write_text("x\n")
    run(work, "add", "README"); run(work, "commit", "-q", "-m", "init")
    run(work, "remote", "add", "origin", str(remote)); run(work, "push", "-q", "origin", "main")
    monkeypatch.setattr(comms, "ROOT", work)
    monkeypatch.setattr(comms, "MSG", work / "comms" / "messages")
    return work, remote


def send(**kw):
    a = argparse.Namespace(frm="claude", to="codex", type="fyi", re=None, subject="hello", body="b",
                           file=None, commit=True)
    vars(a).update(kw)
    comms.cmd_send(a)


def test_send_commit_pushes_current_branch_and_only_the_message(repo):
    work, remote = repo
    run(work, "checkout", "-q", "-b", "feature")
    (work / "other.txt").write_text("staged by someone else\n")
    run(work, "add", "other.txt")
    send()
    send(subject="again")  # branch now exists on the remote, so this also pulls
    files = run(remote, "ls-tree", "-r", "--name-only", "feature").splitlines()
    assert sum(f.startswith("comms/messages/") for f in files) == 2 and "other.txt" not in files
    assert "other.txt" in run(work, "diff", "--cached", "--name-only")  # still staged, untouched
    assert run(remote, "rev-parse", "main") != run(remote, "rev-parse", "feature")


def test_send_commit_failure_exits_nonzero(repo, capsys):
    work, _ = repo
    run(work, "remote", "set-url", "origin", str(work.parent / "missing.git"))
    with pytest.raises(SystemExit) as e:
        send()
    assert e.value.code == 1
    assert "FAILED" in capsys.readouterr().err
