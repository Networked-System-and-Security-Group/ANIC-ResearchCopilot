#!/usr/bin/env node
// ResearchCopilot 模型接口诊断（llm-check）v0.1
//
// 按 ResearchCopilot（research bundle → llm-pi-ai → pi-ai 0.87.1）真实发出的请求，
// 逐层检查模型网关：配置 → 网络（DNS/TCP/代理/TLS）→ /models → 基础对话 →
// 项目同款流式请求（同字段、同参数）→ 工具调用 → 工具结果回传。支持 OpenAI / Anthropic 两种格式。
// 失败时自动做参数排查，指出是哪个请求参数/哪一层出的问题。
//
// 用法（仓库根目录）：
//   node research-copilot/llm-check.mjs                 # 读 research-copilot/.env
//   node research-copilot/llm-check.mjs -v              # 打印请求/响应原文（key 已遮盖）
//   node research-copilot/llm-check.mjs --help
//
// 零依赖，Node >= 18 即可运行（ResearchCopilot 本身需要 Node >= 22.19）。
// 只读：不改任何配置文件；API key 不会出现在输出或报告里。

import { spawnSync } from 'node:child_process'
import dns from 'node:dns/promises'
import fs from 'node:fs'
import http from 'node:http'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import tls from 'node:tls'
import { fileURLToPath } from 'node:url'
import zlib from 'node:zlib'

const VERSION = '0.1'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const REPO = path.resolve(HERE, '..')

// ───────────────────────────── 输出 ─────────────────────────────

const useColor = process.stdout.isTTY && !process.env.NO_COLOR
const C = useColor
  ? { g: '\x1b[32m', r: '\x1b[31m', y: '\x1b[33m', d: '\x1b[2m', b: '\x1b[1m', c: '\x1b[36m', x: '\x1b[0m' }
  : { g: '', r: '', y: '', d: '', b: '', c: '', x: '' }
const ICON = {
  PASS: `${C.g}✔ 通过${C.x}`,
  WARN: `${C.y}▲ 注意${C.x}`,
  FAIL: `${C.r}✖ 失败${C.x}`,
  INFO: `${C.c}· 信息${C.x}`,
  SKIP: `${C.d}○ 跳过${C.x}`,
}
const secrets = new Set()
const transcript = []

function redact(text) {
  let s = String(text)
  for (const secret of secrets) {
    if (secret && secret.length >= 4) s = s.split(secret).join(maskKey(secret))
  }
  return s
}

function out(line = '') {
  const s = redact(line)
  console.log(s)
  transcript.push(s.replace(/\x1b\[[0-9;]*m/g, ''))
}

function maskKey(key) {
  if (!key) return '(空)'
  if (key.length <= 8) return `${'*'.repeat(key.length)}（长度 ${key.length}）`
  return `${key.slice(0, 4)}…${key.slice(-4)}（长度 ${key.length}）`
}

function section(title) {
  out('')
  out(`${C.b}━━ ${title} ${'━'.repeat(Math.max(4, 56 - title.length * 2))}${C.x}`)
}

const results = []
const fixes = []

function record(status, title, detail = '', moreLines = []) {
  results.push({ status, title, detail })
  out(`${ICON[status]}  ${title}${detail ? `${C.d} —${C.x} ${detail}` : ''}`)
  for (const line of moreLines) out(`        ${line}`)
}

function hint(text) {
  if (!fixes.includes(text)) fixes.push(text)
  out(`        ${C.y}→${C.x} ${text}`)
}

function clip(text, max = 600) {
  const s = String(text ?? '').replace(/\s+/g, ' ').trim()
  return s.length > max ? `${s.slice(0, max)}…（共 ${s.length} 字符）` : s
}

function ms(n) {
  return n >= 10000 ? `${(n / 1000).toFixed(1)} s` : `${Math.round(n)} ms`
}

// ───────────────────────────── 参数 ─────────────────────────────

const HELP = `ResearchCopilot 模型接口诊断 llm-check v${VERSION}

用法: node research-copilot/llm-check.mjs [选项]

  --env <文件>         读取的 .env（默认 research-copilot/.env；和 start-web.sh 一样用 bash source）
  --no-env             不读 .env，只用当前 shell 环境变量
  --base-url <url>     覆盖 RC_LLM_BASE_URL
  --api-key <key>      覆盖 RC_LLM_API_KEY（更推荐: RC_LLM_API_KEY=... node ...，避免进 shell 历史）
  --model <id>         只测这个模型（默认 RC_LLM_MODELS 的第一个，即新会话默认模型）
  --all-models         RC_LLM_MODELS 里每个模型都跑一遍对话测试
  --api <协议>         openai-completions（OpenAI 格式）| anthropic-messages（Anthropic 格式），覆盖 RC_LLM_API
  --max-tokens <n>     覆盖 RC_LLM_MAX_TOKENS（项目每次请求带的输出上限，默认 16384）
  --timeout <秒>       单个请求超时（默认 90）
  -v, --verbose        打印每个请求体和响应原文（key 已遮盖）
  --report <文件>      另存一份完整输出（key 已遮盖），方便发给别人排查
  -h, --help           显示帮助

退出码: 0 = 全部通过（可能有注意项）；1 = 有失败项；2 = 参数错误。
`

function parseArgs(argv) {
  const args = { verbose: false, allModels: false, noEnv: false }
  const need = (i, name) => {
    if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) {
      console.error(`参数 ${name} 需要一个值`)
      process.exit(2)
    }
    return argv[i + 1]
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    switch (a) {
      case '-h': case '--help': console.log(HELP); process.exit(0); break
      case '-v': case '--verbose': args.verbose = true; break
      case '--all-models': args.allModels = true; break
      case '--no-env': args.noEnv = true; break
      case '--env': args.env = need(i, a); i++; break
      case '--base-url': args.baseUrl = need(i, a); i++; break
      case '--api-key': args.apiKey = need(i, a); i++; break
      case '--model': args.model = need(i, a); i++; break
      case '--api': args.api = need(i, a); i++; break
      case '--max-tokens': args.maxTokens = Number(need(i, a)); i++; break
      case '--timeout': args.timeout = Number(need(i, a)); i++; break
      case '--report': args.report = need(i, a); i++; break
      default:
        console.error(`未知参数: ${a}\n`)
        console.log(HELP)
        process.exit(2)
    }
  }
  if (args.maxTokens !== undefined && !(Number.isInteger(args.maxTokens) && args.maxTokens > 0)) {
    console.error('--max-tokens 需要正整数'); process.exit(2)
  }
  if (args.timeout !== undefined && !(args.timeout > 0)) {
    console.error('--timeout 需要正数（秒）'); process.exit(2)
  }
  return args
}

// ───────────────────────────── .env 读取 ─────────────────────────────

/**
 * 与 start-web.sh 相同的方式读取 .env：`set -a; source .env`，得到的环境即 dsh 启动时的环境。
 * 没有 bash 时退回到简单解析。同时检查常见的文件格式问题。
 */
function loadEnv(args) {
  const info = { file: null, vars: { ...process.env }, issues: [], method: 'shell' }
  if (args.noEnv) return info
  const file = path.resolve(args.env ?? path.join(HERE, '.env'))
  info.file = file
  if (!fs.existsSync(file)) {
    info.missing = true
    return info
  }
  const raw = fs.readFileSync(file)
  const text = raw.toString('utf8')
  if (raw[0] === 0xef && raw[1] === 0xbb && raw[2] === 0xbf) {
    info.issues.push({ level: 'FAIL', msg: '.env 开头有 UTF-8 BOM：第一行的变量名会被读错。用编辑器另存为「UTF-8 无 BOM」。' })
  }
  if (text.includes('\r')) {
    info.issues.push({
      level: 'FAIL',
      msg: '.env 是 Windows 换行（CRLF）：bash source 后每个值末尾多一个 \\r，key 和地址都会出错。'
        + ` 修复: sed -i.bak 's/\\r$//' "${file}"`,
    })
  }
  text.split('\n').forEach((line, idx) => {
    const m = /^\s*(?:export\s+)?(RC_LLM_[A-Z_]+)\s*=(.*)$/.exec(line.replace(/\r$/, ''))
    if (!m) return
    const [, name, value] = m
    if (/^\s/.test(value)) info.issues.push({ level: 'WARN', msg: `第 ${idx + 1} 行 ${name}= 后面有空格：bash 会把这一行当命令执行，变量可能没设上。` })
    // eslint-disable-next-line no-control-regex
    if (/[　，：“”‘’（）]/.test(value)) {
      info.issues.push({ level: 'WARN', msg: `第 ${idx + 1} 行 ${name} 含全角字符（中文标点/全角空格），请改成半角。` })
    }
  })

  const bash = spawnSync('bash', ['-c', 'set -a; source "$1" 1>&2; env -0', 'llm-check', file], {
    env: process.env,
    maxBuffer: 16 * 1024 * 1024,
  })
  if (bash.error || bash.status !== 0) {
    info.method = 'fallback'
    if (!bash.error) {
      info.issues.push({ level: 'WARN', msg: `bash source .env 失败（退出码 ${bash.status}）：${clip(bash.stderr?.toString(), 300)}` })
    }
    Object.assign(info.vars, parseDotenv(text))
  } else {
    info.method = 'bash'
    const vars = {}
    for (const entry of bash.stdout.toString('utf8').split('\0')) {
      const eq = entry.indexOf('=')
      if (eq > 0) vars[entry.slice(0, eq)] = entry.slice(eq + 1)
    }
    info.vars = vars
    const stderr = bash.stderr?.toString().trim()
    if (stderr) info.issues.push({ level: 'WARN', msg: `source .env 时有报错（通常是某行值含空格没加引号）：${clip(stderr, 300)}` })
  }
  return info
}

