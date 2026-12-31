import { apiClient } from './client'
import { isBackendUnavailable } from './adminSettings'

export const DEFAULT_RUN_LIMIT = 20

const mocksEnabled = () => import.meta.env.VITE_USE_MOCKS === 'true'

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function normalizeRun(raw, index) {
  const snapshot = raw.error_snapshot ?? raw.error ?? null
  const rawRecords = raw.records_ingested ?? raw.records ?? null
  const records = rawRecords === null ? Number.NaN : Number(rawRecords)
  return {
    id: String(raw.id ?? `run-${index}`),
    status: raw.status || 'completed',
    started_at: raw.started_at ?? null,
    finished_at: raw.finished_at ?? null,
    duration_seconds: Number.isFinite(Number(raw.duration_seconds)) ? Number(raw.duration_seconds) : null,
    records_ingested: Number.isFinite(records) ? records : null,
    correlation_id: raw.correlation_id ?? null,
    error_snapshot: snapshot
      ? {
          category: snapshot.category ?? null,
          failed_step: snapshot.failed_step ?? null,
          message: snapshot.message ?? snapshot.redacted_message ?? null,
        }
      : null,
  }
}

const MOCK_ANCHOR = Date.UTC(2026, 11, 29, 12, 0, 0)
const SIX_HOURS = 6 * 60 * 60 * 1000

const MOCK_ERRORS = [
  { category: 'rate_limit', failed_step: 'fetch_listings', message: 'HTTP 429 Too Many Requests received on page 4' },
  { category: 'source_layout_changed', failed_step: 'parse_listing', message: 'Selector .job-card matched 0 elements' },
  { category: 'temporary_network', failed_step: 'fetch_listings', message: 'ConnectionResetError: connection reset by peer' },
]

function seedFrom(key) {
  return Array.from(String(key)).reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
}

function buildMockRuns(key) {
  const seed = seedFrom(key)
  return Array.from({ length: 8 }, (_, i) => {
    const started = MOCK_ANCHOR - i * SIX_HOURS - ((seed + i * 7) % 20) * 60 * 1000
    const failed = (seed + i) % 5 === 3
    const running = i === 0 && seed % 3 === 0
    const duration = 45 + ((seed * (i + 3)) % 260)
    return {
      id: `mock-${key}-${i + 1}`,
      status: running ? 'running' : failed ? 'failed' : 'completed',
      started_at: new Date(started).toISOString(),
      finished_at: running ? null : new Date(started + duration * 1000).toISOString(),
      records_ingested: running ? null : failed ? (seed + i) % 9 : 40 + ((seed * (i + 2)) % 110),
      correlation_id: `corr_${String(key).slice(0, 6)}_${i + 1}`,
      error_snapshot: failed ? MOCK_ERRORS[(seed + i) % MOCK_ERRORS.length] : null,
    }
  })
}

async function loadRuns(key, limit) {
  if (!mocksEnabled()) {
    try {
      const data = await apiClient(`/admin/sources/${encodeURIComponent(key)}/runs?limit=${limit}`)
      const list = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
      return { items: list.map(normalizeRun), usedMock: false }
    } catch (err) {
      if (!isBackendUnavailable(err)) throw err
    }
  }
  await sleep(200)
  return { items: buildMockRuns(key).map(normalizeRun), usedMock: true }
}

const pendingLoads = new Map()

/**
 * Recent runs of one scraper source, newest first.
 * Identical concurrent calls (React StrictMode, a double click on Refresh) share one request.
 * @returns {Promise<{items: Array, usedMock: boolean}>}
 */
export function listSourceRuns(key, { limit = DEFAULT_RUN_LIMIT } = {}) {
  const requestKey = `${key}|${limit}`
  if (!pendingLoads.has(requestKey)) {
    pendingLoads.set(
      requestKey,
      loadRuns(key, limit).finally(() => {
        pendingLoads.delete(requestKey)
      })
    )
  }
  return pendingLoads.get(requestKey)
}