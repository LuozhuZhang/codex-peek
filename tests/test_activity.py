"""Read a tiny local fixture. No running Codex instance is needed."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "peek"))
import activity

ROOT = "00000000-0000-0000-0000-000000000001"


class ActivityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        sessions = home / "sessions"
        sessions.mkdir()
        local = patch.multiple(activity, HOME=home, SESSIONS=sessions)
        local.start()
        self.addCleanup(local.stop)
        db = sqlite3.connect(home / "state_5.sqlite")
        self.addCleanup(db.close)
        db.execute("ATTACH ? AS hist", (str(home / "thread_history_1.sqlite"),))
        db.execute("ATTACH ? AS ui", (str(home / ".codex-global-state.sqlite"),))
        db.executescript(
            """
            CREATE TABLE threads(id, name, agent_path, agent_nickname, created_at DEFAULT 100,
              updated_at DEFAULT 500, rollout_path, cwd DEFAULT '/project', source DEFAULT 'vscode',
              originator, project_id, archived DEFAULT 0, creator_account_id DEFAULT 'one',
              creator_user_id DEFAULT 'user');
            CREATE TABLE thread_spawn_edges(child_thread_id, parent_thread_id);
            CREATE TABLE projects(id, name);
            CREATE TABLE project_roots(path, project_id);
            CREATE TABLE hist.thread_turns(thread_id,rollout_ordinal,status,started_at,completed_at,duration_ms);
            CREATE TABLE ui.settings(key,value);
            CREATE TABLE hist.thread_items(thread_id,rollout_ordinal,item_type,item_json);
            INSERT INTO threads(id,creator_account_id) VALUES ('unrelated','other');
            INSERT INTO threads(id,agent_path) VALUES ('child','/root/test_runner');
            INSERT INTO hist.thread_turns VALUES ('child',0,'completed',110,120,10000);
            INSERT INTO hist.thread_turns VALUES ('child',1,'inProgress',490,NULL,NULL);
        """
        )
        self.path = sessions / (ROOT + ".jsonl")
        db.execute(
            "INSERT INTO ui.settings VALUES ('desktop-last-route-v1',?)",
            (json.dumps({"route": "/local/" + ROOT}),),
        )
        db.execute(
            "INSERT INTO threads(id,name,rollout_path) VALUES (?,'Parent',?)",
            (ROOT, str(self.path)),
        )
        db.execute(
            "INSERT INTO hist.thread_turns VALUES (?,0,'completed',100,400,300000)",
            (ROOT,),
        )
        db.execute("INSERT INTO thread_spawn_edges VALUES ('child',?)", (ROOT,))
        db.commit()
        self.writer = db
        self.reader = activity.Reader()
        self.addCleanup(self.reader.db.close)

    def snapshot(self):
        with patch("activity.time.time", return_value=500):
            return self.reader.snapshot()["groups"]

    def test_resumed_child_keeps_parent_visible_without_counting_the_idle_gap(self):
        (group,) = self.snapshot()
        self.assertTrue(group["live"])
        parent, child = group["rows"]
        self.assertEqual(parent["s"], "done")
        self.assertEqual(child["s"], "working")
        self.assertEqual(child["previous"], 10)
        self.assertNotIn("used", child)
        with self.writer:
            self.writer.execute(
                "UPDATE hist.thread_turns SET status='completed',completed_at=500,duration_ms=10000 WHERE thread_id='child' AND rollout_ordinal=1"
            )
        (group,) = self.snapshot()
        self.assertFalse(group["live"])
        self.assertEqual(group["rows"][1]["seconds"], 20)

    def test_context_survives_long_output_and_ignores_incomplete_tail(self):
        event = {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "model_context_window": 400000,
                    "last_token_usage": {"total_tokens": 8321},
                    "total_token_usage": {"total_tokens": 1234567},
                },
            },
        }
        self.path.write_text(
            json.dumps(event, separators=(",", ":")) + "\n" + "x" * 80000 + '\n{"type":'
        )
        row = self.snapshot()[0]["rows"][0]
        self.assertEqual((row["used"], row["limit"]), (8321, 400000))
        self.path.write_text(
            '{"type":"event_msg","payload":{"type":"context_compacted"}}\n'
        )
        self.assertIsNone(self.snapshot()[0]["rows"][0]["used"])

    def test_hover_is_scoped_and_excludes_chat_and_tool_output(self):
        def insert(thread, phase, text):
            item = json.dumps(dict(phase=phase, text=text))
            self.writer.execute(
                "INSERT INTO hist.thread_items VALUES (?,1,'agentMessage',?)",
                (thread, item),
            )

        with self.writer:
            insert("child", "final_answer", "Finished")
            insert("unrelated", "commentary", "Not for this account")
            self.writer.execute(
                "INSERT INTO hist.thread_items VALUES ('child',0,'commandExecution','{}')"
            )
        self.assertNotIn("Finished", json.dumps(self.snapshot()))
        self.assertIsNone(self.reader.describe("unrelated"))
        self.assertEqual(
            self.reader.describe("child"), {"label": "Result", "text": "Finished"}
        )
        with self.writer:
            insert("child", "commentary", "Checking [docs](https://example.com)")
        self.assertEqual(
            self.reader.describe("child"),
            {"label": "Progress", "text": "Checking docs"},
        )

    def test_only_current_account_and_no_database_writes(self):
        self.assertEqual([g["id"] for g in self.snapshot()], [ROOT])
        with self.assertRaises(sqlite3.OperationalError):
            self.reader.db.execute("UPDATE threads SET name='changed'")


if __name__ == "__main__":
    unittest.main()