function parseDotenv(text) {
  const vars = {}
  for (const rawLine of text.split('\n')) {
    const line = rawLine.replace(/\r$/, '')
    const m = /^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$/.exec(line)
    if (!m) continue
    let v = m[2].trim()
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1)
    else v = v.replace(/\s+#.*$/, '')
    vars[m[1]] = v
  }
  return vars
}

// ───────────────────────────── 配置解析 ─────────────────────────────

const PROTOCOL_NAMES = ['openai-completions', 'openai-responses', 'anthropic-messages']
// pi-ai 内置目录里的常见提供方 id：RC_LLM_PROVIDER 与之同名时，dsh 会复用内置提供方（兼容参数随之变化）。
const CATALOG_PROVIDER_IDS = [
  'openai', 'anthropic', 'google', 'openrouter', 'deepseek', 'xai', 'groq', 'cerebras', 'mistral', 'zai',
  'moonshotai', 'together', 'nvidia', 'huggingface', 'github-copilot', 'opencode', 'minimax', 'vercel-ai-gateway',
]

function resolveConfig(env, args) {
  const modelsRaw = env.RC_LLM_MODELS || env.RC_LLM_MODEL || ''
  const projectModels = (modelsRaw || 'default').split(',').map(s => s.trim()).filter(Boolean)
  return {
    baseURL: args.baseUrl ?? env.RC_LLM_BASE_URL ?? '',
    apiKey: args.apiKey ?? env.RC_LLM_API_KEY ?? '',
    modelsRaw,
    projectModels,
    models: args.model ? [args.model] : (args.allModels ? projectModels : projectModels.slice(0, 1)),
    provider: env.RC_LLM_PROVIDER || 'rc-gateway',
    api: args.api ?? (env.RC_LLM_API || 'openai-completions'),
    maxTokensRaw: env.RC_LLM_MAX_TOKENS,
    maxTokens: args.maxTokens ?? (Number(env.RC_LLM_MAX_TOKENS) || 16384),
    contextWindow: Number(env.RC_LLM_CONTEXT_WINDOW) || 131072,
    timeoutMs: (args.timeout ?? 90) * 1000,
    env,
    args,
  }
}

function dshUserAgent() {
  for (const rel of ['packages/llm/llm/package.json', 'apps/cli/package.json']) {
    try {
      const v = JSON.parse(fs.readFileSync(path.join(REPO, rel), 'utf8')).version
      if (v) return `deepseek-harness/${v} (+https://github.com/deepseek-ai/deepseek-harness)`
    } catch { /* 下一个 */ }
  }
  return 'deepseek-harness/0.2.1-alpha.1 (+https://github.com/deepseek-ai/deepseek-harness)'
}
const DSH_UA = dshUserAgent()

/** 同 OpenAI / Anthropic SDK：baseURL + 路径，处理重复斜杠。 */
function joinURL(base, suffix) {
  return base.replace(/\/+$/, '') + suffix
}

// ───────────────────────────── 代理（与 dsh http-proxy 同规则） ─────────────────────────────

function readProxyEnv(env, lower) {
  for (const name of [lower, lower.toUpperCase()]) {
    const v = env[name]?.trim()
    if (v) return { value: v, name }
  }
  return undefined
}

/** 返回目标 URL 应走的代理（URL 对象）或 null；附带诊断。dsh 不支持 SOCKS，会直连。 */
function proxyFor(url, env) {
  const isHttps = url.protocol === 'https:'
  const candidate = readProxyEnv(env, isHttps ? 'https_proxy' : 'http_proxy') ?? readProxyEnv(env, 'all_proxy')
  if (!candidate) return { proxy: null }
  let parsed
  try {
    parsed = new URL(candidate.value.includes('://') ? candidate.value : `http://${candidate.value}`)
  } catch {
    return { proxy: null, note: `${candidate.name}=${candidate.value} 不是合法 URL，dsh 会忽略它并直连` }
  }
  if (!['http:', 'https:'].includes(parsed.protocol)) {
    return { proxy: null, note: `${candidate.name} 是 ${parsed.protocol.replace(':', '')} 代理，dsh 不支持 SOCKS，会直连（需要代理时改用 HTTP 代理）` }
  }
  const noProxy = (readProxyEnv(env, 'no_proxy')?.value ?? '')
    .split(/[\s,]+/).filter(Boolean).concat(['localhost', '127.0.0.1', '::1'])
  const host = url.hostname.replace(/^\[|\]$/g, '').toLowerCase()
  const port = url.port || (isHttps ? '443' : '80')
  for (const entryRaw of noProxy) {
    let entry = entryRaw.toLowerCase().replace(/^\[|\]$/g, '')
    if (entry === '*') return { proxy: null, bypass: entryRaw }
    let entryPort
    const m = /^(.*):(\d+)$/.exec(entry)
    if (m && !entry.includes('::')) { entry = m[1]; entryPort = m[2] }
    if (entryPort && entryPort !== port) continue
    entry = entry.replace(/^\*?\./, '')
    if (host === entry || host.endsWith(`.${entry}`)) return { proxy: null, bypass: entryRaw }
  }
  return { proxy: parsed, from: candidate.name }
}

function showProxy(u) {
  return `${u.protocol}//${u.username ? '***@' : ''}${u.host}`
}

// ───────────────────────────── 连接层 ─────────────────────────────

class NetError extends Error {
  constructor(phase, message, cause) {
    super(message)
    this.phase = phase
    this.code = cause?.code
    this.cause = cause
  }
}

function tcpConnect(host, port, timeoutMs, phase = 'tcp') {
  return new Promise((resolve, reject) => {
    const socket = net.connect({ host, port: Number(port) })
    const timer = setTimeout(() => {
      socket.destroy()
      reject(new NetError(phase, `连接 ${host}:${port} 超时（${ms(timeoutMs)}）`, { code: 'ETIMEDOUT' }))
    }, timeoutMs)
    socket.once('connect', () => { clearTimeout(timer); resolve(socket) })
    socket.once('error', (err) => { clearTimeout(timer); reject(new NetError(phase, `连接 ${host}:${port} 失败: ${err.message}`, err)) })
  })
}

function tlsWrap(socket, servername, timeoutMs, phase = 'tls', host) {
  return new Promise((resolve, reject) => {
    const opts = { socket, ALPNProtocols: ['http/1.1'] }
    if (!net.isIP(servername)) opts.servername = servername
    else opts.host = servername
    const t = tls.connect(opts)
    const timer = setTimeout(() => {
      t.destroy()
      reject(new NetError(phase, `TLS 握手超时（${ms(timeoutMs)}）`, { code: 'ETIMEDOUT' }))
    }, timeoutMs)
    t.once('secureConnect', () => { clearTimeout(timer); resolve(t) })
    t.once('error', (err) => { clearTimeout(timer); reject(new NetError(phase, `TLS 握手失败（${host ?? servername}）: ${err.message}`, err)) })
  })
}

/** 在已连上代理的 socket 上发 CONNECT，返回隧道 socket。 */
function connectTunnel(socket, proxyUrl, host, port, timeoutMs) {
  return new Promise((resolve, reject) => {
    const target = `${net.isIPv6(host) ? `[${host}]` : host}:${port}`
    const lines = [`CONNECT ${target} HTTP/1.1`, `Host: ${target}`]
    if (proxyUrl.username) {
      const cred = `${decodeURIComponent(proxyUrl.username)}:${decodeURIComponent(proxyUrl.password)}`
      lines.push(`Proxy-Authorization: Basic ${Buffer.from(cred).toString('base64')}`)
    }
    socket.write(`${lines.join('\r\n')}\r\n\r\n`)
    let buf = Buffer.alloc(0)
    const timer = setTimeout(() => {
      cleanup(); socket.destroy()
      reject(new NetError('proxy', `代理 CONNECT ${target} 超时`, { code: 'ETIMEDOUT' }))
    }, timeoutMs)
    const onData = (chunk) => {
      buf = Buffer.concat([buf, chunk])
      const end = buf.indexOf('\r\n\r\n')
      if (end < 0) return
      cleanup()
      const head = buf.subarray(0, end).toString('latin1')
      const status = Number(/^HTTP\/\d(?:\.\d)?\s+(\d{3})/.exec(head)?.[1])
      if (status === 200) {
        const rest = buf.subarray(end + 4)
        if (rest.length) socket.unshift(rest)
        resolve(socket)
      } else {
        socket.destroy()
        reject(new NetError('proxy', `代理拒绝 CONNECT ${target}: ${head.split('\r\n')[0]}`, { code: `PROXY_${status || 'BAD'}` }))
      }
    }
    const onError = (err) => { cleanup(); reject(new NetError('proxy', `代理连接出错: ${err.message}`, err)) }
    const cleanup = () => { clearTimeout(timer); socket.off('data', onData); socket.off('error', onError) }
    socket.on('data', onData)
    socket.once('error', onError)
  })
}

