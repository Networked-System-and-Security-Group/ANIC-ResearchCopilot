#!/usr/bin/env python3
"""ResearchCopilot 模型接口测试（Python 版，只用标准库）

用法（仓库根目录）:
    python3 research-copilot/llm_check.py                  # 读 research-copilot/.env
    python3 research-copilot/llm_check.py -v               # 打印请求/响应原文
    python3 research-copilot/llm_check.py --api anthropic-messages

读取 RC_LLM_BASE_URL / RC_LLM_API_KEY / RC_LLM_MODELS / RC_LLM_API / RC_LLM_MAX_TOKENS，
按项目实际发出的请求测试：基础对话 → 项目同款流式 → 工具调用 → 工具结果回传。
项目同款流式失败时，逐个去掉参数重试，找出网关不接受的参数。
"""
import argparse
import copy
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PONG = "Reply with exactly one word: pong"
TOOL_PROMPT = 'What time is it in Singapore? You must call the get_current_time tool with timezone "Asia/Singapore".'
TOOL_RESULT = "2026-11-14T21:30:00+08:00"
SCHEMA = {"type": "object", "properties": {"timezone": {"type": "string"}}, "required": ["timezone"]}
SYSTEM = "You are a research and coding assistant."
VERBOSE = False
KEY = ""
fails = []


