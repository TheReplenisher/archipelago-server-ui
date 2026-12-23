import {
  Alert,
  Badge,
  Button,
  Card,
  Group,
  MultiSelect,
  Stack,
  Table,
  Text,
  Tooltip,
} from '@mantine/core'
import { IconUpload } from '@tabler/icons-react'
import { useState } from 'react'
import { usePolled } from '../hooks/usePolled'
import { ErrorCode } from './ErrorCode'
import { FilePicker } from './FilePicker'
import { FixNamesModal } from './FixNamesModal'
import { OverrideVersionModal } from './OverrideVersionModal'
import { UploadedBy } from './UploadedBy'
import { uploadEach } from './uploadEach'
import {
  listApworlds,
  listUploads,
  listWorlds,
  removeUpload,
  uploadYaml,
  type Apworld,
  type Upload,
  type UploadStatus,
  type WorldLock,
} from '../api/client'

const statusColor: Record<UploadStatus, string> = {
  pending: 'blue',
  'needs-name': 'orange',
  accepted: 'green',
  rejected: 'red',
  removed: 'gray',
}

const statusLabel: Partial<Record<UploadStatus, string>> = {
  pending: 'checking',
  'needs-name': 'needs a name',
}

const POLL_MS = 1000
/** While nothing is being checked: players upload too. */
const IDLE_MS = 10_000

