#!/usr/bin/env python3
"""Experiment 001 measurement proxy: one instance per model, in front of vLLM.

Every agent harness reaches the model only through this proxy, so both harnesses get identical
decoding and identical measurement.

Responsibilities, one class each:
  SamplingPolicy  removes every harness-controlled decoding field and sets the model's pinned
                  values; clamps max_tokens; forces n=1 and stream usage. Logs what the harness
                  asked for and a hash of the effective generation config.
  SSEReader       splits the upstream byte stream into complete SSE events (multi-line data,
                  CRLF or LF), while the raw bytes are forwarded to the client unchanged.
  Reassembler     rebuilds per-choice content, reasoning and tool calls from stream events.
  Recorder        a bounded queue plus a single writer task (file I/O in a worker thread).
                  Logging never blocks or fails a response; drops are counted and reported.
  Proxy           authenticates the client token, allows only /v1/chat/completions (measured) and
                  GET /v1/models, forwards upstream status, headers and body unchanged except for
                  hop-by-hop headers, and always writes exactly one record per exchange, including
                  partial streams, client disconnects and upstream failures.

Record fields: xid, utc_start, tag, client_ip, client_port, effective_gen_sha256, original_params,
request, upstream_status, outcome (completed | client_disconnected | upstream_error |
upstream_eof_without_done | upstream_http_error), saw_done, ttfb_ms, total_ms, usage,
response (non-stream body, or reassembled stream), raw_events (stream only).
"""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone

from aiohttp import ClientSession, ClientTimeout, web

MAX_TOKENS_CAP = 8192
QUEUE_MAX = 10000
HOP_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "keep-alive",
               "proxy-authenticate", "proxy-authorization", "te", "trailer", "upgrade",
               "accept-encoding", "authorization"}
REQUIRED_SAMPLING = {"temperature", "top_p", "top_k", "min_p", "repetition_penalty", "presence_penalty", "frequency_penalty"}
# Frozen request schema. Only these harness fields reach the model; they are the harness's
# interaction protocol (conversation, tools, stop sequences, output format), not decoding policy.
# Every other field (sampling, penalties, seeds, logprobs, guided/structured decoding, ignore_eos,
# truncation, reasoning switches, vLLM extensions) is removed and its name and value logged.
ALLOWED_KEYS = {"messages", "tools", "tool_choice", "parallel_tool_calls", "stream", "stream_options",
                "stop", "response_format", "user"}
TAG_RE = None  # set from --tag-pattern at startup


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class SamplingPolicy:
    def __init__(self, served_model, pinned):
        self.model = served_model
        self.pinned = dict(pinned)
        self.pinned["n"] = 1
        canonical = json.dumps({"model": served_model, "pinned": self.pinned, "max_tokens_cap": MAX_TOKENS_CAP}, sort_keys=True)
        self.gen_sha256 = hashlib.sha256(canonical.encode()).hexdigest()

    def apply(self, body):
        """Mutates body in place to the frozen schema plus the pinned set; returns what was removed."""
        requested = body.get("max_completion_tokens") or body.get("max_tokens")
        removed = {k: body.pop(k) for k in sorted(set(body) - ALLOWED_KEYS)}
        if body.get("stream_options") is not None:
            removed["stream_options"] = body["stream_options"]
        body["model"] = self.model
        body.update(self.pinned)
        try:
            body["max_tokens"] = min(int(requested), MAX_TOKENS_CAP) if requested else MAX_TOKENS_CAP
        except (TypeError, ValueError):
            body["max_tokens"] = MAX_TOKENS_CAP
        if body.get("stream"):
            body["stream_options"] = {"include_usage": True}
        else:
            body.pop("stream_options", None)
        return removed

    def effective(self, body):
        """The decoding-relevant values actually sent upstream for this exchange, and their hash."""
        eff = {k: body.get(k) for k in sorted(set(self.pinned) | {"model", "max_tokens", "stream_options", "stop", "response_format"})}
        return eff, hashlib.sha256(json.dumps(eff, sort_keys=True).encode()).hexdigest()