def load_env(path):
    env = {}
    if not os.path.exists(path):
        return env
    with open(path, "rb") as f:
        raw = f.read()
    if b"\r" in raw:
        print("✖ .env 是 Windows 换行(CRLF)，值末尾会多 \\r，key/地址都会出错。修复: sed -i.bak 's/\\r$//' .env")
        fails.append(".env CRLF")
    for line in raw.decode("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.replace("export ", "").strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        else:
            v = v.split(" #")[0].strip()
        env[k] = v
    return env


def mask(s):
    return f"{s[:4]}…{s[-4:]}(长度{len(s)})" if len(s) > 8 else "***"


def show(text):
    return text.replace(KEY, mask(KEY)) if KEY else text


def post(url, headers, body, stream=False, method="POST", timeout=90):
    """返回 (status, text, 耗时秒)；网络错误返回 (None, 错误信息, 耗时)。"""
    data = None if body is None else json.dumps(body).encode()
    h = {"content-type": "application/json", "accept": "text/event-stream" if stream else "application/json",
         "user-agent": "deepseek-harness/0.2.1-alpha.1", **headers}
    if VERBOSE:
        print(f"    → {method} {url}\n      {show(json.dumps(body, ensure_ascii=False)) if body else ''}")
    t0 = time.time()
    try:
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # DNS / 连接 / TLS / 超时
        return None, f"{type(e).__name__}: {getattr(e, 'reason', e)}", time.time() - t0
    if VERBOSE:
        print(f"    ← {status} {show(text[:3000])}")
    return status, text, time.time() - t0


def err_msg(text):
    try:
        j = json.loads(text)
        e = j.get("error", j)
        return e.get("message", json.dumps(e, ensure_ascii=False)) if isinstance(e, dict) else str(e)
    except Exception:
        return ("(返回的是 HTML 网页，地址可能填错)" if "<html" in text.lower() else text[:300]) or "(空响应)"


def explain(status, text):
    if status is None:
        t = text
        if "Name or service not known" in t or "nodename nor servname" in t or "getaddrinfo" in t:
            return "域名解析失败：检查地址拼写/网络/代理(HTTPS_PROXY)"
        if "Connection refused" in t:
            return "连接被拒绝：地址或端口不对，或网关没启动"
        if "timed out" in t:
            return "超时：网络不通/防火墙/需要代理，或模型太慢"
        if "CERTIFICATE_VERIFY_FAILED" in t:
            return "证书校验失败：自签名或内网证书"
        if "WRONG_VERSION_NUMBER" in t:
            return "TLS 错误：端口可能是 http，不是 https"
        return t
    m = err_msg(text)
    tips = {401: "key 无效：检查 RC_LLM_API_KEY（不要带 Bearer、引号、空格）",
            402: "余额不足", 403: "key 无权限/IP 白名单/地区限制",
            404: "路径或模型名不对：openai 格式地址一般以 /v1 结尾；anthropic 格式地址不带 /v1",
            429: "限流或额度用完"}
    tip = tips.get(status, "网关/上游故障" if status >= 500 else "")
    return f"HTTP {status}: {m}" + (f"\n        → {tip}" if tip else "")


def sse_events(text):
    for block in text.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(l[5:].lstrip() for l in block.split("\n") if l.startswith("data:"))
        if data and data != "[DONE]":
            try:
                yield json.loads(data)
            except ValueError:
                pass


# ───────── OpenAI 格式 ─────────
class OpenAI:
    def __init__(s, base, key, max_tokens):
        s.url = base.rstrip("/") + "/chat/completions"
        s.models_url = base.rstrip("/") + "/models"
        s.h = {"authorization": f"Bearer {key}"}
        s.max_tokens = max_tokens
        s.tool_id = "call_test01"

    def basic(s, model):
        return {"model": model, "messages": [{"role": "user", "content": PONG}], "stream": False}

    def basic_text(s, j):
        return (j.get("choices") or [{}])[0].get("message", {}).get("content")

    def project(s, model, kind, prev=None):
        """与项目(pi-ai)实际请求同字段。"""
        msgs = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": PONG if kind == "plain" else TOOL_PROMPT}]
        if kind == "result":
            a = {"role": "assistant", "content": None,
                 "tool_calls": [{"id": prev["id"], "type": "function",
                                 "function": {"name": prev["name"], "arguments": prev["args"]}}]}
            if prev.get("reasoning"):
                a["reasoning_content"] = prev["reasoning"]
            msgs += [a, {"role": "tool", "tool_call_id": prev["id"], "content": TOOL_RESULT}]
        b = {"model": model, "messages": msgs, "stream": True,
             "stream_options": {"include_usage": True}, "store": False,
             "max_completion_tokens": s.max_tokens}
        if kind != "plain":
            b["tools"] = [{"type": "function", "function": {
                "name": "get_current_time", "description": "Get current time in a timezone", "parameters": SCHEMA}}]
        return b

    def parse(s, text):
        out = {"text": "", "reasoning": "", "calls": {}, "finish": None, "n": 0}
        for j in sse_events(text):
            if j.get("error"):
                out["error"] = err_msg(json.dumps(j))
            ch = (j.get("choices") or [None])[0]
            if not ch:
                continue
            out["n"] += 1
            out["finish"] = ch.get("finish_reason") or out["finish"]
            d = ch.get("delta") or {}
            out["text"] += d.get("content") or ""
            out["reasoning"] += d.get("reasoning_content") or ""
            for tc in d.get("tool_calls") or []:
                c = out["calls"].setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                c["id"] = tc.get("id") or c["id"]
                fn = tc.get("function") or {}
                c["name"] = fn.get("name") or c["name"]
                c["args"] += fn.get("arguments") or ""
        if not out.get("error"):
            if out["n"] == 0:
                out["error"] = "没有收到流式数据(网关可能不支持 stream:true)"
            elif not out["finish"]:
                out["error"] = "流没有 finish_reason（项目会报 Stream ended without finish_reason）"
            elif out["finish"] not in ("stop", "length", "tool_calls", "function_call", "end"):
                out["error"] = f"finish_reason={out['finish']}，项目会当作错误"
        out["calls"] = list(out["calls"].values())
        return out

    variants = [
        ("去掉 store", lambda b: b.pop("store", None), "compat.supportsStore: false"),
        ("max_completion_tokens 改成 max_tokens",
         lambda b: b.__setitem__("max_tokens", b.pop("max_completion_tokens")), "compat.maxTokensField: max_tokens"),
        ("去掉 stream_options", lambda b: b.pop("stream_options", None), "compat.supportsUsageInStreaming: false"),
        ("输出上限降到 4096", lambda b: b.__setitem__("max_completion_tokens", 4096), "调小 RC_LLM_MAX_TOKENS"),
    ]
    result_variants = [
        ("assistant content 由 null 改为 \"\"", lambda b: b["messages"][2].__setitem__("content", ""),
         "网关不接受 content: null"),
        ("assistant 补 reasoning_content", lambda b: b["messages"][2].setdefault("reasoning_content", ""),
         "compat.requiresReasoningContentOnAssistantMessages: true"),
    ]


# ───────── Anthropic 格式 ─────────
class Anthropic:
    def __init__(s, base, key, max_tokens):
        s.url = base.rstrip("/") + "/v1/messages"
        s.models_url = base.rstrip("/") + "/v1/models"
        s.h = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        s.max_tokens = max_tokens
        s.tool_id = "toolu_test01"

    def basic(s, model):
        return {"model": model, "max_tokens": 256, "messages": [{"role": "user", "content": PONG}]}

    def basic_text(s, j):
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")

    def project(s, model, kind, prev=None):
        msgs = [{"role": "user", "content": [{"type": "text", "text": PONG if kind == "plain" else TOOL_PROMPT}]}]
        if kind == "result":
            msgs += [{"role": "assistant", "content": [{"type": "tool_use", "id": prev["id"], "name": prev["name"],
                                                        "input": json.loads(prev["args"] or "{}")}]},
                     {"role": "user", "content": [{"type": "tool_result", "tool_use_id": prev["id"],
                                                   "content": TOOL_RESULT}]}]
        b = {"model": model, "messages": msgs, "max_tokens": s.max_tokens, "stream": True,
             "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}]}
        if kind != "plain":
            b["tools"] = [{"name": "get_current_time", "description": "Get current time in a timezone",
                           "input_schema": SCHEMA, "cache_control": {"type": "ephemeral"}}]
        return b

    def parse(s, text):
        out = {"text": "", "reasoning": "", "calls": [], "finish": None, "n": 0}
        blocks = {}
        for j in sse_events(text):
            out["n"] += 1
            t = j.get("type")
            if t == "error" or j.get("error"):
                out["error"] = err_msg(json.dumps(j))
            elif t == "content_block_start":
                cb = j.get("content_block", {})
                blocks[j.get("index", 0)] = {"type": cb.get("type"), "id": cb.get("id", ""),
                                             "name": cb.get("name", ""), "args": ""}
            elif t == "content_block_delta":
                d = j.get("delta", {})
                out["text"] += d.get("text", "")
                out["reasoning"] += d.get("thinking", "")
                if d.get("type") == "input_json_delta":
                    blocks.setdefault(j.get("index", 0), {"type": "tool_use", "id": "", "name": "", "args": ""})
                    blocks[j.get("index", 0)]["args"] += d.get("partial_json", "")
            elif t == "message_delta":
                out["finish"] = (j.get("delta") or {}).get("stop_reason") or out["finish"]
        out["calls"] = [b for b in blocks.values() if b["type"] == "tool_use"]
        if not out.get("error"):
            if out["n"] == 0:
                out["error"] = "没有收到流式数据(网关可能不支持 stream:true)"
            elif not out["finish"]:
                out["error"] = "流没有 stop_reason，提前结束"
        return out

    variants = [
        ("去掉 cache_control",
         lambda b: [x.pop("cache_control", None) for x in b.get("system", []) + b.get("tools", [])],
         "llm-pi-ai 路由加 cacheRetention: none，或改用 OpenAI 格式"),
        ("max_tokens 降到 4096", lambda b: b.__setitem__("max_tokens", 4096), "调小 RC_LLM_MAX_TOKENS"),
        ("system 改成字符串", lambda b: b.__setitem__("system", SYSTEM), "网关只接受字符串 system，建议改用 OpenAI 格式"),
    ]
    result_variants = []


def step(name, ok, detail):
    print(f"{'✔' if ok else '✖'} {name} — {detail}")
    if not ok:
        fails.append(name)


def bisect(api, body, variants):
    found = False
    print("    参数排查（每次只改一处重试）:")
    for label, mut, fix in variants:
        b = copy.deepcopy(body)
        mut(b)
        st, text, _ = post(api.url, api.h, b, stream=True)
        good = st == 200 and not api.parse(text).get("error")
        print(f"      {'✔' if good else '✖'} {label}" + ("" if good else f"  ({explain(st, text).splitlines()[0]})"))
        if good:
            found = True
            print(f"        → 根因找到，修复: {fix}")
    if not found:
        print("      单改一处都不行，问题不在这些参数，看上面的报错")


def run_stream(api, model, kind, title, prev=None):
    body = api.project(model, kind, prev)
    st, text, dt = post(api.url, api.h, body, stream=True)
    if st != 200:
        step(title, False, explain(st, text))
        if st is not None and st not in (401, 402, 403, 429) and st < 500:
            bisect(api, body, api.result_variants if kind == "result" else api.variants)
        return None
    r = api.parse(text)
    if r.get("error"):
        step(title, False, r["error"])
        return None
    if kind == "tools":
        if r["calls"]:
            c = r["calls"][0]
            step(title, True, f"模型调用了 {c['name']}({c['args']})  {dt:.1f}s")
            c["id"] = c["id"] or api.tool_id
            c["reasoning"] = r["reasoning"]
            return c
        print(f"▲ {title} — 请求被接受，但模型没调用工具，直接回答了: {r['text'][:60]!r}")
        return {"id": api.tool_id, "name": "get_current_time", "args": '{"timezone": "Asia/Singapore"}'}
    reply = r["text"] or ("(只有思考内容)" if r["reasoning"] else "(空)")
    step(title, bool(r["text"]), f"回复 {reply[:60]!r}  {dt:.1f}s  finish={r['finish']}")
    return r


def main():
    global VERBOSE, KEY
    ap = argparse.ArgumentParser(description="ResearchCopilot 模型接口测试")
    ap.add_argument("--env", default=os.path.join(HERE, ".env"))
    ap.add_argument("--base-url")
    ap.add_argument("--api-key")
    ap.add_argument("--model")
    ap.add_argument("--api", choices=["openai-completions", "anthropic-messages"])
    ap.add_argument("--max-tokens", type=int)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    VERBOSE = a.verbose

    env = {**os.environ, **load_env(a.env)}  # 同 start-web.sh：.env 覆盖 shell 变量
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy"):
        if env.get(k):
            os.environ[k] = env[k]  # .env 里的代理也生效（urllib 读 os.environ）
    base = a.base_url or env.get("RC_LLM_BASE_URL", "")
    KEY = key = a.api_key or env.get("RC_LLM_API_KEY", "")
    model = a.model or (env.get("RC_LLM_MODELS") or env.get("RC_LLM_MODEL") or "").split(",")[0].strip()
    proto = a.api or env.get("RC_LLM_API") or "openai-completions"
    max_tokens = a.max_tokens or int(env.get("RC_LLM_MAX_TOKENS") or 16384)

    print(f"配置文件: {a.env if os.path.exists(a.env) else '(没找到，用环境变量)'}")
    print(f"地址: {base or '(空)'}\nKey : {mask(key) if key else '(空)'}\n模型: {model or '(空)'}"
          f"\n协议: {proto}\n输出上限: {max_tokens}")
    proxy = env.get("HTTPS_PROXY") or env.get("https_proxy")
    if proxy:
        import re
        print(f"代理: {re.sub(r'//[^/@]*@', '//***@', proxy)}")
    print()
    problems = []
    if not base:
        problems.append("RC_LLM_BASE_URL 没设置")
    if not key:
        problems.append("RC_LLM_API_KEY 没设置")
    if not model:
        problems.append("RC_LLM_MODELS 没设置")
    if key and (key != key.strip() or key.lower().startswith("bearer ") or not key.isascii()):
        problems.append("RC_LLM_API_KEY 带了空格/Bearer 前缀/非 ASCII 字符")
    if base.rstrip("/").endswith(("/chat/completions", "/messages")):
        problems.append("RC_LLM_BASE_URL 不要带 /chat/completions 或 /messages，程序会自动拼")
    if proto == "anthropic-messages" and base.rstrip("/").endswith("/v1"):
        problems.append("Anthropic 格式的地址不要以 /v1 结尾（会自动拼 /v1/messages）")
    if proto not in ("openai-completions", "anthropic-messages"):
        problems.append(f"RC_LLM_API={proto} 本脚本不支持，用 --api 指定")
    for p in problems:
        step("配置", False, p)
    if problems:
        return 1

    api = (Anthropic if proto == "anthropic-messages" else OpenAI)(base, key, max_tokens)

    # 1. 模型列表（可选接口）
    st, text, _ = post(api.models_url, api.h, None, method="GET", timeout=30)
    if st is None:
        step("连接网关", False, explain(st, text))
        return 1
    if st == 200:
        try:
            ids = [m.get("id") for m in json.loads(text).get("data", [])]
            print(f"✔ 模型列表 — 共 {len(ids)} 个；{'包含' if model in ids else '不包含'} {model}"
                  + ("" if model in ids else f"（前 10 个: {', '.join(map(str, ids[:10]))}）"))
        except Exception:
            print("· 模型列表 — 格式无法识别，跳过")
    else:
        print(f"· 模型列表 — {explain(st, text).splitlines()[0]}（有的网关没有这个接口，不影响）")

    # 2. 基础对话（最简参数，非流式）
    st, text, dt = post(api.url, api.h, api.basic(model))
    if st == 200:
        try:
            reply = api.basic_text(json.loads(text))
            step("基础对话(最简参数)", bool(reply), f"回复 {str(reply)[:60]!r}  {dt:.1f}s")
        except ValueError:
            step("基础对话(最简参数)", False, f"响应不是 JSON: {text[:200]}")
    else:
        step("基础对话(最简参数)", False, explain(st, text))

    # 3. 项目同款流式 → 4. 工具调用 → 5. 工具结果回传
    run_stream(api, model, "plain", "项目同款流式请求")
    call = run_stream(api, model, "tools", "工具调用")
    if call:
        run_stream(api, model, "result", "工具结果回传(第二轮)", call)

    print()
    if fails:
        print(f"✖ 失败 {len(fails)} 项，先处理第一项: {fails[0]}")
        print("  注: compat 开关写在 packages/research/bundle/cordis.patch.yml 的 llm-pi-ai 路由里")
        return 1
    print("✔ 全部通过：这套配置项目可以正常调用模型。界面里还失败的话，检查是否用 start-web.sh 启动、"
          "改 .env 后是否重启、界面里选的是不是这个模型。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
