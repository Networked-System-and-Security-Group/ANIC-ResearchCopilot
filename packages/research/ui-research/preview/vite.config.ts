/**
 * View preview of the ResearchCopilot research UI (implementation plan F5): renders the overview page, the mode
 * pages, every research sidebar tab and the Turn cards from a research workspace, outside the dsh shell, so
 * they can be checked and screenshotted in a browser. Dev-only; not part of the build.
 *
 *   RC_PREVIEW_DIR=/tmp/rc-preview node <vite>/bin/vite.js --config packages/research/ui-research/preview/vite.config.ts
 *
 * `/api/file?path=` serves files under RC_PREVIEW_DIR only (the same route the shell offers); `/fixture/turn.json`
 * is the Turn written by make_fixture.py.
 */
import { createReadStream, existsSync, statSync } from 'node:fs'
import { dirname, extname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '../../../..')
const data = resolve(process.env['RC_PREVIEW_DIR'] ?? '/tmp/rc-preview')
const pnpm = (name: string) => resolve(repo, 'node_modules/.pnpm', name)
const TYPES: Record<string, string> = { '.json': 'application/json', '.png': 'image/png', '.md': 'text/markdown', '.zip': 'application/zip', '.jsonl': 'text/plain' }

export default defineConfig({
  root: here,
  resolve: {
    alias: [
      { find: '@deepseek-ai/dsh-client-ui-primitives', replacement: resolve(here, 'primitives.ts') },
      { find: '@deepseek-ai/dsh-util-workspace-path', replacement: resolve(repo, 'packages/util/workspace-path/src/index.ts') },
      { find: '@deepseek-ai/dsh-typert-protocol', replacement: resolve(repo, 'packages/typert/protocol/src/remote-error.ts') },
      { find: /^clsx$/, replacement: resolve(pnpm('clsx@2.1.1'), 'node_modules/clsx/dist/clsx.mjs') },
      { find: /^react-dom\/client$/, replacement: resolve(pnpm('react-dom@18.3.1_react@18.3.1'), 'node_modules/react-dom/client.js') },
      { find: /^react-dom$/, replacement: resolve(pnpm('react-dom@18.3.1_react@18.3.1'), 'node_modules/react-dom/index.js') },
      { find: /^react\/jsx-runtime$/, replacement: resolve(pnpm('react@18.3.1'), 'node_modules/react/jsx-runtime.js') },
      { find: /^react\/jsx-dev-runtime$/, replacement: resolve(pnpm('react@18.3.1'), 'node_modules/react/jsx-dev-runtime.js') },
      { find: /^react$/, replacement: resolve(pnpm('react@18.3.1'), 'node_modules/react/index.js') },
    ],
  },
  server: { port: 5199, strictPort: true, fs: { allow: [repo, data] } },
  plugins: [{
    name: 'rc-preview-files',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = new URL(req.url ?? '/', 'http://localhost')
        let file = ''
        if (url.pathname === '/api/file') file = resolve(url.searchParams.get('path') ?? '')
        else if (url.pathname === '/fixture/turn.json') file = resolve(data, 'turn.json')
        else return next()
        if (!file.startsWith(data + '/') || !existsSync(file) || !statSync(file).isFile()) { res.statusCode = 404; res.end('not found'); return }
        res.setHeader('Content-Type', TYPES[extname(file)] ?? 'application/octet-stream')
        res.setHeader('Cache-Control', 'no-store')
        createReadStream(file).pipe(res)
      })
    },
  }],
})
