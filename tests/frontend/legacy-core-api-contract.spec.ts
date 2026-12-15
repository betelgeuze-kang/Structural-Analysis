import { expect, test } from '@playwright/test'
import { buildCoreApiContractSnapshot } from '../../src/App'
import type { JsonRecord, ResourceState } from '../../src/workbench/resourceModel'

const INPUT = `sha256:${'1'.repeat(64)}`
const OTHER_INPUT = `sha256:${'2'.repeat(64)}`

function resource(source: string, data: JsonRecord): ResourceState {
  return { status: 'ready', source, data, error: '' }
}

function pair(result: JsonRecord = {}, report: JsonRecord = {}) {
  return [
    resource('./evidence/result.json', {
      status: 'ready',
      analysis_type: 'model_health',
      engine_version: '0.3.0',
      input_checksum: INPUT,
      claim_boundary_version: 'developer-preview-core-api-v1',
      unsupported_features: [],
      metrics: { node_count: 1, element_count: 0 },
      ...result,
    }),
    resource('./evidence/report.json', {
      status: 'pass',
      engine_version: '0.3.0',
      input_checksum: INPUT,
      contract_pass: true,
      developer_preview_blocked_fields: [],
      ...report,
    }),
  ] as const
}

test('matching legacy result and report retain contract-ready status and show both sources', () => {
  const snapshot = buildCoreApiContractSnapshot(...pair())
  expect(snapshot.statusLabel).toBe('Core API contract ready')
  expect(snapshot.tone).toBe('ok')
  expect(snapshot.sourceLabel).toBe('evidence/result.json + evidence/report.json')
  expect(snapshot.note).toContain('input checksum match')
  expect(snapshot.note).toContain('independent approval is not established')
})

for (const reference of ['not_run', 'pass']) {
  test(`matching pair with optional reference state ${reference} is not independent approval`, () => {
    const snapshot = buildCoreApiContractSnapshot(...pair({}, {
      execution_contract_pass: true,
      reference_comparison_status: reference,
      independent_approval_status: 'not_established',
    }))
    expect(snapshot.tone).toBe('ok')
    expect(snapshot.note).toContain('independent approval is not established')
  })
}

const blocked: [string, JsonRecord, JsonRecord, string?][] = [
  ['different input', {}, { input_checksum: OTHER_INPUT }, 'input checksum mismatch'],
  ['missing input', { input_checksum: undefined }, {}, 'input checksum unavailable'],
  ['empty report input', {}, { input_checksum: ' ' }, 'input checksum unavailable'],
  ['different engine', {}, { engine_version: '0.4.0' }, 'engine_version mismatch'],
  ['different canonical model', { canonical_model_checksum: INPUT }, {
    canonical_model_checksum: OTHER_INPUT,
  }, 'canonical_model_checksum mismatch'],
  ['invalid canonical checksum type', { canonical_model_checksum: {} }, {}, 'canonical_model_checksum invalid'],
  ['blocked result', { status: 'blocked' }, {}],
  ['degraded result', { status: 'degraded' }, {}],
  ['unsupported result', { unsupported_features: [{ kind: 'synthetic' }] }, {}],
  ['blocked report', {}, { status: 'blocked' }],
  ['blocked fields with passing status', {}, { developer_preview_blocked_fields: ['synthetic'] }],
  ['missing report status', {}, { status: undefined }],
  ['string pass flag', {}, { contract_pass: 'true' }],
  ['reference mismatch', {}, { reference_comparison_status: 'mismatch' }],
  ['negative execution status', {}, { execution_contract_pass: false }],
  ['unsupported approval claim', {}, { independent_approval_status: 'approved' }],
]

for (const [name, result, report, note] of blocked) {
  test(`ready is not shown for ${name}`, () => {
    const snapshot = buildCoreApiContractSnapshot(...pair(result, report))
    expect(snapshot.statusLabel).toBe('Core API contract blocked')
    expect(snapshot.tone).toBe('warn')
    if (note) expect(snapshot.note).toContain(note)
  })
}

test('unavailable historical artifact retains waiting state', () => {
  const [result, report] = pair()
  const snapshot = buildCoreApiContractSnapshot(result, { ...report, status: 'missing', data: null })
  expect(snapshot.tone).toBe('missing')
  expect(snapshot.sourceLabel).toBe('not loaded')
})
