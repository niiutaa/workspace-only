"""A stand-in for the Anthropic API on localhost, so tests can drive the real Claude Code.

A prompt containing `WO-SCRIPT:<name>` makes the "model" call the scripted tools one at a time.
Nothing leaves this computer and no real key is used.
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TEST_KEY = "test-key-not-real"


class FakeApi:
    def __init__(self, scripts):
        self.scripts = scripts  # name -> [(tool, input), ...]
        self.bodies, self.results, self.replies = [], {}, 0
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                self.reply_json({})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/v1/responses"):  # Codex
                    api.record_responses(body)
                    return self.reply_events(api.next_item(body))
                if "count_tokens" in self.path:
                    return self.reply_json({"input_tokens": 1})
                if "/v1/messages" not in self.path:
                    return self.reply_json({})
                api.record(body)
                self.reply_message(body, api.next_block(body))

            def reply_events(self, item):
                usage = {"input_tokens": 1, "input_tokens_details": None, "output_tokens": 1,
                         "output_tokens_details": None, "total_tokens": 2}
                api.replies += 1
                response = "resp_%d" % api.replies
                self.send_events([
                    {"type": "response.created", "response": {"id": response}},
                    {"type": "response.output_item.done", "item": item},
                    {"type": "response.completed",
                     "response": {"id": response, "usage": usage}},
                ])

            def send_events(self, events):
                data = "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e))
                               for e in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def reply_json(self, value):
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def reply_message(self, body, block):
                stop = "tool_use" if block["type"] == "tool_use" else "end_turn"
                usage = {"input_tokens": 1, "output_tokens": 1}
                api.replies += 1
                message = {"id": "msg_test_%d" % api.replies, "type": "message", "role": "assistant",
                           "model": body["model"], "content": [], "stop_reason": None,
                           "stop_sequence": None, "usage": usage}
                if not body.get("stream"):
                    message.update(content=[block], stop_reason=stop)
                    return self.reply_json(message)
                if block["type"] == "tool_use":
                    start = dict(block, input={})
                    delta = {"type": "input_json_delta",
                             "partial_json": json.dumps(block["input"])}
                else:
                    start = {"type": "text", "text": ""}
                    delta = {"type": "text_delta", "text": block["text"]}
                events = [
                    {"type": "message_start", "message": message},
                    {"type": "content_block_start", "index": 0, "content_block": start},
                    {"type": "content_block_delta", "index": 0, "delta": delta},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "usage": usage,
                     "delta": {"stop_reason": stop, "stop_sequence": None}},
                    {"type": "message_stop"},
                ]
                self.send_events(events)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def record(self, body):
        self.bodies.append(json.dumps(body))
        for message in body.get("messages", []):
            content = message.get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_result":
                    text = block.get("content")
                    if isinstance(text, list):
                        text = " ".join(str(part.get("text", "")) for part in text)
                    self.results[block["tool_use_id"]] = (bool(block.get("is_error")), str(text))

    def record_responses(self, body):
        self.bodies.append(json.dumps(body))
        for item in body.get("input", []):
            if item.get("type") in ("function_call_output", "custom_tool_call_output"):
                output = item.get("output")
                self.results[item["call_id"]] = (False, output if isinstance(output, str)
                                                 else json.dumps(output))

    def next_item(self, body):
        """The next scripted Codex call. The newest user message naming a script picks it."""
        items = body.get("input", [])
        name = None
        for item in items:
            if item.get("role") == "user" or item.get("type") == "agent_message":
                found = re.findall(r"WO-SCRIPT:(\w+)", json.dumps(item))
                name = found[-1] if found else name
        if name:
            step = sum(str(i.get("call_id", "")).startswith("toolu_%s_" % name)
                       for i in items if i.get("type") in ("function_call", "custom_tool_call"))
            script = self.scripts.get(name, [])
            if step < len(script):
                entry = script[step]
                tool, data = entry() if callable(entry) else entry
                call = "toolu_%s_%d" % (name, step)
                namespace, _, short = tool.rpartition(".")
                if isinstance(data, str):  # apply_patch and code mode take plain text
                    item = {"type": "custom_tool_call", "call_id": call, "name": short,
                            "input": data}
                    if namespace:
                        item["namespace"] = namespace
                    return item
                item = {"type": "function_call", "call_id": call, "name": short,
                        "arguments": json.dumps(data)}
                if namespace:
                    item["namespace"] = namespace
                return item
        return {"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "done"}]}

    def next_block(self, body):
        messages = body.get("messages", [])
        found = re.search(r"WO-SCRIPT:(\w+)", json.dumps(messages[:1]))
        if found and body.get("tools"):
            name = found.group(1)
            step = sum(
                b.get("type") == "tool_use" for m in messages
                if m["role"] == "assistant" and isinstance(m["content"], list)
                for b in m["content"])
            script = self.scripts.get(name, [])
            if step < len(script):
                entry = script[step]
                tool, data = entry() if callable(entry) else entry
                return {"type": "tool_use", "id": "toolu_%s_%d" % (name, step),
                        "name": tool, "input": data}
        return {"type": "text", "text": "done"}

    def result(self, name, step):
        """(is_error, text) of a scripted call, or None if Claude Code never ran it."""
        return self.results.get("toolu_%s_%d" % (name, step))