/** 建立到目标 URL 的连接（直连或经 HTTP 代理 CONNECT 隧道；https 再做 TLS）。 */
async function openConnection(url, env, timeoutMs) {
  const host = url.hostname.replace(/^\[|\]$/g, '')
  const port = url.port || (url.protocol === 'https:' ? 443 : 80)
  const { proxy } = proxyFor(url, env)
  let socket
  if (proxy) {
    const pport = proxy.port || (proxy.protocol === 'https:' ? 443 : 80)
    const phost = proxy.hostname.replace(/^\[|\]$/g, '')
    socket = await tcpConnect(phost, pport, timeoutMs, 'proxy')
    if (proxy.protocol === 'https:') socket = await tlsWrap(socket, phost, timeoutMs, 'proxy')
    socket = await connectTunnel(socket, proxy, host, port, timeoutMs)
  } else {
    socket = await tcpConnect(host, port, timeoutMs)
  }
  if (url.protocol === 'https:') socket = await tlsWrap(socket, host, timeoutMs, 'tls', host)
  return socket
}

/**
 * 发送一个 HTTP 请求，返回（已解压的）响应流。
 * 不做重试——与 dsh 一致（adapter 设置 maxRetries: 0）。
 */
async function httpRequest({ url, method = 'GET', headers = {}, body, env, timeoutMs, signal }) {
  const u = url instanceof URL ? url : new URL(url)
  const started = performance.now()
  const socket = await openConnection(u, env, Math.min(timeoutMs, 30000))
  const connectedMs = performance.now() - started
  return await new Promise((resolve, reject) => {
    const hdrs = { host: u.host, ...headers }
    if (body !== undefined && body !== null) hdrs['content-length'] = Buffer.byteLength(body)
    const req = http.request({
      method,
      path: `${u.pathname}${u.search}`,
      headers: hdrs,
      createConnection: () => socket,
    })
    const timer = setTimeout(() => req.destroy(new NetError('response', `等待响应头超时（${ms(timeoutMs)}）`, { code: 'ETIMEDOUT' })), timeoutMs)
    const onAbort = () => req.destroy(new NetError('aborted', '请求被取消', { code: 'ABORT_ERR' }))
    signal?.addEventListener('abort', onAbort, { once: true })
    req.once('response', (res) => {
      clearTimeout(timer)
      const ttfbMs = performance.now() - started
      const enc = String(res.headers['content-encoding'] ?? '').toLowerCase()
      let stream = res
      if (enc === 'gzip' || enc === 'x-gzip') stream = res.pipe(zlib.createGunzip())
      else if (enc === 'deflate') stream = res.pipe(zlib.createInflate())
      else if (enc === 'br') stream = res.pipe(zlib.createBrotliDecompress())
      if (stream !== res) res.on('error', e => stream.destroy(e))
      signal?.addEventListener('abort', () => { res.destroy(); stream.destroy() }, { once: true })
      resolve({ res, stream, ttfbMs, connectedMs, started })
    })
    req.once('error', (err) => {
      clearTimeout(timer)
      reject(err instanceof NetError ? err : new NetError('request', `请求出错: ${err.message}`, err))
    })
    if (body !== undefined && body !== null) req.write(body)
    req.end()
  })
}

function readBody(stream, idleMs) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let firstChunkAt
    let timer
    const arm = () => {
      clearTimeout(timer)
      timer = setTimeout(() => stream.destroy(new NetError('body', `读取响应 ${ms(idleMs)} 内没有新数据（流卡住）`, { code: 'ETIMEDOUT' })), idleMs)
    }
    arm()
    stream.on('data', (c) => { firstChunkAt ??= performance.now(); chunks.push(c); arm() })
    stream.once('end', () => { clearTimeout(timer); resolve({ text: Buffer.concat(chunks).toString('utf8'), firstChunkAt }) })
    stream.once('error', (e) => {
      clearTimeout(timer)
      const err = e instanceof NetError ? e : new NetError('body', `读取响应中断: ${e.message}`, e)
      err.partial = Buffer.concat(chunks).toString('utf8')
      reject(err)
    })
  })
}

/** 解析 SSE：返回 [{event, data}]。 */
function parseSSE(text) {
  const events = []
  for (const block of text.replace(/\r\n/g, '\n').split(/\n\n+/)) {
    let event
    const data = []
    for (const line of block.split('\n')) {
      if (line.startsWith(':')) continue
      const idx = line.indexOf(':')
      const field = idx < 0 ? line : line.slice(0, idx)
      const value = idx < 0 ? '' : line.slice(idx + 1).replace(/^ /, '')
      if (field === 'event') event = value
      else if (field === 'data') data.push(value)
    }
    if (data.length || event) events.push({ event, data: data.join('\n') })
  }
  return events
}

function tryJSON(text) {
  try { return JSON.parse(text) } catch { return undefined }
}

