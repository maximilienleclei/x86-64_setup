#!/usr/bin/env python3
"""A stand-in for `pi --mode rpc` (tests/test_pi_remote.py): answers a few
commands with the records Pi sends. Its arguments are recorded in
$FAKE_PI_LOG with every command it receives."""
import json
import os
import sys


def out(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


def log(entry):
    with open(os.environ["FAKE_PI_LOG"], "a") as file:
        file.write(json.dumps(entry) + "\n")


def assistant(content, stop="stop"):
    return {"role": "assistant", "content": content, "stopReason": stop}


log({"argv": sys.argv[1:], "approver": os.environ.get("PI_APPROVER")})
running = False
queue = []
for line in sys.stdin:
    command = json.loads(line)
    log(command)
    kind = command.get("type")
    if kind == "set_model":
        out({"type": "extension_ui_request", "id": "s1", "method": "setStatus", "statusKey": "llm",
             "statusText": "loading " + command["modelId"]})
        out({"type": "response", "command": "set_model", "success": True})
    elif kind == "prompt" and command["message"] == "fail":
        out({"type": "response", "command": "prompt", "success": False, "error": "no model"})
    elif kind == "prompt" and command["message"] == "ask":
        out({"type": "extension_ui_request", "id": "q1", "method": "confirm", "title": "Sure?"})
    elif kind == "prompt" and running:
        queue.append(command["message"])  # steered: held until the step ends
        out({"type": "queue_update", "steering": queue, "followUp": []})
    elif kind == "prompt":
        user = {"role": "user", "content": command["message"]}
        out({"type": "extension_ui_request", "id": "s2", "method": "setStatus", "statusKey": "llm"})
        out({"type": "agent_start"})
        out({"type": "message_start", "message": user})
        out({"type": "message_end", "message": user})
        out({"type": "message_start", "message": assistant([], "pending")})
        out({"type": "message_update", "assistantMessageEvent": {"type": "thinking_start", "contentIndex": 0}})
        out({"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "contentIndex": 0, "delta": "Hmm"}})
        out({"type": "message_update", "assistantMessageEvent": {"type": "text_start", "contentIndex": 1}})
        out({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "contentIndex": 1, "delta": "Listing"}})
        if command["message"] == "slow":
            running = True
            continue  # streaming until aborted
        call = {"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "ls"}}
        content = [{"type": "thinking", "thinking": "Hmm"}, {"type": "text", "text": "Listing"}, call]
        out({"type": "message_end", "message": assistant(content, "toolUse")})
        out({"type": "tool_execution_start", "toolCallId": "c1", "toolName": "bash", "args": {"command": "ls"}})
        out({"type": "tool_execution_end", "toolCallId": "c1", "toolName": "bash", "isError": False,
             "result": {"content": [{"type": "text", "text": "a.txt"}]}})
        out({"type": "message_end", "message": {"role": "toolResult", "toolCallId": "c1", "toolName": "bash",
                                                "content": [{"type": "text", "text": "a.txt"}], "isError": False}})
        out({"type": "message_end", "message": assistant([{"type": "text", "text": "One file."}])})
        out({"type": "agent_settled"})
    elif kind == "get_messages":
        out({"type": "response", "command": "get_messages", "success": True, "data": {"messages": [
            {"role": "user", "content": "earlier question"},
            assistant([{"type": "text", "text": "earlier answer"}])]}})
    elif kind == "abort":
        running = False
        out({"type": "message_end", "message": assistant([{"type": "text", "text": "Listing"}], "aborted")})
        for text in queue:  # what was queued is taken in at the end of the step
            out({"type": "message_end", "message": {"role": "user", "content": text}})
        queue = []
        out({"type": "queue_update", "steering": [], "followUp": []})
        out({"type": "agent_settled"})
    elif kind == "extension_ui_response":
        out({"type": "extension_ui_request", "id": "n1", "method": "notify",
             "message": "answered: " + json.dumps(command.get("cancelled"))})
print("Stopping the local model...")
