"""Desktop stdio MCP entrypoint. Session metadata is only returned to the app."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from activity import Reader, sample

URI = "ui://codex-peek/panel-v2.html"
MIME = "text/html;profile=mcp-app"
INFO = {"name": "codex-peek", "version": "0.2.0"}
RESOURCE = {"uri": URI, "mimeType": MIME, "name": "Codex Peek"}
SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}
HINTS = {
    "readOnlyHint": True,
    "openWorldHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
}
TOOLS = [
    {
        "name": "show_activity",
        "title": "Codex Peek",
        "description": "Use this when the user wants to open a local Codex activity panel on their Mac.",
        "inputSchema": SCHEMA,
        "annotations": HINTS,
        "_meta": {
            "ui": {"resourceUri": URI},
            "openai/ui": {"entrypoints": [{"type": "thread"}, {"type": "global"}]},
        },
    },
    {
        "name": "activity_snapshot",
        "title": "Refresh activity",
        "description": "Refresh the read-only local activity view.",
        "inputSchema": SCHEMA,
        "annotations": HINTS,
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "activity_note",
        "title": "Subagent update",
        "description": "Show a short task update for the selected subagent.",
        "inputSchema": {
            "type": "object",
            "properties": {"thread": {"type": "string"}},
            "required": ["thread"],
            "additionalProperties": False,
        },
        "annotations": HINTS,
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]
reader = None


def respond(method, args):
    global reader
    if method == "initialize":
        version = args.get("protocolVersion")
        return {
            "protocolVersion": version
            if version in ("2025-03-26", "2025-06-18", "2025-11-25")
            else "2025-11-25",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": INFO,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "resources/list":
        return {"resources": [RESOURCE]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read" and args.get("uri") == URI:
        html = (ROOT / "panel.html").read_text()
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": MIME,
                    "text": html,
                    "_meta": {
                        "ui": {
                            "csp": {"connectDomains": [], "resourceDomains": []},
                            "prefersBorder": False,
                        }
                    },
                }
            ]
        }
    if method == "tools/call" and args.get("name") == "activity_note":
        thread = args["arguments"]["thread"]
        return {
            "content": [],
            "_meta": {"note": reader.describe(thread) if reader else None},
        }
    if method == "tools/call" and not args.get("arguments"):
        if args.get("name") == "show_activity":
            return {
                "content": [{"type": "text", "text": "Codex Peek opened."}],
                "structuredContent": {"view": "activity"},
            }
        if args.get("name") == "activity_snapshot":
            if reader is None:
                reader = Reader()
            return {"content": [], "_meta": {"activity": sample(reader)}}
    raise KeyError


for line in sys.stdin:
    msg = {}
    try:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        response = {"result": respond(msg.get("method"), msg.get("params") or {})}
    except (ValueError, KeyError, TypeError, AttributeError):
        response = {"error": {"code": -32602, "message": "Unsupported request"}}
    except Exception:
        response = {
            "error": {"code": -32603, "message": "Local session index unavailable"}
        }
    print(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                **response,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
