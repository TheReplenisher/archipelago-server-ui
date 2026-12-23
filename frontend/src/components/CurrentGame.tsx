import { Alert, Badge, Button, Card, Code, Divider, Group, Modal, Stack, Text } from '@mantine/core'
import { useState } from 'react'
import {
  archiveGame,
  cancelGeneration,
  getGame,
  getServer,
  listGenerations,
  runGameAction,
  saveServer,
  type Game,
  type GameAction,
  type GameState,
  type Generation,
  type ServerStatus,
} from '../api/client'
import { usePolled } from '../hooks/usePolled'
import { ServerConsole } from './ServerConsole'
import { PatchFiles } from './PatchFiles'
import { SpoilerLog } from './SpoilerLog'

const stateInfo: Record<GameState, { label: string; color: string; help: string }> = {
  open: { label: 'Open', color: 'green', help: 'Uploads are being accepted.' },
  locked: {
    label: 'Locked',
    color: 'yellow',
    help: 'Uploads are frozen for review before generating.',
  },
  generating: { label: 'Generating', color: 'blue', help: 'The multiworld is being generated.' },
  generated: {
    label: 'Generated',
    color: 'teal',
    help: 'Ready to start. The server is stopped.',
  },
  running: { label: 'Running', color: 'grape', help: 'The server is up and players can join.' },
  archived: { label: 'Archived', color: 'gray', help: 'This game has ended.' },
}

const actionLabels: Record<GameAction, string> = {
  lock: 'Lock uploads',
  unlock: 'Unlock uploads',
  generate: 'Generate',
  'discard-output': 'Discard output',
  start: 'Start server',
  stop: 'Stop server',
}

/** What happens next to a server that is down. */
function resumeText(server: ServerStatus): string {
  if (server.resume === 'auto') return 'Starting it again from the save…'
  if (server.resume === 'gave-up')
    return 'It kept failing, so it stays down until you press Start, which resumes the game from its save.'
  return 'Start resumes the game from its save.'
}

/** What MultiServer is doing, while the game is Running. */
function ServerLine({ server }: { server: ServerStatus }) {
  if (!server.reachable)
    return (
      <Text size="sm" c="red">
        The server service isn't answering.
      </Text>
    )
  if (server.state === 'idle')
    return (
      <Text size="sm" c="orange">
        The server stopped itself after its idle time (see Settings). Start resumes it from the
        save.
      </Text>
    )
  if (server.state === 'stopped')
    return (
      <Text size="sm" c="orange">
        The server isn't up: it was restarted, or the host was. {resumeText(server)}
      </Text>
    )
  if (server.state === 'crashed')
    return (
      <Alert color="red" title={`The server stopped unexpectedly (exit code ${server.exit_code})`}>
        <Text size="sm" mb="xs">
          {resumeText(server)}
        </Text>
        <Code block mah={200} style={{ overflow: 'auto' }}>
          {server.log_tail.join('\n')}
        </Code>
      </Alert>
    )
  return (
    <Text size="sm">
      Server {server.state}
      {server.state === 'running' && server.port ? ` on port ${server.port}` : ''}
      {server.multidata ? ` (${server.multidata})` : ''}
    </Text>
  )
}

const POLL_MS = 2000
/** Otherwise: the server can stop by itself, and another admin can act. */
const IDLE_MS = 10_000

/** The latest generation run: its result, or what went wrong and which upload AP blamed. */
function LatestGeneration({ generation }: { generation: Generation }) {
  if (generation.status === 'running')
    return (
      <Text size="sm" c="blue">
        Generation running since {new Date(generation.started_at).toLocaleTimeString()}
      </Text>
    )
  if (generation.status === 'ok')
    return (
      <Text size="sm">
        Generated seed {generation.seed_name} for {generation.players.length}{' '}
        {generation.players.length === 1 ? 'player' : 'players'}: {generation.players.join(', ')}
      </Text>
    )
  if (generation.error_code === 'cancelled')
    return (
      <Text size="sm" c="dimmed">
        The last generation was cancelled.
      </Text>
    )
  return (
    <Alert color="red" title="Generation failed">
      <Stack gap={4}>
        <Text size="sm">{generation.error_message}</Text>
        {generation.culprits.length > 0 && (
          <Text size="sm">
            Archipelago points at:{' '}
            {generation.culprits.map((c) => `${c.filename} (${c.slots.join(', ')})`).join('; ')}
          </Text>
        )}
        {(generation.traceback || generation.log_tail) && (
          <Code block mah={200} style={{ overflow: 'auto' }}>
            {[generation.traceback, generation.log_tail].filter(Boolean).join('\n\n')}
          </Code>
        )}
      </Stack>
    </Alert>
  )
}

