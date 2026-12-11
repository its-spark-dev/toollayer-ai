import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'

// A newer publication exists, but only revision 3 is deployed. The fixture also includes
// a second deployment so the console has to select its own by key.
function serveCatalog(hasSnapshot: boolean) {
  const publishedTool = { tool_name: 'published_only' }
  const pinnedTool = {
    tool_name: 'deployed_lookup',
    description: 'Look up a synthetic ticket',
    policy: {
      effect_class: 'read',
      requires_confirmation: false,
      access: { access_mode: 'public', allowed_roles: [] },
    },
  }
  const resources: Record<string, unknown> = {
    '/connectors': [{ connector_key: 'support-api', latest_version: '0.2.0' }],
    '/connectors/support-api/versions': [
      { version: '0.1.0', document_digest: 'sha256:previous', tool_count: 1 },
      { version: '0.2.0', document_digest: 'sha256:published', tool_count: 1 },
    ],
    '/connectors/support-api/versions/0.2.0': { document: { tools: [publishedTool] } },
    '/connectors/support-api/versions/0.2.0/adapters/openai': { provider: 'openai', version: '0.2.0', tools: [{ function: { name: 'published_only' } }], diagnostics: [] },
    '/connectors/support-api/versions/0.2.0/adapters/anthropic': { provider: 'anthropic', version: '0.2.0', tools: [], diagnostics: [] },
    '/connectors/support-api/versions/0.1.0/adapters/openai': { provider: 'openai', version: '0.1.0', tools: [{ function: { name: 'deployed_lookup', description: 'Earlier lookup schema' } }], diagnostics: [] },
    '/connectors/support-api/versions/0.1.0/adapters/anthropic': { provider: 'anthropic', version: '0.1.0', tools: [], diagnostics: [] },
    '/connectors/support-api/versions/0.1.0/draft': {
      revision: 1, proposed_version: '0.3.0', source: { digest: 'sha256:published' },
      analysis: { base_version: '0.1.0', operations: [{
        key: 'get /tickets', method: 'get', path: '/tickets', source_operation: null,
        diagnostics: [], tool: { ...pinnedTool, input_schema: { properties: {} } },
      }] },
      readiness: { ready: true, issues: [] }, review: { operations: [{
        operation_key: 'get /tickets', selection: 'included', description: pinnedTool.description,
        description_origin: 'source', effect_class: 'read', requires_confirmation: false,
        access_mode: 'public', allowed_roles: [],
      }] },
    },
    '/deployments': [
      { deployment_key: 'another-workspace', active_revision: 17 },
      { deployment_key: 'demo-workspace', active_revision: hasSnapshot ? 3 : null },
    ],
    '/deployments/demo-workspace/snapshots': hasSnapshot
      ? [{ revision: 3, active: true, snapshot_id: 'snap_three', snapshot_digest: 'sha256:three' }]
      : [],
    '/deployments/demo-workspace/snapshots/3': {
      document: { connectors: [{ tools: [pinnedTool] }] },
    },
  }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const path = new URL(url).pathname.replace('/admin/v1', '')
    if (!(path in resources)) throw new Error(`Unexpected request to ${path}`)
    return Response.json(resources[path])
  }))
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows the tools from the active snapshot even after a newer version is published', async () => {
  serveCatalog(true)
  render(<App />)
  await userEvent.click(screen.getByRole('button', { name: /4 · Deploy/ }))
  expect(await screen.findByText('deployed_lookup')).toBeVisible()
  expect(screen.queryByText('published_only')).toBeNull()
  expect(screen.getByText(/has active revision/)).toHaveTextContent('demo-workspace has active revision 3')
})

it('keeps a publication out of the deployment view until a snapshot exists', async () => {
  serveCatalog(false)
  render(<App />)
  await userEvent.click(screen.getByRole('button', { name: /3 · Publish/ }))
  expect(await within(screen.getByRole('table')).findByText('0.2.0')).toBeVisible()
  await userEvent.click(await screen.findByText('openai tool definitions · 0.2.0'))
  expect(screen.getByText(/"published_only"/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: /4 · Deploy/ }))
  expect(screen.queryByRole('heading', { name: /Tools this deployment/ })).toBeNull()
  expect(screen.queryByText(/has active revision/)).toBeNull()
})

it('opens the chosen publication for review without sending an OpenAPI document', async () => {
  serveCatalog(true)
  render(<App />)
  await userEvent.click(screen.getByRole('button', { name: /3 · Publish/ }))
  const previous = await screen.findByRole('row', { name: /0\.1\.0/ })
  await userEvent.click(within(previous).getByRole('button', { name: 'Open review draft' }))
  expect(await screen.findByRole('heading', { name: 'Review the proposal' })).toBeVisible()
  expect(screen.getByText(/Draft revision 1 from version 0.1.0/)).toBeVisible()
  await userEvent.click(screen.getByRole('tab', { name: 'OpenAI' }))
  expect(screen.getByTestId('pane-openai')).toHaveTextContent('Earlier lookup schema')
  expect(fetch).toHaveBeenCalledWith(
    expect.stringContaining('/versions/0.1.0/adapters/openai'),
    expect.objectContaining({ method: 'GET' }),
  )
  expect(fetch).toHaveBeenCalledWith(
    expect.stringContaining('/versions/0.1.0/draft'),
    expect.objectContaining({ method: 'POST', body: undefined }),
  )
})
