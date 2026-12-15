"""Local, read-only Codex activity. stdout is a private pipe to the panel."""
import datetime
import functools
import json
import os
from pathlib import Path
import re
import select
import sqlite3
import sys
import time

HOME = Path.home() / ".codex"
SESSIONS = (HOME / "sessions").resolve()
SQL = """
SELECT t.id, t.name, t.agent_path, t.agent_nickname, t.created_at, t.updated_at,
       t.rollout_path, t.cwd, t.source, e.parent_thread_id parent,
       COALESCE(p.name, pr.name) project, r.status, r.started_at, r.completed_at, r.duration_ms,
       CASE WHEN e.parent_thread_id IS NOT NULL THEN (
         SELECT COALESCE(SUM(COALESCE(prior.duration_ms,
             (prior.completed_at-prior.started_at)*1000)),0) FROM hist.thread_turns prior
         WHERE prior.thread_id=t.id AND prior.rollout_ordinal < r.rollout_ordinal
           AND prior.completed_at IS NOT NULL) ELSE 0 END prior_ms
FROM threads t
LEFT JOIN thread_spawn_edges e ON e.child_thread_id = t.id
LEFT JOIN projects p ON p.id = t.project_id
LEFT JOIN projects pr ON pr.id = (SELECT project_id FROM project_roots WHERE path=t.cwd LIMIT 1)
LEFT JOIN hist.thread_turns r ON r.rowid = (
  SELECT rowid FROM hist.thread_turns h WHERE h.thread_id=t.id ORDER BY rollout_ordinal DESC LIMIT 1)
WHERE t.archived=0 AND t.creator_account_id=? AND t.creator_user_id=?
AND (t.source IN ('vscode','cli') OR t.originator='Codex Desktop' OR e.parent_thread_id IS NOT NULL)
ORDER BY t.created_at DESC
"""


def connect():
    def uri(name):
        return (HOME / name).as_uri() + "?mode=ro"

    db = sqlite3.connect(uri("state_5.sqlite"), uri=True, timeout=0.35)
    db.row_factory = sqlite3.Row
    db.execute("ATTACH ? AS hist", (uri("thread_history_1.sqlite"),))
    db.execute("ATTACH ? AS ui", (uri(".codex-global-state.sqlite"),))
    db.execute("PRAGMA query_only=ON")
    return db


def tail_lines(file, size):
    # Read from the end. Avoid decoding large tool results and chat content.
    end = size
    fragment = b""
    while end and size - end < 8 * 1024 * 1024:
        start = max(0, end - 65536)
        file.seek(start)
        parts = (file.read(end - start) + fragment).split(b"\n")
        fragment = parts.pop(0)[:65536]
        yield from reversed(parts)
        end = start
    if not end:
        yield fragment


@functools.lru_cache(maxsize=512)
def read_usage(path, size, modified):
    waiting = False
    checked = False
    with path.open("rb") as f:
        for line in tail_lines(f, size):
            header = line[:162]
            if (
                not checked
                and b'"type":"response_item"' in header
                and b'"function_call' in header
            ):
                checked = True
                waiting = b'"name":"request_user_input"' in line[:256]
            if b'"type":"event_msg"' not in header:
                continue
            if b'"type":"context_compacted"' in header:
                break
            if b'"type":"token_count"' not in header:
                continue
            try:
                info = json.loads(line)["payload"]["info"]
                used = info["last_token_usage"]["total_tokens"]
                limit = info["model_context_window"]
                if (
                    isinstance(used, int)
                    and used >= 0
                    and isinstance(limit, int)
                    and limit > 0
                ):
                    return used, limit, waiting
            except (ValueError, KeyError, TypeError):
                continue
    return None, None, waiting


def usage(t):
    if not t["rollout_path"]:
        return None, None, False
    try:
        path = Path(t["rollout_path"]).resolve()
        if not path.is_relative_to(SESSIONS) or not path.name.endswith(
            t["id"] + ".jsonl"
        ):
            return None, None, False
        st = path.stat()
        return read_usage(path, st.st_size, st.st_mtime_ns)
    except OSError:
        return None, None, False