/** ARCHIVE: separate from the other buttons, behind an "Are you sure?" prompt. */
function ArchiveButton({ game, onArchived }: { game: Game; onArchived: () => void }) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const archive = async () => {
    setBusy(true)
    setError(null)
    try {
      await archiveGame()
      setConfirming(false)
      onArchived()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Divider />
      <Group justify="space-between">
        <Text size="xs" c="dimmed">
          Ends this game and keeps everything in an archive; a new game opens for uploads.
        </Text>
        <Button color="red" variant="outline" onClick={() => setConfirming(true)}>
          ARCHIVE
        </Button>
      </Group>
      <Modal opened={confirming} onClose={() => setConfirming(false)} title="Archive this game?">
        <Stack gap="sm">
          <Text size="sm">
            {game.state === 'running' && 'The server is saved and stopped. '}
            Game #{game.id}'s YAMLs, output, save file, spoiler log, apworlds and logs move into an
            archive, and a new game opens for uploads. You can restore it later from Archives.
          </Text>
          {error && <Alert color="red">{error}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button color="red" loading={busy} onClick={archive}>
              ARCHIVE
            </Button>
          </Group>
        </Stack>
      </Modal>
    </>
  )
}

export function CurrentGame({ onChanged }: { onChanged?: () => void }) {
  const [game, setGame] = useState<Game | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [generations, setGenerations] = useState<Generation[]>([])
  const [server, setServer] = useState<ServerStatus | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cancelling, setCancelling] = useState(false)

  // Often while generating, or while the server comes up or goes down, until it settles.
  const settling =
    game?.state === 'generating' ||
    server?.state === 'starting' ||
    server?.state === 'stopping' ||
    server?.resume === 'auto'
  const reload = usePolled(
    (signal) =>
      Promise.all([getGame(signal), listGenerations(signal)])
        .then(async ([game, generations]) => {
          const server = game.state === 'running' ? await getServer(signal) : null
          if (signal.aborted) return
          setGame(game)
          setGenerations(generations)
          setServer(server)
          setLoadError(null)
          if (game.state !== 'generating') setCancelling(false)
        })
        .catch((e: unknown) => {
          if (!signal.aborted) setLoadError(e instanceof Error ? e.message : String(e))
        }),
    settling ? POLL_MS : IDLE_MS,
  )

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await saveServer()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const run = async (action: GameAction) => {
    setBusy(true)
    setError(null)
    try {
      await runGameAction(action)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      reload()
    }
  }

  const cancel = async () => {
    setCancelling(true) // until the game has left Generating
    setError(null)
    try {
      await cancelGeneration()
    } catch (e) {
      setCancelling(false)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      reload()
    }
  }

  const info = game ? stateInfo[game.state] : null
  // A Running game whose MultiServer stopped itself, crashed (#97), or didn't come back with
  // the host: Start resumes it.
  const resumable =
    game?.state === 'running' && ['idle', 'crashed', 'stopped'].includes(server?.state ?? '')
  const hasOutput = game?.state === 'generated' || game?.state === 'running'
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={500}>Current game{game ? ` #${game.id}` : ''}</Text>
          {info && <Badge color={info.color}>{info.label}</Badge>}
        </Group>
        {info && !(server && server.state !== 'running') && (
          <Text size="sm" c="dimmed">
            {info.help}
          </Text>
        )}
        {error && (
          <Alert color="red" title="Something went wrong">
            {error}
          </Alert>
        )}
        {loadError && <Alert color="red">{loadError}</Alert>}
        {server ? (
          <ServerLine server={server} />
        ) : (
          generations[0] && <LatestGeneration generation={generations[0]} />
        )}
        {/* Kept through a missed answer, so a half-typed line isn't lost. */}
        {server && (server.state === 'running' || !server.reachable) && <ServerConsole />}
        {hasOutput && <PatchFiles key={generations[0]?.id} />}
        {hasOutput && <SpoilerLog key={`spoiler-${generations[0]?.id}`} />}
        {game?.state === 'generating' && (
          <Group>
            <Button variant="light" color="red" loading={cancelling} onClick={cancel}>
              Cancel generation
            </Button>
          </Group>
        )}
        {game && game.actions.length > 0 && (
          <Group>
            {resumable && (
              <Button variant="light" loading={busy} onClick={() => run('start')}>
                {actionLabels.start}
              </Button>
            )}
            {game.actions.map((action) => (
              <Button key={action} variant="light" loading={busy} onClick={() => run(action)}>
                {actionLabels[action]}
              </Button>
            ))}
            {server?.state === 'running' && (
              <Button variant="subtle" loading={busy} onClick={save}>
                Save
              </Button>
            )}
          </Group>
        )}
        {game?.archivable && (
          <ArchiveButton game={game} onArchived={() => (onChanged ? onChanged() : reload())} />
        )}
      </Stack>
    </Card>
  )
}
