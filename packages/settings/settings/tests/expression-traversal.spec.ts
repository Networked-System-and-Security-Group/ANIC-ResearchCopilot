/** Path edits beneath a `!!js` container inherited from a bundle layer. */
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, expect, it, vi } from 'vitest'
import { parse } from 'yaml'
import z from '@deepseek-ai/schemastery'
import { configurationFixture } from './configuration-fixture.ts'

const schema = z.object({
  ordinary: z.string(),
  providers: z.dict(z.object({ endpoint: z.string(), models: z.array(z.string()).default([]) })).default({}).volatile(),
})

/** The bundle derives the whole `providers` dict from the environment, as the research bundle does. */
const ROOT_EXPR = '!!js "(process.env.SETTINGS_EXPR_URL ? { gw: { endpoint: process.env.SETTINGS_EXPR_URL, models: [\'a\'] } } : {})"'

afterEach(() => { vi.unstubAllEnvs() })

async function withExpressionBundle(providers: string) {
  const fixture = await configurationFixture({ schema, hmr: false })
  await fixture.ctx.fiber.dispose()
  writeFileSync(join(fixture.profile.dir, 'node_modules', 'test-bundle', 'cordis.patch.yml'), [
    '- insert:',
    '    - { id: config-editor, name: "cordis:editor" }',
    '    - { id: settings, name: "cordis:settings" }',
    '    - { id: default-model, name: "cordis:model", config: { provider: test, model: original } }',
    '    - id: first',
    '      name: cordis:probe',
    '      config:',
    '        ordinary: fixed',
    `        providers: ${providers}`,
    '',
  ].join('\n'))
  const ctx = await fixture.start()
  const value = (): unknown => ctx.settings.describe().find(row => row.ns === 'first')!.value
  const stored = (): unknown => (parse(readFileSync(fixture.profile.patchPath, 'utf8')) as Array<{ id?: string; config?: unknown }> | null)
    ?.find(row => row.id === 'first')?.config
  return { ...fixture, ctx, value, stored }
}

it('edits beneath an inherited expression container', async () => {
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://env.test')
  const { ctx, value } = await withExpressionBundle(ROOT_EXPR)
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['a'] } } })
  await ctx.settings.mutate('first', [{ op: 'set', path: ['providers', 'gw', 'models'], value: ['b'] }])
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['b'] } } })
  await ctx.settings.update('first', { providers: { gw: { models: ['c'] } } })
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['c'] } } })
})

it('returns to the expression once an added sibling is removed again', async () => {
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://env.test')
  const { ctx, value, stored, start } = await withExpressionBundle(ROOT_EXPR)
  await ctx.settings.mutate('first', [{ op: 'set', path: ['providers', 'other'], value: { endpoint: 'https://o.test' } }])
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['a'] }, other: { endpoint: 'https://o.test', models: [] } } })
  await ctx.settings.mutate('first', [{ op: 'unset', path: ['providers', 'other'] }])
  expect(stored()).toBeUndefined()
  // The route keeps following the environment instead of a snapshot taken at edit time.
  await ctx.fiber.dispose()
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://moved.test')
  const restarted = await start()
  expect(restarted.settings.describe().find(row => row.ns === 'first')!.value)
    .toEqual({ providers: { gw: { endpoint: 'https://moved.test', models: ['a'] } } })
})

it('does not snapshot the expression when unsetting a key it derives', async () => {
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://env.test')
  const { ctx, value, stored } = await withExpressionBundle(ROOT_EXPR)
  await ctx.settings.mutate('first', [{ op: 'unset', path: ['providers', 'gw'] }])
  expect(stored()).toBeUndefined()
  await ctx.settings.mutate('first', [{ op: 'set', path: ['providers', 'gw', 'endpoint'], value: 'https://x.test' }])
  await ctx.settings.mutate('first', [{ op: 'unset', path: ['providers', 'gw', 'endpoint'] }])
  expect(stored()).toBeUndefined()
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['a'] } } })
})

it('keeps a nested expression dynamic when the edit nets out', async () => {
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://env.test')
  const { ctx, value, stored } = await withExpressionBundle('{ gw: !!js "({ endpoint: process.env.SETTINGS_EXPR_URL, models: [\'a\'] })" }')
  await ctx.settings.mutate('first', [{ op: 'set', path: ['providers', 'gw', 'models'], value: ['n'] }])
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['n'] } } })
  await ctx.settings.mutate('first', [{ op: 'set', path: ['providers', 'gw', 'models'], value: ['a'] }])
  expect(stored()).toBeUndefined()
})

it('resets to the expression', async () => {
  vi.stubEnv('SETTINGS_EXPR_URL', 'https://env.test')
  const { ctx, value, stored } = await withExpressionBundle(ROOT_EXPR)
  await ctx.settings.update('first', { providers: { gw: { models: ['c'] } } })
  await ctx.settings.replace('first', {})
  expect(stored()).toBeUndefined()
  expect(value()).toEqual({ providers: { gw: { endpoint: 'https://env.test', models: ['a'] } } })
})

it('overlays live fields on a non-volatile expression container without writing a broken expression map', async () => {
  const nested = z.object({ ordinary: z.string(), nested: z.object({ live: z.number().default(3).volatile() }) })
  const fixture = await configurationFixture({ schema: nested, hmr: false })
  await fixture.ctx.fiber.dispose()
  writeFileSync(fixture.profile.patchPath, '- id: first\n  config:\n    ordinary: fixed\n    nested: !!js "({ live: 3 })"\n')
  const ctx = await fixture.start()
  await ctx.settings.mutate('first', [{ op: 'set', path: ['nested', 'live'], value: 8 }])
  expect(ctx.settings.describe().find(row => row.ns === 'first')!.value).toEqual({ nested: { live: 8 } })
  expect(readFileSync(fixture.profile.patchPath, 'utf8')).not.toContain('__jsExpr')
})