class SSEReader:
    """Byte-level SSE event splitter. Newlines are normalised only on the concatenated buffer, and a
    trailing CR is held back until the next chunk, so a CRLF split across network chunks is handled.
    feed() returns (raw_event_text, data_payload_or_None) for each complete event."""

    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += data
        hold = b""
        if self.buf.endswith(b"\r"):
            self.buf, hold = self.buf[:-1], b"\r"
        text = self.buf.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        events = []
        while b"\n\n" in text:
            raw, text = text.split(b"\n\n", 1)
            s = raw.decode("utf-8", "replace")
            data_lines = [ln[5:][1:] if ln[5:].startswith(" ") else ln[5:] for ln in s.split("\n") if ln.startswith("data:")]
            events.append((s, "\n".join(data_lines) if data_lines else None))
        self.buf = text + hold
        return events

    def flush(self):
        """At EOF a held CR is a line end (bare-CR framing); complete any event it terminates."""
        if self.buf.endswith(b"\r"):
            self.buf = self.buf[:-1] + b"\n"
        return self.feed(b"") if b"\n\n" in self.buf.replace(b"\r", b"\n") else []

    def leftover(self):
        return self.buf.decode("utf-8", "replace")


class Reassembler:
    def __init__(self):
        self.choices = {}
        self.usage = None
        self.saw_done = False
        self.parse_errors = 0

    def add(self, data):
        if data == "[DONE]":
            self.saw_done = True
            return
        try:
            ev = json.loads(data)
        except ValueError:
            self.parse_errors += 1
            return
        if ev.get("usage"):
            self.usage = ev["usage"]
        for ch in ev.get("choices") or []:
            st = self.choices.setdefault(ch.get("index", 0), {"role": None, "content": [], "reasoning": [], "tool_calls": {}, "finish_reason": None})
            d = ch.get("delta") or {}
            st["role"] = d.get("role") or st["role"]
            if d.get("content"):
                st["content"].append(d["content"])
            r = d.get("reasoning_content") if d.get("reasoning_content") is not None else d.get("reasoning")
            if r:
                st["reasoning"].append(r)
            for tc in d.get("tool_calls") or []:
                slot = st["tool_calls"].setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["arguments"] += fn.get("arguments") or ""
            st["finish_reason"] = ch.get("finish_reason") or st["finish_reason"]

    def result(self):
        return {str(i): {"role": c["role"], "content": "".join(c["content"]), "reasoning": "".join(c["reasoning"]),
                         "tool_calls": [c["tool_calls"][k] for k in sorted(c["tool_calls"])], "finish_reason": c["finish_reason"]}
                for i, c in sorted(self.choices.items())}


