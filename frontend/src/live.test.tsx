import { act, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MantineProvider } from '@mantine/core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { saveReceipts } from './api/client'
import { FilePicker } from './components/FilePicker'
import { usePolled } from './hooks/usePolled'
import { renderRoute } from './test/render'

const json = (body: unknown, status = 200) => Promise.resolve(Response.json(body, { status }))

const game = (state: string, actions: string[] = []) => ({
  id: 1,
  state,
  created_at: '2026-10-09T00:00:00Z',
  updated_at: '2026-10-09T00:00:00Z',
  actions,
  archivable: false,
})

const run = (status: string, error_code: string | null = null) => ({
  id: 1,
  status,
  started_at: '2026-10-09T00:00:00Z',
  finished_at: null,
  seed_name: '123',
  output_file: null,
  players: ['Knight'],
  error_code,
  error_message: error_code,
  culprits: [],
  traceback: null,
  log_tail: null,
})

type Answer = (init?: RequestInit) => Promise<Response>

/** The admin page's requests: `answers` by path (or `METHOD path`), else a quiet install. */
function stubApi(answers: Record<string, Answer>) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace(/^\/api/, '')
    const answer = answers[`${init?.method ?? 'GET'} ${url}`] ?? answers[url]
    if (answer) return answer(init)
    if (url === '/game') return json(game('open', ['lock']))
    if (url === '/health') return json({ status: 'ok', version: '1.2.3', database: 'ok' })
    if (url === '/archives')
      return json({
        archives: [],
        retention: { limit: 'none', max_count: 20, max_size_mb: 1, count: 0, total_size: 0 },
      })
    return json([])
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('polling', () => {
  afterEach(() => vi.useRealTimers())

  it('waits for a slow answer instead of cutting it off', async () => {
    vi.useFakeTimers()
    const signals: AbortSignal[] = []
    const answers: (() => void)[] = []
    const { unmount } = renderHook(() =>
      usePolled((signal) => {
        signals.push(signal)
        return new Promise<void>((resolve) => answers.push(resolve))
      }, 1000),
    )
    await act(() => vi.advanceTimersByTimeAsync(5000)) // five intervals, no answer yet
    expect(signals).toHaveLength(1)
    expect(signals[0].aborted).toBe(false)

    await act(async () => answers[0]())
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(signals).toHaveLength(2)
    unmount()
    expect(signals[1].aborted).toBe(true)
  })

  it('loads once without an interval, and again on reload', async () => {
    const load = vi.fn(() => Promise.resolve())
    const { result } = renderHook(() => usePolled(load, null))
    await waitFor(() => expect(load).toHaveBeenCalledTimes(1))
    act(() => result.current())
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2))
  })
})

describe('picking files', () => {
  it('reports the same file again once it has been corrected', async () => {
    const onPick = vi.fn()
    render(
      <MantineProvider env="test">
        <FilePicker accept=".yaml" onPick={onPick}>
          {(props) => <button {...(props as object)}>Pick</button>}
        </FilePicker>
      </MantineProvider>,
    )
    const input = document.querySelector<HTMLInputElement>('input[type=file]')!
    const file = new File(['name: Knight'], 'knight.yaml')
    await userEvent.upload(input, file)
    expect(input.files).toHaveLength(0) // forgotten, so the browser reports it again
    await userEvent.upload(input, file)
    expect(onPick).toHaveBeenCalledTimes(2)
    expect(onPick).toHaveBeenLastCalledWith([file])
  })

  it('uploads several YAMLs and says which were refused', async () => {
    const sent: string[] = []
    stubApi({
      'POST /uploads/yaml': (init) => {
        const { name } = (init!.body as FormData).get('file') as File
        sent.push(name)
        return name === 'b.yaml'
          ? json({ detail: { code: 'empty', message: 'The file is empty' } }, 400)
          : json({})
      },
    })
    renderRoute('/admin')
    await screen.findByRole('button', { name: 'Upload YAMLs' })
    const input = document.querySelector<HTMLInputElement>('input[type=file][accept*=".yaml"]')!
    await userEvent.upload(
      input,
      ['a.yaml', 'b.yaml', 'c.yaml'].map((name) => new File(['x'], name)),
    )
    expect(await screen.findByText('b.yaml: The file is empty')).toBeInTheDocument()
    expect(sent).toEqual(['a.yaml', 'b.yaml', 'c.yaml'])
  })
})