/** Player YAMLs for the current game: upload (admin only in Alpha 1), status, slots. */
export function Uploads() {
  const [uploads, setUploads] = useState<Upload[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [fixing, setFixing] = useState<Upload | null>(null)
  const [library, setLibrary] = useState<Apworld[]>([])
  const [locks, setLocks] = useState<WorldLock[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [overriding, setOverriding] = useState<WorldLock | null>(null)

  // Often while a file is being checked, until the worker is done with it.
  const pending = uploads.some((u) => u.status === 'pending')
  const reload = usePolled(
    (signal) =>
      Promise.all([listUploads(signal), listApworlds(signal), listWorlds(signal)])
        .then(([uploads, apworlds, worlds]) => {
          setUploads(uploads)
          const approved = apworlds.filter((a) => a.status === 'approved')
          setLibrary(approved)
          // One taken out of the library can't stay picked.
          setPicked((old) => old.filter((id) => approved.some((a) => String(a.id) === id)))
          setLocks(worlds)
          setLoadError(null)
        })
        .catch((e: unknown) => {
          if (!signal.aborted) setLoadError(e instanceof Error ? e.message : String(e))
        }),
    pending ? POLL_MS : IDLE_MS,
  )
  const usesWorld = (world: string) =>
    uploads.filter(
      (u) =>
        (u.status === 'accepted' || u.status === 'needs-name') && (u.games ?? []).includes(world),
    ).length

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      reload()
    }
  }

  const upload = async (files: File[]) => {
    setBusy(true)
    setError(null)
    setError(await uploadEach(files, (file) => uploadYaml(file, picked.map(Number))))
    setBusy(false)
    reload()
  }

  const slotCount = uploads
    .filter((u) => u.status === 'accepted')
    .reduce((n, u) => n + u.slots.length, 0)

  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={500}>Player YAMLs</Text>
          <Text size="sm" c="dimmed">
            {slotCount} {slotCount === 1 ? 'slot' : 'slots'}
          </Text>
        </Group>
        {locks.length > 0 && (
          <Group gap={4}>
            <Text size="sm" c="dimmed">
              World versions:
            </Text>
            {locks.map((l) => (
              <Tooltip key={l.world} label="Change the version">
                <Badge
                  component="button"
                  variant="outline"
                  color={l.apworld_id ? 'grape' : 'gray'}
                  style={{ cursor: 'pointer' }}
                  onClick={() => setOverriding(l)}
                >
                  {l.label}
                </Badge>
              </Tooltip>
            ))}
          </Group>
        )}
        {locks
          .filter((l) => l.overridden_at && (l.rechecked ?? []).length > 0)
          .map((l) => {
            const rechecked = l.rechecked ?? []
            const failed = rechecked.filter((u) => u.status === 'rejected')
            const checking = rechecked.filter((u) => u.status === 'pending').length
            return (
              <Alert
                key={`override-${l.world}`}
                color={failed.length ? 'red' : checking ? 'blue' : 'green'}
                title={`${l.world} changed to ${l.label}`}
              >
                {checking > 0 && <Text size="sm">Checking {checking} again…</Text>}
                {failed.length > 0 ? (
                  <Text size="sm">
                    Have to upload again:{' '}
                    {failed
                      .map((u) => `${u.filename}${u.error_message ? ` (${u.error_message})` : ''}`)
                      .join('; ')}
                  </Text>
                ) : (
                  checking === 0 && <Text size="sm">Every YAML still works with it.</Text>
                )}
              </Alert>
            )
          })}
        {library.length > 0 && (
          <MultiSelect
            label="Custom apworlds for these YAMLs"
            description="Games not picked use their locked version, else the official world"
            placeholder="Official worlds"
            data={library.map((a) => ({
              value: String(a.id),
              label: a.replaces_builtin ? `${a.label} (replaces the built-in)` : a.label,
            }))}
            value={picked}
            onChange={setPicked}
            clearable
            maw={480}
          />
        )}
        <FilePicker onPick={upload} accept=".yaml,.yml,text/yaml" multiple>
          {(props) => (
            <Button
              {...props}
              leftSection={<IconUpload size={16} />}
              loading={busy}
              w="fit-content"
            >
              Upload YAMLs
            </Button>
          )}
        </FilePicker>
        {error && (
          <Alert color="red" title="Something went wrong" style={{ whiteSpace: 'pre-line' }}>
            {error}
          </Alert>
        )}
        {loadError && <Alert color="red">{loadError}</Alert>}
        {uploads.length > 0 && (
          <Table.ScrollContainer minWidth={420}>
            <Table verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>File</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Slots / reason</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {uploads.map((u) => (
                  <Table.Tr key={u.id}>
                    <Table.Td>
                      {u.filename}
                      <UploadedBy by={u.uploaded_by} from={u.uploaded_from} />
                    </Table.Td>
                    <Table.Td>
                      <Badge color={statusColor[u.status]} variant="light">
                        {statusLabel[u.status] ?? u.status}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      {u.status === 'rejected' ? (
                        <Text size="sm" c="red">
                          {u.error_message}{' '}
                          {u.error_code && <ErrorCode kind="yaml" id={u.id} code={u.error_code} />}
                        </Text>
                      ) : u.status === 'needs-name' ? (
                        <Text size="sm" c="orange">
                          {u.name_problems.map((p) => p.message).join('; ')}
                        </Text>
                      ) : (
                        <Text size="sm">{u.slots.join(', ')}</Text>
                      )}
                    </Table.Td>
                    <Table.Td>
                      {u.status === 'needs-name' && (
                        <Button size="compact-xs" variant="light" onClick={() => setFixing(u)}>
                          Fix name
                        </Button>
                      )}
                      {u.status === 'accepted' && (
                        <Button
                          size="compact-xs"
                          variant="subtle"
                          color="red"
                          onClick={() => act(() => removeUpload(u.id))}
                        >
                          Remove
                        </Button>
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
      {overriding && (
        <OverrideVersionModal
          lock={overriding}
          library={library}
          affected={usesWorld(overriding.world)}
          onClose={() => setOverriding(null)}
          onDone={() => {
            setOverriding(null)
            reload()
          }}
        />
      )}
      {fixing && (
        <FixNamesModal
          upload={fixing}
          onClose={() => setFixing(null)}
          onDone={() => {
            setFixing(null)
            reload()
          }}
        />
      )}
    </Card>
  )
}