class Recorder:
    """Single writer. The log is opened in the constructor, so a bad path aborts startup. Serialisation
    and the full write loop run in a worker thread. Every drop or write failure is appended
    synchronously to a separate health file, so a block's validity (zero drops) can be checked
    afterwards. If the writer task dies, healthy() turns false and the proxy refuses new exchanges."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        self.health_path = path + ".health"
        self.q = asyncio.Queue(maxsize=QUEUE_MAX)
        self.dropped = 0
        self.task = None

    def healthy(self):
        return self.task is not None and not self.task.done()

    def note(self, kind, **kw):
        self.dropped += 1
        line = json.dumps({"utc": utc_now(), "kind": kind, "total_dropped": self.dropped, **kw}) + "\n"
        with open(self.health_path, "a") as f:
            f.write(line)
        print(line.strip(), file=sys.stderr, flush=True)

    async def start(self, _app):
        self.task = asyncio.create_task(self.run())

    async def stop(self, _app):
        await self.q.put(None)
        await self.task
        os.close(self.fd)

    def submit(self, rec):
        try:
            self.q.put_nowait(rec)
        except asyncio.QueueFull:
            self.note("queue_full", xid=rec.get("xid"), tag=rec.get("tag"))

    def _write(self, rec):
        data = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
        view = memoryview(data)
        while view:
            n = os.write(self.fd, view)
            view = view[n:]

    async def barrier(self):
        """Resolves once every record queued before this call has been written (or noted as failed)."""
        fut = asyncio.get_running_loop().create_future()
        await self.q.put(fut)  # blocking put: a barrier is never dropped
        return await fut

    async def run(self):
        loop = asyncio.get_running_loop()
        written = 0
        while True:
            rec = await self.q.get()
            if rec is None:
                return
            if isinstance(rec, asyncio.Future):
                rec.set_result({"written": written, "dropped": self.dropped})
                continue
            try:
                await loop.run_in_executor(None, self._write, rec)
                written += 1
            except Exception as e:  # never silent: recorded in the health file
                self.note("write_failed", xid=rec.get("xid"), tag=rec.get("tag"), error=f"{type(e).__name__}: {e}")


class Proxy:
    def __init__(self, a):
        self.upstream = a.upstream.rstrip("/")
        with open(a.models_file) as f:
            spec = json.load(f)[a.model_key]
        sampling = spec.get("sampling")
        if not isinstance(sampling, dict) or set(sampling) != REQUIRED_SAMPLING or spec["served"] != a.served_model:
            raise SystemExit(f"models.json entry {a.model_key} is not frozen or does not match --served-model")
        self.policy = SamplingPolicy(a.served_model, sampling)
        with open(a.key_file) as f:
            self.upstream_key = f.read().strip()
        with open(a.client_token_file) as f:
            self.client_token = f.read().strip()
        self.recorder = Recorder(a.log)
        self.session = None
        self.tag_re = None

    async def start(self, _app):
        self.session = ClientSession(timeout=ClientTimeout(total=None, connect=10, sock_read=1800), auto_decompress=False)

    async def stop(self, _app):
        await self.session.close()

    def authorised(self, request):
        auth = request.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return bool(self.client_token) and hmac.compare_digest(token, self.client_token)

    def upstream_headers(self, request):
        h = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
        h["Authorization"] = f"Bearer {self.upstream_key}"
        h["Accept-Encoding"] = "identity"  # no compression upstream, so bytes and headers pass through as-is
        return h

    @staticmethod
    def downstream_headers(up):
        return {k: v for k, v in up.headers.items() if k.lower() not in HOP_HEADERS}

    async def models(self, request):
        if not self.authorised(request):
            return web.json_response({"error": {"message": "unauthorised"}}, status=401)
        async with self.session.get(self.upstream + "/v1/models", headers=self.upstream_headers(request)) as up:
            return web.Response(body=await up.read(), status=up.status, headers=self.downstream_headers(up))

    async def barrier(self, request):
        if not self.authorised(request):
            return web.json_response({"error": {"message": "unauthorised"}}, status=401)
        if not self.recorder.healthy():
            return web.json_response({"error": {"message": "recorder down"}}, status=503)
        return web.json_response(await self.recorder.barrier())

    async def reject(self, request):
        self.recorder.submit({"xid": uuid.uuid4().hex, "utc_start": utc_now(), "client_ip": request.remote,
                              "path": request.path, "method": request.method, "outcome": "rejected_route"})
        return web.json_response({"error": {"message": "route not allowed in this experiment"}}, status=404)

    async def chat(self, request):
        xid = uuid.uuid4().hex
        m0 = time.monotonic()
        peer = request.transport.get_extra_info("peername") if request.transport else None
        tag = request.match_info.get("tag")
        rec = {"xid": xid, "utc_start": utc_now(), "tag": tag, "client_ip": request.remote,
               "client_port": peer[1] if peer else None, "policy_sha256": self.policy.gen_sha256}
        if not self.recorder.healthy():
            print("proxy: recorder is down; refusing exchange", file=sys.stderr, flush=True)
            return web.json_response({"error": {"message": "measurement recorder unavailable"}}, status=503)
        if not self.authorised(request):
            rec["outcome"] = "unauthorised"
            self.recorder.submit(rec)
            return web.json_response({"error": {"message": "unauthorised"}}, status=401)
        if not (tag and self.tag_re.fullmatch(tag)):
            rec["outcome"] = "bad_tag"
            self.recorder.submit(rec)
            return web.json_response({"error": {"message": "missing or unknown experiment tag"}}, status=403)
        try:
            body = json.loads(await request.read())
            if not isinstance(body, dict):
                raise ValueError("body is not an object")
        except ValueError as e:
            rec["outcome"] = "bad_request"
            rec["error"] = str(e)
            self.recorder.submit(rec)
            return web.json_response({"error": {"message": "invalid JSON body"}}, status=400)
        rec["removed_params"] = self.policy.apply(body)
        rec["effective_params"], rec["effective_sha256"] = self.policy.effective(body)
        rec["request"] = body
        stream = bool(body.get("stream"))
        resp = None
        reasm = Reassembler()
        raw_events = []
        raw_stream = []
        reader = SSEReader()
        try:
            async with self.session.post(self.upstream + "/v1/chat/completions", json=body, headers=self.upstream_headers(request)) as up:
                rec["upstream_status"] = up.status
                if not stream or up.status != 200 or not up.content_type.startswith("text/event-stream"):
                    data = await up.read()
                    rec["ttfb_ms"] = None  # non-streamed: only the full latency is meaningful
                    rec["total_ms"] = round((time.monotonic() - m0) * 1000, 1)
                    try:
                        parsed = json.loads(data)
                    except ValueError:
                        parsed = {"_raw": data.decode("utf-8", "replace")}
                    rec["response"] = parsed
                    rec["usage"] = parsed.get("usage") if isinstance(parsed, dict) else None
                    rec["outcome"] = "completed" if up.status == 200 else "upstream_http_error"
                    return web.Response(body=data, status=up.status, headers=self.downstream_headers(up))
                resp = web.StreamResponse(status=up.status, headers=self.downstream_headers(up))
                await resp.prepare(request)
                async for data in up.content.iter_any():
                    if "ttfb_ms" not in rec:
                        rec["ttfb_ms"] = round((time.monotonic() - m0) * 1000, 1)
                    raw_stream.append(data)
                    for raw, payload in reader.feed(data):
                        raw_events.append(raw)
                        if payload is not None:
                            reasm.add(payload)
                    try:
                        await resp.write(data)
                    except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
                        rec["outcome"] = "client_disconnected"
                        raise
                for raw, payload in reader.flush():
                    raw_events.append(raw)
                    if payload is not None:
                        reasm.add(payload)
                try:
                    await resp.write_eof()
                except (ConnectionResetError, RuntimeError):
                    rec["outcome"] = "client_disconnected"
                    raise
                rec["outcome"] = "completed" if reasm.saw_done else "upstream_eof_without_done"
                return resp
        except asyncio.CancelledError:
            rec.setdefault("outcome", "client_disconnected")
            raise
        except Exception as e:
            rec.setdefault("outcome", "upstream_error")
            rec["error"] = f"{type(e).__name__}: {e}"
            if resp is None or not resp.prepared:
                return web.json_response({"error": {"message": "upstream error", "type": "proxy_upstream_error"}}, status=502)
            return resp  # headers already sent: the stream simply ends; the record says why
        finally:
            rec.setdefault("total_ms", round((time.monotonic() - m0) * 1000, 1))
            if stream and "upstream_status" in rec and rec.get("response") is None:
                rec["saw_done"] = reasm.saw_done
                rec["usage"] = reasm.usage
                rec["response"] = reasm.result()
                rec["raw_events"] = raw_events
                rec["raw_stream"] = b"".join(raw_stream).decode("utf-8", "replace")
                rec["sse_parse_errors"] = reasm.parse_errors
                if reader.leftover():
                    rec["sse_leftover"] = reader.leftover()
            self.recorder.submit(rec)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--listen-host", required=True)
    p.add_argument("--listen-port", type=int, required=True)
    p.add_argument("--upstream", required=True)
    p.add_argument("--served-model", required=True)
    p.add_argument("--models-file", required=True, help="frozen configs/models.json")
    p.add_argument("--model-key", required=True, help="key in models.json, e.g. glm47f")
    p.add_argument("--log", required=True)
    p.add_argument("--key-file", required=True, help="upstream (vLLM) API key")
    p.add_argument("--client-token-file", required=True, help="token harnesses must present")
    p.add_argument("--tag-pattern", required=True, help="regex every chat tag must fully match, e.g. x001-glm47f-(freehand|opencode|freehandplus)-(smoke|pilot|ext|p2|p3|p4)-s[0-9]+-r[0-9]+-a[0-9]+-e[12]")
    a = p.parse_args()
    px = Proxy(a)
    px.tag_re = re.compile(a.tag_pattern)
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.on_startup.append(px.start)
    app.on_startup.append(px.recorder.start)
    app.on_cleanup.append(px.stop)
    app.on_cleanup.append(px.recorder.stop)
    # Every exchange must carry a per-attempt tag (/t/<tag>/v1/...) matching --tag-pattern; untagged
    # chat requests reach chat() with tag=None and are refused (403), so nothing unmeasured gets through.
    app.router.add_post("/t/{tag:[A-Za-z0-9._-]{1,80}}/v1/chat/completions", px.chat)
    app.router.add_get("/t/{tag:[A-Za-z0-9._-]{1,80}}/v1/models", px.models)
    app.router.add_post("/v1/chat/completions", px.chat)
    app.router.add_get("/v1/models", px.models)
    app.router.add_post("/x001/barrier", px.barrier)
    app.router.add_route("*", "/{tail:.*}", px.reject)
    print(f"x001 proxy model={a.served_model} gen_sha256={px.policy.gen_sha256} pinned={json.dumps(px.policy.pinned, sort_keys=True)}", flush=True)
    web.run_app(app, host=a.listen_host, port=a.listen_port, access_log=None)


if __name__ == "__main__":
    main()