describe('the current game', () => {
  it('offers Start when the server did not come back after a restart', async () => {
    const server = {
      reachable: true,
      state: 'stopped',
      archipelago_version: null,
      multidata: null,
      port: 38281,
      started_at: null,
      exit_code: null,
      log_tail: [],
    }
    const fetchMock = stubApi({
      '/game': () => json(game('running', ['stop'])),
      '/server': () => json(server),
      'POST /game/start': () => json(game('running', ['stop'])),
    })
    renderRoute('/admin')
    expect(await screen.findByText(/Start resumes the game from its save/)).toBeInTheDocument()
    expect(screen.queryByText(/players can join/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Start server' }))
    expect(fetchMock).toHaveBeenCalledWith('/api/game/start', expect.anything())
  })

  it('says a crashed server is starting again, or that it gave up', async () => {
    let resume = 'auto'
    const status = { reachable: true, state: 'crashed', port: 38281, multidata: null }
    stubApi({
      '/game': () => json(game('running', ['stop'])),
      '/server': () => json({ ...status, exit_code: 1, log_tail: ['boom'], resume }),
    })
    const { unmount } = renderRoute('/admin')
    expect(await screen.findByText('Starting it again from the save…')).toBeInTheDocument()
    unmount()
    resume = 'gave-up'
    renderRoute('/admin')
    expect(await screen.findByText(/It kept failing/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start server' })).toBeInTheDocument()
  })

  it('cancels a generation', async () => {
    let cancelled = false
    stubApi({
      '/game': () => json(cancelled ? game('locked', ['unlock', 'generate']) : game('generating')),
      '/game/generations': () => json([cancelled ? run('failed', 'cancelled') : run('running')]),
      'POST /game/generate/cancel': () => {
        cancelled = true
        return json(run('failed', 'cancelled'))
      },
    })
    renderRoute('/admin')
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel generation' }))
    expect(await screen.findByText('The last generation was cancelled.')).toBeInTheDocument()
    expect(screen.queryByText('Generation failed')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel generation' })).not.toBeInTheDocument()
  })
})

describe('a missed or refused answer', () => {
  afterEach(() => vi.useRealTimers())

  it('keeps a half-typed console line when the server misses one answer', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const status = { log_tail: [], port: 38281, multidata: null, exit_code: null }
    let reachable = true
    stubApi({
      '/game': () => json(game('running', ['stop'])),
      '/server': () => json({ ...status, reachable, state: reachable ? 'running' : null }),
    })
    renderRoute('/admin')
    const line = await screen.findByLabelText('Console')
    await userEvent.type(line, '/send Knight')
    reachable = false
    await act(() => vi.advanceTimersByTimeAsync(11_000))
    expect(screen.getByText("The server service isn't answering.")).toBeInTheDocument()
    expect(screen.getByLabelText('Console')).toHaveValue('/send Knight')
  })

  it('brings a logged-in player back when the server returns, also after a reload', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let up = false
    const view = {
      slot: { name: 'Knight', game: 'Hollow Knight', team: 0, slot: 1 },
      live: true,
      goal: false,
      hint_points: 0,
      checked: 0,
      locations: 1,
      received: [],
      unreceived: [],
      unreceived_rule: 'enabled',
      unchecked: [],
      hints: [],
    }
    stubApi({
      '/player/game': () => json({ state: 'running', uploads_open: false, taken_names: [] }),
      '/slot': () =>
        up
          ? json(view)
          : json({ detail: { code: 'server-stopped', message: 'The server is stopped' } }, 503),
    })
    renderRoute('/player')
    expect(await screen.findByText(/picks up again as soon as/)).toBeInTheDocument()
    up = true
    await act(() => vi.advanceTimersByTimeAsync(4000))
    expect(await screen.findByRole('heading', { name: 'Knight' })).toBeInTheDocument()
  })
})

describe('the apworld library', () => {
  it('takes an apworld out after asking', async () => {
    const apworld = {
      id: 3,
      filename: 'hk.apworld',
      label: 'Hollow Knight · custom · v1 · abc123',
      game: 'Hollow Knight',
      world_version: '1',
      sha256: 'abc123',
      short_hash: 'abc123',
      size: 2048,
      status: 'approved',
      replaces_builtin: null,
      error_code: null,
      error_message: null,
      uploaded_by: 'admin',
      uploaded_at: '2026-10-09T00:00:00Z',
      checked_at: null,
      decided_at: null,
    }
    const detail = {
      ...apworld,
      module: 'hk',
      minimum_ap_version: null,
      maximum_ap_version: null,
      authors: [],
      manifest: null,
      files: [],
      import_test: null,
    }
    let status = 'approved'
    const fetchMock = stubApi({
      '/apworlds': () => json([{ ...apworld, status }]),
      '/apworlds/3': () => json(detail),
      'DELETE /apworlds/3': () => {
        status = 'removed'
        return json({ ...apworld, status })
      },
    })
    renderRoute('/admin')
    await userEvent.click(await screen.findByRole('button', { name: 'Details' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(
      await within(dialog).findByRole('button', { name: 'Remove from the library' }),
    )
    const removals = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'DELETE')
    expect(removals()).toHaveLength(0) // it asks first
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('removed')).toBeInTheDocument()
    expect(removals()).toHaveLength(1)
  })
})

describe('what is new', () => {
  it('shows the notes of the running version', async () => {
    stubApi({
      '/whats-new': () =>
        json({
          version: '0.1.0-alpha.2.1',
          date: '2026-12-23',
          notes: ['Backups', 'Player uploads'],
        }),
    })
    renderRoute('/admin')
    await userEvent.click(await screen.findByRole('button', { name: "What's new" }))
    const dialog = await screen.findByRole('dialog', { name: "What's new" })
    expect(await within(dialog).findByText(/Version 0\.1\.0-alpha\.2\.1/)).toBeInTheDocument()
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(2)
  })
})

describe('receipts', () => {
  it('keeps no more than the API answers for', () => {
    const receipts = Array.from({ length: 51 }, (_, id) => ({
      kind: 'yaml' as const,
      id,
      receipt: 'x',
    }))
    const kept = saveReceipts(receipts)
    expect(kept).toHaveLength(50)
    expect(kept.at(-1)?.id).toBe(50)
  })
})