def row(t, depth, now):
    used, limit, waiting = usage(t) if depth == 0 else (None, None, False)
    status = t["status"]
    if status is None and now - t["created_at"] < 30:
        status = "starting"
    elif status == "inProgress":
        if (
            now - t["updated_at"] > 900
            and not (HOME / "thread-writer-locks" / (t["id"] + ".lock")).exists()
        ):
            status = "unknown"
        else:
            status = "waiting" if waiting else "working"
    else:
        status = {
            "completed": "done",
            "interrupted": "stopped",
            "failed": "failed",
            "waitingForInput": "waiting",
            "waitingForApproval": "waiting",
        }.get(status, "unknown")
    if depth:
        label = (
            (t["agent_path"] or "").split("/")[-1].replace("_", " ").replace("-", " ")
        )
        title = label[:1].upper() + label[1:] or t["agent_nickname"] or "Subagent"
    else:
        title = t["name"] or "New session"
    duration = t["duration_ms"]
    if duration is None and t["completed_at"] and t["started_at"]:
        duration = (t["completed_at"] - t["started_at"]) * 1000
    if depth:
        return dict(
            id=t["id"],
            title=title[:120],
            depth=depth,
            s=status,
            created=t["created_at"],
            start=t["started_at"],
            updated=t["updated_at"],
            end=t["completed_at"],
            previous=t["prior_ms"] // 1000,
            seconds=(t["prior_ms"] + duration) // 1000
            if duration is not None
            else None,
        )
    return dict(
        id=t["id"],
        title=title[:170],
        depth=depth,
        s=status,
        used=used,
        limit=limit,
        created=t["created_at"],
        start=t["started_at"],
        updated=t["updated_at"],
        end=t["completed_at"],
        seconds=duration // 1000 if duration is not None else None,
    )


class Reader:
    def __init__(self):
        self.db = connect()
        self.account = None
        self.children = set()

    def describe(self, thread):
        # Only read user-visible agent updates for a child of a listed session.
        if not isinstance(thread, str) or thread not in self.children:
            return None
        for phase, label in (("commentary", "Progress"), ("final_answer", "Result")):
            record = self.db.execute(
                """
                SELECT substr(json_extract(item_json, '$.text'),1,800)
                FROM hist.thread_items
                WHERE thread_id=? AND item_type='agentMessage'
                  AND json_extract(item_json, '$.phase')=?
                  AND length(trim(json_extract(item_json, '$.text')))>0
                ORDER BY rollout_ordinal LIMIT 1
            """,
                (thread, phase),
            ).fetchone()
            if record:
                text = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", record[0])
                text = " ".join(text.replace("`", "").split())
                return {
                    "label": label,
                    "text": text[:216].rstrip() + "…" if len(text) > 216 else text,
                }
        return None

    def snapshot(self):
        self.children.clear()
        db = self.db
        routes = db.execute(
            """SELECT json_extract(value,'$.route') FROM ui.settings
                              WHERE key='desktop-last-route-v1'"""
        ).fetchall()
        route = routes[0][0] if len(routes) == 1 else ""
        match = re.match(r"^/local/([0-9a-f-]{36})", route or "")
        active = match[1] if match else None
        if active or not self.account:
            owner = db.execute(
                "SELECT creator_account_id,creator_user_id FROM threads WHERE id=?",
                (active or os.environ.get("CODEX_THREAD_ID"),),
            ).fetchone()
            if not owner or not all(owner):
                return {"error": "Open a local Codex session to show activity."}
            self.account = tuple(owner)
        now = int(time.time())
        today = int(
            datetime.datetime.now()
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        children = {}
        roots = []
        for t in db.execute(SQL, self.account):
            if t["parent"]:
                children.setdefault(t["parent"], []).append(t)
            elif t["source"] in ("vscode", "cli", "exec"):
                roots.append(t)

        def branch(t, depth=0):
            yield row(t, depth, now)
            for child in children.get(t["id"], []):
                yield from branch(child, depth + 1)

        groups = []
        for root in roots:
            rows = list(branch(root))
            self.children.update(a["id"] for a in rows[1:])
            live = any(a["s"] in ("working", "waiting", "starting") for a in rows)
            project = root["project"] or Path(root["cwd"]).name
            if (
                not root["project"]
                and str(Path.home() / "Documents" / "Codex") in root["cwd"]
            ):
                project = "Codex"
            recent = max(a["updated"] for a in rows) >= today
            groups.append(
                dict(
                    id=root["id"],
                    project=project,
                    rows=rows,
                    live=live,
                    today=recent or live or any(a["id"] == active for a in rows),
                )
            )
        groups.sort(key=lambda g: (not g["live"], -g["rows"][0]["created"]))
        return {"groups": groups, "selected": active, "now": now}


def sample(reader):
    try:
        return reader.snapshot()
    except (sqlite3.Error, OSError):
        return {"error": "Local activity unavailable. Retrying…"}


def stream():
    reader = None
    while True:
        try:
            if not reader:
                reader = Reader()
            data = sample(reader)
        except sqlite3.Error:
            data = {"error": "Open Codex to load local activity."}
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")), flush=True)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            ready, _, _ = select.select(
                [sys.stdin], [], [], max(0, deadline - time.monotonic())
            )
            if not ready:
                break
            line = sys.stdin.readline()
            if not line:
                return
            thread = line.strip()
            try:
                note = reader.describe(thread) if reader else None
            except sqlite3.Error:
                note = None
            print(
                json.dumps({"thread": thread, "note": note}, ensure_ascii=False),
                flush=True,
            )


if __name__ == "__main__":
    if "--once" in sys.argv:
        print(json.dumps(Reader().snapshot(), ensure_ascii=False))
    else:
        try:
            stream()
        except BrokenPipeError:
            pass
