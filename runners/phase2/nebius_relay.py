#!/usr/bin/env python3
"""nebius_relay.py: local stdlib Anthropic Messages -> OpenAI Chat Completions relay.

Lets `claude -p` inside `bwrap` run open-weight coding models served by Nebius Token
Factory (`https://api.tokenfactory.nebius.com/v1`) while keeping the exact same
harness contract as the Claude runs.

Modes:
  --selftest        Offline unit tests ($0, zero network).
  --list-models     Fetch active model IDs from provider using env var or key file.
  --serve           Listen on 127.0.0.1:PORT for POST /v1/messages and /v1/messages/count_tokens.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_UPSTREAM = "https://api.tokenfactory.nebius.com/v1"


def resolve_api_key(api_key_env: str = "NEBIUS_API_KEY", api_key_file: str | None = None) -> str:
    """Read API key from env first, then optional file path. Never prints the key."""
    if api_key_env:
        val = os.environ.get(api_key_env, "").strip()
        if val:
            return val
    if api_key_file:
        p = Path(os.path.expanduser(api_key_file))
        if p.is_file():
            val = p.read_text(encoding="utf-8", errors="replace").strip()
            if val:
                return val
    return ""


def _flatten_system(system: Any) -> str:
    if not system:
        return ""
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        parts = []
        for blk in system:
            if isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(blk.get("text", ""))
            elif isinstance(blk, str):
                parts.append(blk)
        return "\n\n".join(p for p in parts if p)
    return str(system)


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(blk.get("text", ""))
            elif isinstance(blk, str):
                parts.append(blk)
        return "\n".join(p for p in parts if p)
    return "" if content is None else str(content)


def _uses_max_completion_tokens(model: str) -> bool:
    bare = model.rsplit("/", 1)[-1].lower()
    return bare.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


def anthropic_to_openai(
    req: dict[str, Any],
    model_map: dict[str, str] | None = None,
    extra_store: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Translate an Anthropic /v1/messages request into an OpenAI /v1/chat/completions payload."""
    model_map = model_map or {}
    req_model = str(req.get("model") or "")
    upstream_model = model_map.get(req_model, model_map.get("*", req_model))

    messages: list[dict[str, Any]] = []
    sys_text = _flatten_system(req.get("system"))
    if sys_text:
        messages.append({"role": "system", "content": sys_text})

    for msg in req.get("messages") or []:
        role = msg.get("role", "user")
        content = msg.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            messages.append({"role": role, "content": ""})
            continue

        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for blk in content:
                btype = blk.get("type")
                if btype == "text":
                    text_parts.append(blk.get("text", ""))
                elif btype == "tool_use":
                    tc_id = blk.get("id") or f"call_{uuid.uuid4().hex[:12]}"
                    tc_entry: dict[str, Any] = {
                        "id": tc_id,
                        "type": "function",
                        "function": {
                            "name": blk.get("name", ""),
                            "arguments": json.dumps(blk.get("input") or {}),
                        },
                    }
                    if extra_store and tc_id in extra_store:
                        tc_entry["extra_content"] = extra_store[tc_id]
                    tool_calls.append(tc_entry)
            out_msg: dict[str, Any] = {"role": "assistant"}
            if text_parts:
                out_msg["content"] = "\n".join(text_parts)
            elif tool_calls:
                out_msg["content"] = None
            else:
                out_msg["content"] = ""
            if tool_calls:
                out_msg["tool_calls"] = tool_calls
            messages.append(out_msg)
        else:
            # user message: emit tool_result blocks as separate role=tool messages, plus any text
            text_parts = []
            for blk in content:
                btype = blk.get("type")
                if btype == "tool_result":
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": blk.get("tool_use_id", ""),
                            "content": _content_to_text(blk.get("content")),
                        }
                    )
                elif btype == "text":
                    text_parts.append(blk.get("text", ""))
            if text_parts:
                messages.append({"role": "user", "content": "\n".join(text_parts)})

    payload: dict[str, Any] = {
        "model": upstream_model,
        "messages": messages,
        "stream": False,
    }
    is_gpt5_like = _uses_max_completion_tokens(upstream_model)
    if req.get("max_tokens") is not None:
        if is_gpt5_like:
            payload["max_completion_tokens"] = int(req["max_tokens"])
        else:
            payload["max_tokens"] = int(req["max_tokens"])
    if req.get("temperature") is not None:
        payload["temperature"] = float(req["temperature"])
    if req.get("stop_sequences") and not is_gpt5_like:
        payload["stop"] = list(req["stop_sequences"])

    tools_in = req.get("tools") or []
    if tools_in:
        tools_out = []
        for t in tools_in:
            tools_out.append(
                {
                    "type": "function",
                    "function": {
                        "name": t.get("name", ""),
                        "description": t.get("description", ""),
                        "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                    },
                }
            )
        payload["tools"] = tools_out
    return payload


def openai_to_anthropic(
    resp: dict[str, Any],
    requested_model: str,
    extra_store: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Translate an OpenAI /v1/chat/completions JSON response into Anthropic Messages JSON."""
    choice = (resp.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    finish = choice.get("finish_reason") or "stop"
    blocks: list[dict[str, Any]] = []

    text = msg.get("content")
    if isinstance(text, str) and text:
        blocks.append({"type": "text", "text": text})

    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        except json.JSONDecodeError:
            parsed = {"_raw": raw_args}
        tc_id = tc.get("id") or f"toolu_{uuid.uuid4().hex[:12]}"
        if extra_store is not None and tc.get("extra_content") is not None:
            extra_store[tc_id] = tc["extra_content"]
        blocks.append(
            {
                "type": "tool_use",
                "id": tc_id,
                "name": fn.get("name", ""),
                "input": parsed if isinstance(parsed, dict) else {"value": parsed},
            }
        )

    if not blocks:
        blocks.append({"type": "text", "text": ""})

    stop_map = {
        "stop": "end_turn",
        "length": "max_tokens",
        "tool_calls": "tool_use",
        "function_call": "tool_use",
        "content_filter": "end_turn",
    }
    usage_in = resp.get("usage") or {}
    usage_out: dict[str, int] = {
        "input_tokens": int(usage_in.get("prompt_tokens") or 0),
        "output_tokens": int(usage_in.get("completion_tokens") or 0),
    }
    pt_details = usage_in.get("prompt_tokens_details")
    if isinstance(pt_details, dict) and pt_details.get("cached_tokens") is not None:
        usage_out["cache_read_input_tokens"] = int(pt_details.get("cached_tokens") or 0)
    has_tool_use = any(b.get("type") == "tool_use" for b in blocks)
    stop_reason = "tool_use" if has_tool_use else stop_map.get(finish, "end_turn")
    return {
        "id": resp.get("id") or f"msg_{uuid.uuid4().hex[:16]}",
        "type": "message",
        "role": "assistant",
        "model": requested_model or resp.get("model") or "unknown",
        "content": blocks,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage_out,
    }


def encode_anthropic_sse(anth_msg: dict[str, Any]) -> bytes:
    """Encode an Anthropic Messages response dict as Anthropic-compatible SSE events."""
    chunks: list[str] = []

    def emit(event: str, data: dict[str, Any]) -> None:
        chunks.append(f"event: {event}\ndata: {json.dumps(data)}\n\n")

    start_msg = dict(anth_msg)
    start_msg["content"] = []
    start_msg["stop_reason"] = None
    start_msg["stop_sequence"] = None
    emit("message_start", {"type": "message_start", "message": start_msg})

    for idx, blk in enumerate(anth_msg.get("content") or []):
        if blk.get("type") == "text":
            emit("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {"type": "text", "text": ""}})
            if blk.get("text"):
                emit(
                    "content_block_delta",
                    {"type": "content_block_delta", "index": idx, "delta": {"type": "text_delta", "text": blk["text"]}},
                )
            emit("content_block_stop", {"type": "content_block_stop", "index": idx})
        elif blk.get("type") == "tool_use":
            emit(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": idx,
                    "content_block": {"type": "tool_use", "id": blk["id"], "name": blk["name"], "input": {}},
                },
            )
            emit(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": idx,
                    "delta": {"type": "input_json_delta", "partial_json": json.dumps(blk.get("input") or {})},
                },
            )
            emit("content_block_stop", {"type": "content_block_stop", "index": idx})

    emit(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": anth_msg.get("stop_reason", "end_turn"), "stop_sequence": None},
            "usage": {"output_tokens": (anth_msg.get("usage") or {}).get("output_tokens", 0)},
        },
    )
    emit("message_stop", {"type": "message_stop"})
    return "".join(chunks).encode("utf-8")


def _parse_model_map(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"Expected SRC=DST in --model-map, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def list_models(upstream: str, api_key_env: str = "NEBIUS_API_KEY", api_key_file: str = "") -> int:
    key = resolve_api_key(api_key_env, api_key_file or None)
    if not key:
        print(f"STOP: no key found in env {api_key_env!r} or file {api_key_file!r}.", file=sys.stderr)
        return 1
    url = upstream.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "divan-relay/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:300]}", file=sys.stderr)
        return 1
    ids = sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))
    print(f"Models ({len(ids)}):")
    for mid in ids:
        print(f"  {mid}")
    return 0


def _make_handler(endpoint: str, api_key: str, model_map: dict[str, str], quiet: bool = False):
    extra_store: dict[str, Any] = {}
    extra_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            if not quiet:
                sys.stderr.write(f"[nebius-relay] {fmt % args}\n")

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path.startswith("/health"):
                self._send_json(200, {"ok": True})
                return
            self._send_json(404, {"error": {"type": "not_found_error", "message": self.path}})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                req = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(400, {"error": {"type": "invalid_request_error", "message": "Invalid JSON"}})
                return

            if self.path.startswith("/v1/messages/count_tokens"):
                approx = max(1, len(json.dumps(req)) // 4)
                self._send_json(200, {"input_tokens": approx})
                return

            if not self.path.startswith("/v1/messages"):
                self._send_json(404, {"error": {"type": "not_found_error", "message": self.path}})
                return

            with extra_lock:
                extra_snapshot = dict(extra_store)
            payload = anthropic_to_openai(req, model_map, extra_store=extra_snapshot)
            upstream_req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "divan-relay/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(upstream_req, timeout=180) as r:
                    up_json = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err_txt = e.read().decode("utf-8", errors="replace")[:500]
                self._send_json(e.code, {"type": "error", "error": {"type": "api_error", "message": err_txt}})
                return
            except Exception as e:
                self._send_json(502, {"type": "error", "error": {"type": "api_error", "message": str(e)[:300]}})
                return

            with extra_lock:
                anth = openai_to_anthropic(up_json, str(req.get("model") or payload["model"]), extra_store=extra_store)
            if req.get("stream"):
                sse = encode_anthropic_sse(anth)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(sse)))
                self.end_headers()
                self.wfile.write(sse)
            else:
                self._send_json(200, anth)

    return Handler


def start_relay_thread(
    upstream: str, api_key: str, model_map: dict[str, str], quiet: bool = True
) -> tuple[ThreadingHTTPServer, int]:
    """Start a localhost-only relay on an ephemeral port in a daemon thread."""
    endpoint = upstream.rstrip("/") + "/chat/completions"
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(endpoint, api_key, model_map, quiet=quiet))
    port = int(server.server_address[1])
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, port


def serve(
    port: int,
    upstream: str,
    model_map: dict[str, str],
    api_key_env: str = "NEBIUS_API_KEY",
    api_key_file: str = "",
) -> int:
    key = resolve_api_key(api_key_env, api_key_file or None)
    if not key:
        print(f"STOP: no key found in env {api_key_env!r} or file {api_key_file!r}.", file=sys.stderr)
        return 1
    endpoint = upstream.rstrip("/") + "/chat/completions"
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(endpoint, key, model_map, quiet=False))
    print(f"nebius_relay listening on http://127.0.0.1:{port} -> {endpoint} (map={model_map})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def selftest() -> int:
    # 1. Request translation: system block list + tool_use + tool_result + tools schema
    anth_req = {
        "model": "claude-sonnet-5-6",
        "max_tokens": 512,
        "system": [{"type": "text", "text": "Follow AGENTS.md."}],
        "tools": [
            {
                "name": "Bash",
                "description": "Run a command",
                "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}},
            }
        ],
        "messages": [
            {"role": "user", "content": "Check git status"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Checking."},
                    {"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "git status"}},
                ],
            },
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "clean"}],
            },
        ],
    }
    oai = anthropic_to_openai(anth_req, {"*": "Qwen/Qwen3-Coder"})
    assert oai["model"] == "Qwen/Qwen3-Coder"
    assert oai["messages"][0] == {"role": "system", "content": "Follow AGENTS.md."}
    assert oai["messages"][2]["tool_calls"][0]["function"]["name"] == "Bash"
    assert oai["messages"][3] == {"role": "tool", "tool_call_id": "tu_1", "content": "clean"}
    assert oai["tools"][0]["function"]["name"] == "Bash"

    # 2. Response translation: text + tool_call + usage
    oai_resp = {
        "id": "chatcmpl-test",
        "model": "Qwen/Qwen3-Coder",
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "Running check.",
                    "tool_calls": [
                        {
                            "id": "call_9",
                            "type": "function",
                            "function": {"name": "Bash", "arguments": '{"command": "ls"}'},
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 35},
    }
    anth_resp = openai_to_anthropic(oai_resp, "claude-sonnet-5-6")
    assert anth_resp["stop_reason"] == "tool_use"
    assert anth_resp["content"][0] == {"type": "text", "text": "Running check."}
    assert anth_resp["content"][1]["name"] == "Bash"
    assert anth_resp["content"][1]["input"] == {"command": "ls"}
    assert anth_resp["usage"] == {"input_tokens": 120, "output_tokens": 35}

    # 3. SSE encoding sequence
    sse = encode_anthropic_sse(anth_resp).decode("utf-8")
    for ev in ("message_start", "content_block_start", "content_block_delta", "input_json_delta", "content_block_stop", "message_delta", "message_stop"):
        assert ev in sse, f"missing SSE event {ev}"

    # 4. Pure text stop mapping
    oai_stop = {
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Done."}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    assert openai_to_anthropic(oai_stop, "m")["stop_reason"] == "end_turn"

    # 5. resolve_api_key file fallback (never touches real credentials)
    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tf:
        tf.write("dummy-test-token-value\n")
        tmp_path = tf.name
    try:
        got = resolve_api_key("DIVAN_TEST_UNSET_KEY_XYZ", tmp_path)
        assert got == "dummy-test-token-value"
    finally:
        os.unlink(tmp_path)

    # 6. GPT-5.x / Maritime max_completion_tokens & stop omission
    gpt_req = {
        "model": "claude-sonnet-5-6",
        "max_tokens": 256,
        "stop_sequences": ["END"],
        "messages": [{"role": "user", "content": "hi"}],
    }
    oai_gpt = anthropic_to_openai(gpt_req, model_map={"*": "gpt-5.4-mini"})
    assert oai_gpt.get("max_completion_tokens") == 256
    assert "max_tokens" not in oai_gpt
    assert "stop" not in oai_gpt

    # 7. Gemini extra_content (thought_signature) capture & replay + tool_use stop_reason guard
    extra_sig = {"google": {"thought_signature": "sig_test_123"}}
    oai_gem = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_sig_1",
                            "type": "function",
                            "function": {"name": "Bash", "arguments": '{"command": "pwd"}'},
                            "extra_content": extra_sig,
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
    }
    store: dict[str, Any] = {}
    anth_gem = openai_to_anthropic(oai_gem, "gemini-3.8-flash", extra_store=store)
    assert anth_gem["stop_reason"] == "tool_use"
    assert store.get("call_sig_1") == extra_sig
    replay_req = {
        "model": "gemini-3.8-flash",
        "messages": [
            {"role": "assistant", "content": anth_gem["content"]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_sig_1", "content": "/work/repo"}]},
        ],
    }
    oai_replay = anthropic_to_openai(replay_req, model_map={"*": "gemini-3.8-flash"}, extra_store=store)
    assert oai_replay["messages"][0]["tool_calls"][0].get("extra_content") == extra_sig

    print("nebius_relay selftest: 7/7 ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Local Anthropic -> OpenAI relay for Nebius / HF / Meta.")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    ap.add_argument("--api-key-env", default="NEBIUS_API_KEY")
    ap.add_argument("--api-key-file", default="")
    ap.add_argument("--model-map", action="append", default=[])
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if args.list_models:
        return list_models(args.upstream, args.api_key_env, args.api_key_file)
    if args.serve:
        return serve(args.port, args.upstream, _parse_model_map(args.model_map), args.api_key_env, args.api_key_file)
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