/** 网络/TLS 错误 → 中文解释与建议。 */
function explainNetError(err) {
  const code = err.code ?? err.cause?.code ?? ''
  const tips = []
  let what = err.message
  switch (true) {
    case ['ENOTFOUND', 'EAI_AGAIN', 'EAI_NONAME', 'EAI_FAIL'].includes(code):
      what = `域名解析失败（${code}）`
      tips.push('检查 RC_LLM_BASE_URL 的域名有没有拼错；在这台机器上 ping / nslookup 该域名')
      tips.push('若需要代理才能访问，设置 HTTPS_PROXY（dsh 支持 HTTP 代理，不支持 SOCKS）')
      break
    case code === 'ECONNREFUSED':
      what = '连接被拒绝：该地址/端口没有服务在监听'
      tips.push('检查 RC_LLM_BASE_URL 的主机和端口；确认网关服务已启动、端口对外开放')
      break
    case code === 'ETIMEDOUT' || code === 'ESOCKETTIMEDOUT':
      tips.push('网络不通、被防火墙/安全组拦截，或需要代理；若只是模型慢，可加 --timeout 180 再试')
      break
    case code === 'ECONNRESET' || code === 'EPIPE' || /socket hang up/i.test(err.message):
      what = `连接被对端重置（${code || 'socket hang up'}）`
      tips.push('常见原因: http/https 写反了、中间代理/防火墙断开连接、网关进程崩溃')
      break
    case code === 'EPROTO' || /wrong version number|packet length too long/i.test(err.message):
      what = 'TLS 协议错误：目标端口很可能是 http 而不是 https'
      tips.push('把 RC_LLM_BASE_URL 的 https:// 改成 http://（或确认端口）')
      break
    case ['CERT_HAS_EXPIRED'].includes(code):
      what = '服务器证书已过期'
      tips.push('联系网关管理员更新证书')
      break
    case ['DEPTH_ZERO_SELF_SIGNED_CERT', 'SELF_SIGNED_CERT_IN_CHAIN', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE', 'UNABLE_TO_GET_ISSUER_CERT_LOCALLY', 'UNABLE_TO_GET_ISSUER_CERT'].includes(code):
      what = `证书无法验证（${code}）：自签名证书或公司内网 CA`
      tips.push('把 CA 证书导出为 PEM，启动前设置 NODE_EXTRA_CA_CERTS=/path/ca.pem（start-web.sh 与本脚本都需要）')
      break
    case code === 'ERR_TLS_CERT_ALTNAME_INVALID':
      what = '证书域名与访问地址不匹配'
      tips.push('用证书上的域名访问，不要用 IP；或让网关管理员换成匹配的证书')
      break
    case String(code).startsWith('PROXY_'):
      tips.push('代理拒绝了到网关的隧道：检查代理账号、代理是否允许该域名/端口；或把网关域名加入 NO_PROXY')
      break
    default:
      break
  }
  return { what, tips, phase: err.phase }
}

// ───────────────────────────── 请求封装 ─────────────────────────────

let VERBOSE = false

function maskHeaders(h) {
  const outH = {}
  for (const [k, v] of Object.entries(h)) {
    outH[k] = /authorization|api-key|x-api-key/i.test(k) ? `${String(v).startsWith('Bearer ') ? 'Bearer ' : ''}${maskKey(String(v).replace(/^Bearer /, ''))}` : v
  }
  return outH
}

/**
 * 发一个 JSON 请求（可流式）。返回 {status, headers, text, json, events, ttfbMs, totalMs, error}。
 */
async function call(cfg, { method = 'POST', url, headers = {}, body, stream = false, label }) {
  const payload = body === undefined ? undefined : JSON.stringify(body)
  const hdrs = {
    accept: stream ? 'text/event-stream' : 'application/json',
    'user-agent': DSH_UA,
    ...(payload !== undefined ? { 'content-type': 'application/json' } : {}),
    ...headers,
  }
  if (VERBOSE) {
    out(`${C.d}  ┌ 请求 ${label ?? ''}: ${method} ${url}${C.x}`)
    out(`${C.d}  │ headers: ${JSON.stringify(maskHeaders(hdrs))}${C.x}`)
    if (payload !== undefined) out(`${C.d}  │ body: ${clip(payload, 4000)}${C.x}`)
  }
  const t0 = performance.now()
  try {
    const { res, stream: s, ttfbMs } = await httpRequest({ url, method, headers: hdrs, body: payload, env: cfg.env, timeoutMs: cfg.timeoutMs })
    const { text } = await readBody(s, cfg.timeoutMs)
    const r = {
      url, status: res.statusCode, statusText: res.statusMessage, headers: res.headers, text,
      json: tryJSON(text), ttfbMs, totalMs: performance.now() - t0,
      contentType: String(res.headers['content-type'] ?? ''),
    }
    if (stream) r.events = parseSSE(text)
    if (VERBOSE) {
      out(`${C.d}  └ 响应 ${r.status} ${r.statusText ?? ''}（首字节 ${ms(r.ttfbMs)}，总计 ${ms(r.totalMs)}）content-type=${r.contentType}${C.x}`)
      out(`${C.d}    ${clip(text, 4000)}${C.x}`)
    }
    return r
  } catch (error) {
    if (VERBOSE) out(`${C.d}  └ 出错: ${error.message}${C.x}`)
    return { url, error, totalMs: performance.now() - t0, partial: error.partial }
  }
}

/** 从错误响应里取出可读的错误信息。 */
function errorMessageOf(r) {
  const j = r.json
  const e = j?.error
  const msg = (typeof e === 'string' ? e : e?.message ?? e?.msg)
    ?? j?.message ?? j?.msg ?? j?.detail ?? j?.error_msg ?? j?.errorMessage
  if (msg) return typeof msg === 'string' ? msg : JSON.stringify(msg)
  if (/<html/i.test(r.text ?? '')) {
    const title = /<title>([^<]*)<\/title>/i.exec(r.text)?.[1]
    return `（返回的是 HTML 网页${title ? `: ${title.trim()}` : ''}）`
  }
  return clip(r.text, 300) || '（响应体为空）'
}

/** HTTP 状态码 → 结论与建议。kind 用于 404 等需要上下文的判断。 */
function explainStatus(r, cfg, { model, path: p } = {}) {
  const msg = errorMessageOf(r)
  const lower = msg.toLowerCase()
  const tips = []
  let what = `HTTP ${r.status}: ${clip(msg, 300)}`
  const modelProblem = /model|模型/.test(lower)
    && /(not[ _-]?found|does not exist|not exist|invalid|unknown|不存在|无效|not supported|unsupported|no such|not available|无权|没有权限)/.test(lower)
    && !/(max_|token|store|stream_options|tool|function|reasoning|param|field|argument)/.test(lower)
  switch (true) {
    case r.status === 401:
      tips.push('API key 无效或没有被网关识别：核对 RC_LLM_API_KEY（不要带 "Bearer " 前缀、引号、空格），确认 key 未过期/未被禁用')
      if (cfg.api === 'anthropic-messages') tips.push('anthropic-messages 协议用 x-api-key 头发送 key；若网关只认 Authorization: Bearer，请改用 openai-completions 协议')
      break
    case r.status === 402:
      tips.push('账户余额不足或未开通付费：到网关控制台充值/开通')
      break
    case r.status === 403:
      tips.push('key 没有权限：可能是该 key 不能用这个模型、IP 不在白名单、地区限制，或被网关 WAF 拦截')
      break
    case r.status === 404 && modelProblem:
    case modelProblem:
      tips.push(`模型名「${model}」网关不认：用 /models 的结果核对 RC_LLM_MODELS（大小写、前缀如 "openai/"、版本号）`)
      break
    case r.status === 404:
      tips.push(`接口路径不存在: ${r.url}`)
      if (cfg.api === 'anthropic-messages') tips.push('anthropic-messages 协议会自动拼 /v1/messages，RC_LLM_BASE_URL 不要带 /v1')
      else tips.push('openai 协议会自动拼 /chat/completions（或 /responses），RC_LLM_BASE_URL 通常应以 /v1 结尾，且不要包含 /chat/completions')
      break
    case r.status === 405:
      tips.push(`该地址不接受 ${p?.startsWith('/models') ? 'GET' : 'POST'}：RC_LLM_BASE_URL 很可能指向了网页或错误的路径`)
      break
    case r.status === 408 || r.status === 504 || r.status === 524:
      tips.push('网关等待上游模型超时：稍后重试；长时间都这样请联系网关方')
      break
    case r.status === 413:
      tips.push('请求体太大（网关限制）')
      break
    case r.status === 429:
      tips.push('被限流或额度用完：看网关控制台的 RPM/TPM/余额；稍后再试')
      break
    case r.status >= 500:
      tips.push('网关或上游模型服务出错（不是本地配置问题）：稍后重试，持续出现请把本报告发给网关方')
      break
    default:
      break
  }
  if (/<html/i.test(r.text ?? '') && r.status < 500) {
    tips.push('返回的是网页而不是 API 的 JSON：RC_LLM_BASE_URL 很可能填成了网站首页/控制台地址')
  }
  return { what, tips, msg }
}

function reportHttpFailure(title, r, cfg, ctx, level = 'FAIL') {
  if (r.error) {
    const e = explainNetError(r.error)
    record(level, title, e.what)
    for (const t of e.tips) hint(t)
    return
  }
  const e = explainStatus(r, cfg, ctx)
  record(level, title, e.what)
  for (const t of e.tips) hint(t)
}

// ───────────────────────────── 第 1 步：配置 ─────────────────────────────

function checkConfig(cfg, envInfo) {
  section('1 配置（与 start-web.sh 读取方式相同）')
  let fatal = false
  if (envInfo.file) {
    if (envInfo.missing) {
      record('WARN', '.env 文件', `没找到 ${envInfo.file}，只用当前 shell 的环境变量`)
      hint('cp research-copilot/.env.example research-copilot/.env 后填写 RC_LLM_*；或者用 --env 指定文件')
    } else {
      record('INFO', '.env 文件', `${envInfo.file}（读取方式: ${envInfo.method === 'bash' ? 'bash source，与 start-web.sh 一致' : '内置解析'}）`)
    }
  } else {
    record('INFO', '.env 文件', '未读取（--no-env）')
  }
  for (const issue of envInfo.issues) {
    record(issue.level, '.env 格式', issue.msg)
    if (issue.level === 'FAIL') fatal = true
  }

  // 协议
  if (!PROTOCOL_NAMES.includes(cfg.api)) {
    record('FAIL', 'RC_LLM_API', `「${cfg.api}」不是支持的协议；只能是 ${PROTOCOL_NAMES.join(' | ')}`)
    fatal = true
  } else {
    record('INFO', '协议 RC_LLM_API', `${cfg.api}${cfg.env.RC_LLM_API || cfg.args.api ? '' : '（默认）'}`)
  }

  // 地址
  const base = cfg.baseURL
  if (!base) {
    record('FAIL', 'RC_LLM_BASE_URL', '未设置：ResearchCopilot 不会注册 .env 里的模型路由（只能用 设置→模型 里手动加的）')
    hint('在 research-copilot/.env 里填 RC_LLM_BASE_URL=https://<网关>/v1')
    fatal = true
  } else {
    let u
    try { u = new URL(base) } catch { /* below */ }
    if (!u || !['http:', 'https:'].includes(u.protocol)) {
      record('FAIL', 'RC_LLM_BASE_URL', `「${base}」不是合法的 http(s) 地址`)
      if (/\s/.test(base)) hint('地址里有空格或换行，删掉')
      fatal = true
    } else {
      cfg.url = u
      const p = u.pathname.replace(/\/+$/, '')
      const notes = []
      let level = 'PASS'
      if (/\/chat\/completions$|\/responses$|\/messages$|\/completions$/.test(p)) {
        level = 'FAIL'
        notes.push(`地址不要包含具体接口路径（${p.split('/').slice(-2).join('/')}），程序会自动拼接；应改成 ${base.replace(/\/(chat\/completions|responses|messages|completions)\/?$/, '')}`)
        fatal = true
      }
      if (cfg.api === 'anthropic-messages' && /\/v1$/.test(p)) {
        level = 'FAIL'
        notes.push('anthropic-messages 协议会自动拼 /v1/messages，地址末尾的 /v1 要去掉，否则变成 /v1/v1/messages')
        fatal = true
      }
      if (cfg.api !== 'anthropic-messages' && !/\/v\d+[a-z]*\d*$|\/v\d+\/|compatible-mode|\/openai$|\/api\/v\d/.test(p) && level === 'PASS') {
        level = 'WARN'
        notes.push('openai 协议的地址通常以 /v1 结尾（如 https://example.com/v1）；若网关文档另有要求可忽略')
      }
      if (u.protocol === 'http:' && !['localhost', '127.0.0.1', '::1', '[::1]'].includes(u.hostname)) {
        if (level === 'PASS') level = 'WARN'
        notes.push('明文 HTTP：API key 与对话内容在网络上不加密')
      }
      if (u.username || u.password) notes.push('地址里带了用户名/密码')
      record(level, 'RC_LLM_BASE_URL', base)
      for (const n of notes) hint(n)
    }
  }

  // key
  const key = cfg.apiKey
  if (!key) {
    record('FAIL', 'RC_LLM_API_KEY', '未设置：dsh 会报缺少凭据（MISSING_CREDENTIAL），pi-ai 也要求必须有 key')
    hint('在 .env 填 RC_LLM_API_KEY=<网关 key>；网关真的不需要 key 时也要填一个占位值')
    fatal = true
  } else {
    secrets.add(key)
    const problems = []
    if (/^bearer\s/i.test(key)) problems.push('开头带了 "Bearer "，程序会自己加，删掉')
    if (key !== key.trim()) problems.push('首尾有空格/换行')
    if (/^["'].*["']$/.test(key)) problems.push('值两边还留着引号')
    if (/[^\x21-\x7e]/.test(key)) problems.push('含有非 ASCII 或不可见字符（全角符号、中文、零宽字符等）')
    if (problems.length) {
      record('FAIL', 'RC_LLM_API_KEY', `${maskKey(key)}：${problems.join('；')}`)
      fatal = true
    } else {
      record('PASS', 'RC_LLM_API_KEY', maskKey(key))
    }
    if (cfg.args.apiKey) record('INFO', 'API key 来源', '--api-key 参数（注意它会留在 shell 历史里）')
  }

  // 模型
  if (!cfg.modelsRaw) {
    record('FAIL', 'RC_LLM_MODELS', '未设置：项目会用模型名 "default"，网关一般不认')
    hint('在 .env 填 RC_LLM_MODELS=<模型 id>（多个用英文逗号分隔，第一个是默认模型）')
    if (!cfg.args.model) fatal = true
  } else {
    const bad = cfg.projectModels.filter(m => /[\s　，]/.test(m))
    if (bad.length) {
      record('FAIL', 'RC_LLM_MODELS', `模型名含空白或全角逗号: ${bad.join(' | ')}`)
      fatal = true
    } else {
      record('PASS', 'RC_LLM_MODELS', `${cfg.projectModels.join(', ')}（默认: ${cfg.projectModels[0]}）`)
    }
  }
  if (cfg.args.model && !cfg.projectModels.includes(cfg.args.model)) {
    record('INFO', '--model', `「${cfg.args.model}」不在 RC_LLM_MODELS 里：测通了也要把它加进 RC_LLM_MODELS 项目才会用`)
  }

  // 其他
  if (cfg.maxTokensRaw !== undefined && cfg.maxTokensRaw !== '' && !(Number.isInteger(Number(cfg.maxTokensRaw)) && Number(cfg.maxTokensRaw) > 0)) {
    record('WARN', 'RC_LLM_MAX_TOKENS', `「${cfg.maxTokensRaw}」不是正整数，项目会忽略它并使用 16384`)
  }
  record('INFO', '项目请求参数', `输出上限 ${cfg.maxTokens}（RC_LLM_MAX_TOKENS）· 上下文 ${cfg.contextWindow} · 路由 id ${cfg.provider}`)
  if (CATALOG_PROVIDER_IDS.includes(cfg.provider)) {
    record('WARN', 'RC_LLM_PROVIDER', `「${cfg.provider}」与 pi-ai 内置提供方同名：dsh 会按内置提供方的兼容参数发请求，与本测试可能不一致；建议用自定义名称（如 rc-gateway）`)
  }

  // Web 设置是否覆盖了 .env
  const dshHome = cfg.env.DSH_HOME || path.join(os.homedir(), '.dsh')
  const profile = cfg.env.RC_PROFILE || 'research'
  const patch = path.join(dshHome, 'profiles', profile, 'cordis.patch.yml')
  if (fs.existsSync(patch)) {
    const text = fs.readFileSync(patch, 'utf8')
    const hits = text.split('\n').map((l, i) => [i + 1, l]).filter(([, l]) => /llm-pi-ai|agent-default-model|baseURL|provider:|model:|api:/.test(l))
    if (/llm-pi-ai|agent-default-model/.test(text)) {
      record('WARN', 'Web 设置覆盖', `${patch} 里有模型配置：Web「设置→模型」/输入框里保存的选择会覆盖 .env，界面实际用的可能不是这里测的地址/模型`, hits.slice(0, 12).map(([n, l]) => `${C.d}${n}:${C.x} ${l.replace(/(key|token|secret)\s*:\s*\S+/gi, '$1: ***')}`))
    } else {
      record('INFO', 'Web 设置覆盖', `${patch} 未覆盖模型路由`)
    }
  } else {
    record('INFO', 'Web 设置覆盖', `未发现 ${patch}（还没用 research profile 启动过，或 DSH_HOME 不同）`)
  }

  // Node 版本（dsh 自身要求）
  const [maj, min] = process.versions.node.split('.').map(Number)
  if (maj < 22 || (maj === 22 && min < 19)) {
    record('WARN', 'Node 版本', `当前 ${process.versions.node}；ResearchCopilot（dsh）要求 >= 22.19，否则项目本身起不来`)
  }
  return !fatal
}

// ───────────────────────────── 第 2 步：网络 ─────────────────────────────

async function checkNetwork(cfg) {
  section('2 网络连通（DNS / 代理 / TCP / TLS）')
  const u = cfg.url
  const host = u.hostname.replace(/^\[|\]$/g, '')
  const port = u.port || (u.protocol === 'https:' ? 443 : 80)
  const pr = proxyFor(u, cfg.env)
  if (pr.note) record('WARN', '代理设置', pr.note)
  if (pr.bypass) record('INFO', '代理设置', `NO_PROXY 命中「${pr.bypass}」，直连`)
  if (pr.proxy) record('INFO', '代理设置', `经 ${pr.from} = ${showProxy(pr.proxy)} 访问网关（dsh 也会走这个代理）`)
  else if (!pr.note && !pr.bypass) record('INFO', '代理设置', '无代理，直连')

  // DNS
  if (net.isIP(host)) {
    record('INFO', 'DNS', `${host} 是 IP，无需解析`)
  } else {
    try {
      const t0 = performance.now()
      const addrs = await dns.lookup(host, { all: true })
      record('PASS', 'DNS 解析', `${host} → ${addrs.map(a => a.address).slice(0, 4).join(', ')}（${ms(performance.now() - t0)}）`)
      if (addrs.some(a => /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.|198\.18\.|198\.19\.)/.test(a.address)) && !pr.proxy) {
        record('INFO', 'DNS 解析', '解析到内网/保留地址（10.x、192.168.x、198.18.x 等）：若用了代理软件的 fake-ip 模式，确保 dsh 也能走代理')
      }
    } catch (err) {
      if (pr.proxy) {
        record('WARN', 'DNS 解析', `本机解析 ${host} 失败（${err.code}），但走代理时由代理解析，继续`)
      } else {
        const e = explainNetError(err)
        record('FAIL', 'DNS 解析', e.what)
        for (const t of e.tips) hint(t)
        return false
      }
    }
  }

  // TCP / 代理 / TLS（逐段，便于定位）
  let socket
  try {
    const t0 = performance.now()
    if (pr.proxy) {
      const ph = pr.proxy.hostname.replace(/^\[|\]$/g, '')
      const pp = pr.proxy.port || (pr.proxy.protocol === 'https:' ? 443 : 80)
      socket = await tcpConnect(ph, pp, 10000, 'proxy')
      record('PASS', '连接代理', `${ph}:${pp}（${ms(performance.now() - t0)}）`)
      if (pr.proxy.protocol === 'https:') socket = await tlsWrap(socket, ph, 10000, 'proxy')
      const t1 = performance.now()
      socket = await connectTunnel(socket, pr.proxy, host, port, 15000)
      record('PASS', '代理隧道', `CONNECT ${host}:${port} 成功（${ms(performance.now() - t1)}）`)
    } else {
      socket = await tcpConnect(host, port, 10000)
      record('PASS', 'TCP 连接', `${host}:${port}（${ms(performance.now() - t0)}）`)
    }
  } catch (err) {
    const e = explainNetError(err)
    record('FAIL', err.phase === 'proxy' ? '代理连接' : 'TCP 连接', e.what)
    for (const t of e.tips) hint(t)
    return false
  }
  if (u.protocol === 'https:') {
    try {
      const t0 = performance.now()
      const t = await tlsWrap(socket, host, 15000, 'tls', host)
      const cert = t.getPeerCertificate()
      const days = cert?.valid_to ? Math.round((new Date(cert.valid_to) - Date.now()) / 86400000) : undefined
      record('PASS', 'TLS 握手', `${t.getProtocol()} · 证书 ${cert?.subject?.CN ?? '?'} · 签发 ${cert?.issuer?.O ?? cert?.issuer?.CN ?? '?'} · 剩余 ${days ?? '?'} 天（${ms(performance.now() - t0)}）`)
      if (days !== undefined && days < 14) record('WARN', 'TLS 证书', `证书 ${days} 天后过期`)
      t.destroy()
    } catch (err) {
      socket.destroy()
      const e = explainNetError(err)
      record('FAIL', 'TLS 握手', e.what)
      for (const t of e.tips) hint(t)
      return false
    }
  } else {
    socket.destroy()
  }
  return true
}

// ───────────────────────────── 第 3 步：接口（OpenAI / Anthropic 两种格式） ─────────────────────────────

const PONG = 'Reply with exactly one word: pong'
const TOOL_PROMPT = 'What time is it now in Singapore? You must call the get_current_time tool with timezone "Asia/Singapore"; do not answer from memory.'
const TOOL_RESULT = '2026-11-14T21:30:00+08:00'
const TOOL = {
  name: 'get_current_time',
  description: 'Return the current local time for an IANA timezone name.',
  schema: { type: 'object', properties: { timezone: { type: 'string', description: 'IANA timezone name, e.g. Asia/Singapore' } }, required: ['timezone'] },
}
const sysPrompt = model => `You are a research and coding assistant powered by the ${model} model. Your working directory is ${os.homedir()}.`
const KNOWN_FINISH = new Set(['stop', 'end', 'length', 'function_call', 'tool_calls'])

/** pi-ai 对 openai-completions 网关的兼容参数自动判断（只移植影响请求体的部分）。 */
function openaiCompat(cfg) {
  const b = cfg.baseURL.toLowerCase()
  const p = cfg.provider
  const isZai = ['zai', 'zai-coding-cn'].includes(p) || b.includes('api.z.ai') || b.includes('open.bigmodel.cn')
  const isTogether = p === 'together' || b.includes('api.together.')
  const isMoonshot = p.startsWith('moonshotai') || b.includes('api.moonshot.')
  const isCfGw = p === 'cloudflare-ai-gateway' || b.includes('gateway.ai.cloudflare.com')
  const isCfWorkers = p === 'cloudflare-workers-ai' || b.includes('api.cloudflare.com')
  const isNvidia = p === 'nvidia' || b.includes('integrate.api.nvidia.com')
  const isAntLing = p === 'ant-ling' || b.includes('api.ant-ling.com')
  const isDeepSeek = p === 'deepseek' || b.includes('deepseek.com')
  const nonStandard = isNvidia || p === 'cerebras' || b.includes('cerebras.ai') || p === 'xai' || b.includes('api.x.ai')
    || isTogether || b.includes('chutes.ai') || isDeepSeek || isZai || isMoonshot || p === 'opencode' || b.includes('opencode.ai')
    || isCfWorkers || isCfGw || isAntLing
  const useMaxTokens = b.includes('chutes.ai') || isDeepSeek || isMoonshot || isCfGw || isTogether || isNvidia || isAntLing || isZai
  return { supportsStore: !nonStandard, maxTokensField: useMaxTokens ? 'max_tokens' : 'max_completion_tokens' }
}

const OPENAI = {
  name: 'openai-completions',
  headers: cfg => ({ authorization: `Bearer ${cfg.apiKey}` }),
  modelsURL: cfg => joinURL(cfg.baseURL, '/models'),
  chatURL: cfg => joinURL(cfg.baseURL, '/chat/completions'),
  parseModels: j => (Array.isArray(j?.data) ? j.data : Array.isArray(j?.models) ? j.models : null)?.map(m => (typeof m === 'string' ? m : m.id ?? m.name)).filter(Boolean),
  basicBody: (cfg, model) => ({ model, messages: [{ role: 'user', content: PONG }], stream: false }),
  basicText: j => ({ text: j?.choices?.[0]?.message?.content, reasoning: j?.choices?.[0]?.message?.reasoning_content ?? j?.choices?.[0]?.message?.reasoning, served: j?.model }),
  // 与 pi-ai buildParams 同字段、同顺序（非思考模型、无温度）。
  projectBody(cfg, model, kind, prev) {
    const compat = openaiCompat(cfg)
    const messages = [{ role: 'system', content: sysPrompt(model) }, { role: 'user', content: kind === 'plain' ? PONG : TOOL_PROMPT }]
    if (kind === 'toolResult') {
      const a = { role: 'assistant', content: prev.text ? prev.text : null }
      if (prev.reasoning && prev.reasoningField) a[prev.reasoningField] = prev.reasoning
      a.tool_calls = [{ id: prev.toolCall.id, type: 'function', function: { name: prev.toolCall.name, arguments: prev.toolCall.args } }]
      messages.push(a, { role: 'tool', tool_call_id: prev.toolCall.id, content: TOOL_RESULT })
    }
    const body = { model, messages, stream: true, stream_options: { include_usage: true } }
    if (compat.supportsStore) body.store = false
    body[compat.maxTokensField] = cfg.maxTokens
    if (kind !== 'plain') body.tools = [{ type: 'function', function: { name: TOOL.name, description: TOOL.description, parameters: TOOL.schema } }]
    return body
  },
  analyze(r) {
    const a = { text: '', reasoning: '', reasoningField: null, toolCalls: [], finish: [], usage: null, error: null }
    const calls = new Map()
    let chunks = 0
    for (const ev of r.events ?? []) {
      if (ev.data === '[DONE]') continue
      const j = tryJSON(ev.data)
      if (!j) continue
      if (j.error) { a.error = `流中返回错误: ${typeof j.error === 'string' ? j.error : j.error.message ?? JSON.stringify(j.error)}`; continue }
      chunks++
      if (j.usage) a.usage = j.usage
      const ch = Array.isArray(j.choices) ? j.choices[0] : undefined
      if (!ch) continue
      if (!j.usage && ch.usage) a.usage = ch.usage
      if (ch.finish_reason) a.finish.push(ch.finish_reason)
      const d = ch.delta ?? {}
      if (typeof d.content === 'string') a.text += d.content
      for (const f of ['reasoning_content', 'reasoning', 'reasoning_text']) {
        if (typeof d[f] === 'string' && d[f]) { a.reasoning += d[f]; a.reasoningField ??= f; break }
      }
      for (const tc of d.tool_calls ?? []) {
        const k = tc.index ?? 0
        const c = calls.get(k) ?? { id: '', name: '', args: '' }
        if (tc.id) c.id = tc.id
        if (tc.function?.name) c.name = tc.function.name
        if (tc.function?.arguments) c.args += tc.function.arguments
        calls.set(k, c)
      }
    }
    a.toolCalls = [...calls.values()]
    if (!a.error) {
      if (!/event-stream/i.test(r.contentType) && chunks === 0) {
        a.error = `网关没有按 SSE 流式返回（content-type: ${r.contentType || '无'}），项目收到的是空流`
        a.tips = ['网关需支持 stream: true（Server-Sent Events）；检查网关/反向代理是否关闭了流式或缓冲了响应']
      } else if (chunks === 0) {
        a.error = '流里没有任何数据块'
      } else if (a.finish.length === 0) {
        a.error = 'Stream ended without finish_reason（pi-ai 原文）：网关的流没有给 finish_reason'
        a.tips = ['网关应在最后一个 chunk 带 finish_reason；否则需在 llm-pi-ai 路由加 compat: { supportsFinishReason: false }']
      } else if (!KNOWN_FINISH.has(a.finish.at(-1))) {
        a.error = `Provider finish_reason: ${a.finish.at(-1)}（pi-ai 只认 stop/length/tool_calls 等，会当作错误）`
      }
    }
    return a
  },
  variants(kind) {
    if (kind === 'toolResult') {
      return [
        { label: 'assistant.content 由 null 改为 ""', mut: b => { b.messages[2].content ??= '' }, fix: '网关不接受 content: null（pi-ai 对带工具调用的 assistant 消息默认发 null）→ llm-pi-ai 路由加 compat: { requiresAssistantAfterToolResult: true } 或换网关' },
        { label: 'assistant 消息补 reasoning_content: ""', mut: b => { b.messages[2].reasoning_content ??= '' }, fix: '网关/模型要求回传 reasoning_content（DeepSeek 思考模式等）→ llm-pi-ai 路由加 compat: { requiresReasoningContentOnAssistantMessages: true }' },
        { label: 'tool 消息补 name 字段', mut: b => { b.messages[3].name = TOOL.name }, fix: '网关要求 tool 消息带 name → llm-pi-ai 路由加 compat: { requiresToolResultName: true }' },
      ]
    }
    return [
      { label: '去掉 store', mut: b => { delete b.store }, fix: '网关不接受 store 参数 → llm-pi-ai 路由加 compat: { supportsStore: false }' },
      { label: 'max_completion_tokens 改为 max_tokens', mut: b => { if ('max_completion_tokens' in b) { b.max_tokens = b.max_completion_tokens; delete b.max_completion_tokens } }, fix: '网关不认 max_completion_tokens → llm-pi-ai 路由加 compat: { maxTokensField: max_tokens }' },
      { label: '去掉 stream_options', mut: b => { delete b.stream_options }, fix: '网关不接受 stream_options → llm-pi-ai 路由加 compat: { supportsUsageInStreaming: false }' },
      { label: '输出上限降到 4096', mut: b => { for (const k of ['max_completion_tokens', 'max_tokens']) if (k in b) b[k] = 4096 }, fix: '输出上限超过模型/网关允许值 → 调小 RC_LLM_MAX_TOKENS（按模型文档，如 4096 / 8192）' },
      { label: '最简流式（只留 model/messages/stream' + (kind === 'tools' ? '/tools' : '') + '）', minimal: true, mut: b => { for (const k of Object.keys(b)) if (!['model', 'messages', 'stream', 'tools'].includes(k)) delete b[k] } },
    ]
  },
  synthCall: () => ({ id: 'call_llmcheck01', name: TOOL.name, args: '{"timezone":"Asia/Singapore"}' }),
}

const ANTHROPIC = {
  name: 'anthropic-messages',
  headers: cfg => ({ 'x-api-key': cfg.apiKey, 'anthropic-version': '2023-06-01' }),
  modelsURL: cfg => joinURL(cfg.baseURL, '/v1/models'),
  chatURL: cfg => joinURL(cfg.baseURL, '/v1/messages'),
  parseModels: j => (Array.isArray(j?.data) ? j.data.map(m => m.id).filter(Boolean) : null),
  basicBody: (cfg, model) => ({ model, max_tokens: 256, messages: [{ role: 'user', content: PONG }] }),
  basicText: j => ({
    text: (j?.content ?? []).filter(b => b.type === 'text').map(b => b.text).join(''),
    reasoning: (j?.content ?? []).filter(b => b.type === 'thinking').map(b => b.thinking).join(''),
    served: j?.model,
  }),
  // 与 pi-ai anthropic-messages 同结构：system 数组 + cache_control，工具上带 cache_control。
  projectBody(cfg, model, kind, prev) {
    const messages = [{ role: 'user', content: [{ type: 'text', text: kind === 'plain' ? PONG : TOOL_PROMPT }] }]
    if (kind === 'toolResult') {
      const content = [...(prev.blocks ?? []).filter(b => b.type === 'thinking' && b.signature).map(b => ({ type: 'thinking', thinking: b.thinking, signature: b.signature }))]
      if (prev.text) content.push({ type: 'text', text: prev.text })
      content.push({ type: 'tool_use', id: prev.toolCall.id, name: prev.toolCall.name, input: tryJSON(prev.toolCall.args) ?? {} })
      messages.push({ role: 'assistant', content }, { role: 'user', content: [{ type: 'tool_result', tool_use_id: prev.toolCall.id, content: TOOL_RESULT }] })
    }
    const body = { model, messages, max_tokens: cfg.maxTokens, stream: true, system: [{ type: 'text', text: sysPrompt(model), cache_control: { type: 'ephemeral' } }] }
    if (kind !== 'plain') body.tools = [{ name: TOOL.name, description: TOOL.description, input_schema: TOOL.schema, cache_control: { type: 'ephemeral' } }]
    return body
  },
  analyze(r) {
    const a = { text: '', reasoning: '', toolCalls: [], finish: [], usage: null, error: null, blocks: [] }
    let stopped = false
    for (const ev of r.events ?? []) {
      const j = tryJSON(ev.data)
      if (!j) continue
      const type = j.type ?? ev.event
      if (type === 'error' || j.error) { a.error = `流中返回错误: ${j.error?.message ?? JSON.stringify(j.error ?? j)}`; continue }
      if (type === 'message_start') a.usage = j.message?.usage ?? null
      else if (type === 'content_block_start') {
        const cb = j.content_block ?? {}
        a.blocks[j.index ?? a.blocks.length] = { type: cb.type, text: cb.text ?? '', thinking: cb.thinking ?? '', signature: cb.signature ?? '', id: cb.id, name: cb.name, json: '' }
      } else if (type === 'content_block_delta') {
        const b = a.blocks[j.index] ?? (a.blocks[j.index] = { type: 'text', text: '', thinking: '', signature: '', json: '' })
        const d = j.delta ?? {}
        if (d.type === 'text_delta') { b.text += d.text; a.text += d.text }
        else if (d.type === 'thinking_delta') { b.thinking += d.thinking; a.reasoning += d.thinking }
        else if (d.type === 'signature_delta') b.signature += d.signature
        else if (d.type === 'input_json_delta') b.json += d.partial_json
      } else if (type === 'message_delta') {
        if (j.delta?.stop_reason) a.finish.push(j.delta.stop_reason)
        if (j.usage) a.usage = { ...a.usage, ...j.usage }
      } else if (type === 'message_stop') stopped = true
    }
    a.toolCalls = a.blocks.filter(b => b?.type === 'tool_use').map(b => ({ id: b.id, name: b.name, args: b.json || '{}' }))
    if (!a.error) {
      if (!(r.events ?? []).length) {
        a.error = `网关没有按 SSE 流式返回（content-type: ${r.contentType || '无'}）`
      } else if (!stopped && a.finish.length === 0) {
        a.error = '流提前结束：没有 message_stop / stop_reason'
      }
    }
    return a
  },
  variants(kind) {
    if (kind === 'toolResult') {
      return [
        { label: 'tool_result.content 改为文本块数组', mut: b => { b.messages[2].content[0].content = [{ type: 'text', text: TOOL_RESULT }] }, fix: '网关要求 tool_result 内容为数组格式（少见），建议换 openai-completions 协议' },
      ]
    }
    return [
      { label: '去掉 cache_control', mut: b => { for (const s of b.system ?? []) delete s.cache_control; for (const t of b.tools ?? []) delete t.cache_control }, fix: '网关不接受 cache_control → llm-pi-ai 路由加 cacheRetention: none，或换 openai-completions 协议' },
      { label: 'max_tokens 降到 4096', mut: b => { b.max_tokens = 4096 }, fix: '输出上限超过模型/网关允许值 → 调小 RC_LLM_MAX_TOKENS' },
      { label: 'system 改为纯字符串', mut: b => { b.system = b.system?.map(s => s.text).join('\n') }, fix: '网关只接受字符串形式的 system（少见），建议换 openai-completions 协议' },
    ]
  },
  synthCall: () => ({ id: 'toolu_llmcheck01', name: TOOL.name, args: '{"timezone":"Asia/Singapore"}' }),
}

function usageText(u) {
  if (!u) return 'usage: 无（项目里 token 计量会显示 0）'
  const i = u.prompt_tokens ?? u.input_tokens
  const o = u.completion_tokens ?? u.output_tokens
  return `tokens 入 ${i ?? '?'} / 出 ${o ?? '?'}`
}

async function stepModels(cfg, P) {
  const r = await call(cfg, { method: 'GET', url: P.modelsURL(cfg), headers: P.headers(cfg), label: '模型列表' })
  if (r.error) { reportHttpFailure('模型列表 GET /models', r, cfg, {}, 'FAIL'); return { networkDead: true } }
  if (r.status === 404 || r.status === 405) { record('INFO', '模型列表 GET /models', `网关没有这个接口（HTTP ${r.status}），不影响使用`); return {} }
  if (r.status < 200 || r.status >= 300) { reportHttpFailure('模型列表 GET /models', r, cfg, {}, 'WARN'); return {} }
  const ids = P.parseModels(r.json)
  if (!ids) { record('INFO', '模型列表 GET /models', `返回格式无法识别: ${clip(r.text, 160)}`); return {} }
  record('PASS', '模型列表 GET /models', `共 ${ids.length} 个（${ms(r.totalMs)}）`)
  for (const m of cfg.models) {
    if (ids.includes(m)) record('PASS', `模型「${m}」`, '在网关模型列表中')
    else {
      const near = ids.filter(id => id.toLowerCase().includes(m.toLowerCase().split(/[/:]/).pop()) || m.toLowerCase().includes(id.toLowerCase().split(/[/:]/).pop())).slice(0, 6)
      record('WARN', `模型「${m}」`, '不在网关模型列表中（有的网关列表不全，以下面对话测试为准）', [near.length ? `相近的: ${near.join(', ')}` : `列表前 10 个: ${ids.slice(0, 10).join(', ')}`])
    }
  }
  return { ids }
}

async function stepBasic(cfg, P, model) {
  const title = '基础对话（非流式，最简参数）'
  const r = await call(cfg, { url: P.chatURL(cfg), headers: P.headers(cfg), body: P.basicBody(cfg, model), label: title })
  if (r.error || r.status < 200 || r.status >= 300) { reportHttpFailure(title, r, cfg, { model }); return false }
  if (!r.json) {
    record('FAIL', title, `响应不是 JSON: ${clip(r.text, 200)}`)
    if (/<html/i.test(r.text)) hint('返回的是网页：RC_LLM_BASE_URL 很可能填成了网站/控制台地址')
    return false
  }
  const { text, reasoning, served } = P.basicText(r.json)
  if (text) record('PASS', title, `回复「${clip(text, 60)}」（${ms(r.totalMs)}）`)
  else if (reasoning) record('WARN', title, '只返回了思考内容，没有正文（思考模型输出上限不够时常见）')
  else { record('FAIL', title, `响应里没有回复文本: ${clip(r.text, 200)}`); return false }
  if (served && served !== model) record('INFO', '实际模型', `网关返回 model=${served}`)
  return true
}

async function bisect(cfg, P, model, kind, body) {
  out(`        ${C.d}参数排查：每次只改一处，重发同一请求…${C.x}`)
  const ok = []
  let minimalOk = false
  for (const v of P.variants(kind)) {
    const b = structuredClone(body)
    v.mut(b)
    if (JSON.stringify(b) === JSON.stringify(body)) continue
    const r = await call(cfg, { url: P.chatURL(cfg), headers: P.headers(cfg), body: b, stream: true, label: `排查: ${v.label}` })
    const a = !r.error && r.status >= 200 && r.status < 300 ? P.analyze(r) : null
    const good = a && !a.error
    out(`        ${good ? `${C.g}✔${C.x}` : `${C.r}✖${C.x}`} ${v.label}${good ? '' : `${C.d} — ${r.error ? r.error.message : a?.error ?? `HTTP ${r.status}: ${clip(errorMessageOf(r), 120)}`}${C.x}`}`)
    if (good && v.minimal) minimalOk = true
    else if (good) ok.push(v)
  }
  if (ok.length) for (const v of ok) hint(`根因：「${v.label}」后成功 → ${v.fix}`)
  else if (minimalOk) hint('单改一处都不行、最简请求可以：网关同时拒绝了多个参数（store / max_completion_tokens / stream_options），把上面对应的 compat 都加上')
  else hint('改参数也不行：问题不在请求参数，按上面的报错信息处理（模型名、权限、网关故障等）')
}

async function stepProject(cfg, P, model, kind, prev) {
  const titles = { plain: '项目同款流式请求', tools: '工具调用（function calling）', toolResult: '工具结果回传（第二轮）' }
  const title = titles[kind]
  const body = P.projectBody(cfg, model, kind, prev)
  const r = await call(cfg, { url: P.chatURL(cfg), headers: P.headers(cfg), body, stream: true, label: title })
  if (r.error || r.status < 200 || r.status >= 300) {
    reportHttpFailure(title, r, cfg, { model })
    const modelIssue = !r.error && explainStatus(r, cfg, { model }).tips.some(t => t.startsWith('模型名'))
    if (!r.error && !modelIssue && ![401, 402, 403, 429].includes(r.status) && r.status < 500) await bisect(cfg, P, model, kind, body)
    return null
  }
  const a = P.analyze(r)
  if (a.error) {
    record('FAIL', title, a.error)
    for (const t of a.tips ?? []) hint(t)
    return null
  }
  const timing = `首字节 ${ms(r.ttfbMs)} · 总计 ${ms(r.totalMs)} · ${usageText(a.usage)}`
  if (kind === 'plain') {
    if (a.text) record('PASS', title, `回复「${clip(a.text, 60)}」（${timing}）`)
    else if (a.reasoning) record('WARN', title, `只有思考内容、没有正文（finish=${a.finish.at(-1)}）`)
    else record('FAIL', title, '流里没有正文')
    if (a.finish.includes('length') || a.finish.includes('max_tokens')) hint('输出被截断（length）：调大 RC_LLM_MAX_TOKENS')
    return a
  }
  if (kind === 'tools') {
    const tc = a.toolCalls[0]
    if (tc) {
      const args = tryJSON(tc.args)
      if (!tc.name) record('FAIL', title, '工具调用缺少函数名')
      else if (!args) record('FAIL', title, `工具参数不是合法 JSON: ${clip(tc.args, 120)}`)
      else record('PASS', title, `模型调用 ${tc.name}(${JSON.stringify(args)})（${timing}）`)
      if (!tc.id) record('WARN', '工具调用 id', '网关没返回 tool call id，第二轮回传结果可能失败')
      return { ...a, toolCall: { ...tc, id: tc.id || P.synthCall().id, args: args ? JSON.stringify(args) : tc.args } }
    }
    record('WARN', title, `请求被接受，但模型没有调用工具，直接回答了「${clip(a.text, 60)}」`)
    hint('ResearchCopilot 的文献检索、读写文件都靠工具调用：确认该模型支持 function calling、网关会透传 tools 参数')
    return { ...a, toolCall: P.synthCall(), synthetic: true }
  }
  // toolResult
  const note = prev.synthetic ? '（用构造的工具调用测试）' : ''
  if (a.text) record('PASS', title, `模型读到了工具结果: 「${clip(a.text, 60)}」${note}（${timing}）`)
  else if (a.toolCalls.length) record('PASS', title, `格式被接受，模型又发起了一次工具调用${note}`)
  else record('WARN', title, `请求被接受但没有回复内容${note}`)
  return a
}

async function runModel(cfg, P, model) {
  out('')
  out(`${C.b}▶ 模型 ${model}${C.x}`)
  const basicOk = await stepBasic(cfg, P, model)
  const plain = await stepProject(cfg, P, model, 'plain')
  if (!basicOk && !plain) {
    record('SKIP', '工具调用 / 工具结果回传', '基础对话都不通，先解决上面的问题')
    return
  }
  const tools = await stepProject(cfg, P, model, 'tools')
  if (!tools) {
    record('SKIP', '工具结果回传（第二轮）', '工具调用请求没通过')
    return
  }
  await stepProject(cfg, P, model, 'toolResult', tools)
}

// ───────────────────────────── 主流程 ─────────────────────────────

async function main() {
  const args = parseArgs(process.argv.slice(2))
  VERBOSE = args.verbose
  const envInfo = loadEnv(args)
  const cfg = resolveConfig(envInfo.vars, args)
  out(`${C.b}ResearchCopilot 模型接口诊断 llm-check v${VERSION}${C.x}  ${C.d}${new Date().toISOString()} · Node ${process.versions.node} · ${os.platform()}-${os.arch()}${C.x}`)

  let ok = checkConfig(cfg, envInfo)
  if (ok) ok = await checkNetwork(cfg)
  if (ok) {
    const P = cfg.api === 'anthropic-messages' ? ANTHROPIC : cfg.api === 'openai-completions' ? OPENAI : null
    section(`3 接口测试（${cfg.api}，按项目实际请求参数）`)
    if (!P) {
      record('WARN', '协议', `${cfg.api} 本脚本未覆盖；只测 openai-completions / anthropic-messages（可用 --api 指定）`)
    } else {
      const m = await stepModels(cfg, P)
      if (!m.networkDead) for (const model of cfg.models) await runModel(cfg, P, model)
    }
  }

  // 汇总
  section('结论')
  const fails = results.filter(r => r.status === 'FAIL')
  const warns = results.filter(r => r.status === 'WARN')
  const passes = results.filter(r => r.status === 'PASS')
  out(`通过 ${passes.length} · 注意 ${warns.length} · 失败 ${fails.length}`)
  if (!fails.length) {
    out(`${C.g}${C.b}✔ 接口正常：ResearchCopilot 用这套配置可以调通模型。${C.x}`)
    out('  如果界面里仍然失败：确认用 start-web.sh 启动（才会读 .env）、启动后改过 .env 要重启、')
    out('  以及 设置→模型 / 输入框里选中的模型就是这里测的模型（Web 里保存的选择会覆盖 .env）。')
  } else {
    out(`${C.r}${C.b}✖ 有 ${fails.length} 项失败，第一处: ${fails[0].title} — ${fails[0].detail}${C.x}`)
  }
  if (fixes.length) {
    out('')
    out(`${C.b}建议按顺序处理:${C.x}`)
    fixes.forEach((f, i) => out(`  ${i + 1}. ${f}`))
    if (fixes.some(f => f.includes('compat'))) {
      out(`  ${C.d}注: compat 写在 packages/research/bundle/cordis.patch.yml 的 llm-pi-ai → providers 路由里（目前未开放成环境变量）。${C.x}`)
    }
  }
  if (!args.verbose && fails.length) out(`${C.d}加 -v 可看每个请求/响应原文（key 已遮盖）。${C.x}`)

  if (args.report) {
    fs.writeFileSync(args.report, `${transcript.join('\n')}\n`)
    console.log(`报告已保存: ${path.resolve(args.report)}`)
  }
  process.exitCode = fails.length ? 1 : 0
}

main().catch((err) => {
  console.error(redact(`llm-check 内部错误: ${err?.stack ?? err}`))
  process.exitCode = 1
})
