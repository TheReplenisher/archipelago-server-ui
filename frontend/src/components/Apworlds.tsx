import { Alert, Badge, Button, Card, Group, Stack, Table, Text } from '@mantine/core'
import { IconUpload } from '@tabler/icons-react'
import { useState } from 'react'
import { usePolled } from '../hooks/usePolled'
import { ErrorCode } from './ErrorCode'
import { FilePicker } from './FilePicker'
import { ReviewApworldModal } from './ReviewApworldModal'
import { listApworlds, uploadApworld, type Apworld, type ApworldStatus } from '../api/client'
import { UploadedBy } from './UploadedBy'
import { uploadEach } from './uploadEach'

const statusColor: Record<ApworldStatus, string> = {
  checking: 'blue',
  pending: 'orange',
  approved: 'green',
  rejected: 'red',
  removed: 'gray',
}

const statusLabel: Partial<Record<ApworldStatus, string>> = {
  pending: 'needs approval',
  approved: 'in library',
}

const POLL_MS = 1000
/** While nothing is being checked: players upload too. */
const IDLE_MS = 10_000

/** Custom apworlds: upload, the approval queue, and the library. */
export function Apworlds() {
  const [apworlds, setApworlds] = useState<Apworld[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reviewing, setReviewing] = useState<Apworld | null>(null)

  // Often while the worker import-tests a file, until it is done.
  const checking = apworlds.some((a) => a.status === 'checking')
  const reload = usePolled(
    (signal) =>
      listApworlds(signal)
        .then((found) => {
          setApworlds(found)
          setLoadError(null)
        })
        .catch((e: unknown) => {
          if (!signal.aborted) setLoadError(e instanceof Error ? e.message : String(e))
        }),
    checking ? POLL_MS : IDLE_MS,
  )

  const upload = async (files: File[]) => {
    setBusy(true)
    setError(null)
    setError(await uploadEach(files, uploadApworld))
    setBusy(false)
    reload()
  }

  const waiting = apworlds.filter((a) => a.status === 'pending').length

  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={500}>Apworlds</Text>
          {waiting > 0 && (
            <Badge color="orange" variant="light">
              {waiting} waiting for approval
            </Badge>
          )}
        </Group>
        <FilePicker onPick={upload} accept=".apworld" multiple>
          {(props) => (
            <Button
              {...props}
              leftSection={<IconUpload size={16} />}
              loading={busy}
              w="fit-content"
            >
              Upload apworld
            </Button>
          )}
        </FilePicker>
        {error && (
          <Alert color="red" title="Upload failed" style={{ whiteSpace: 'pre-line' }}>
            {error}
          </Alert>
        )}
        {loadError && <Alert color="red">{loadError}</Alert>}
        {apworlds.length > 0 && (
          <Table.ScrollContainer minWidth={420}>
            <Table verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Apworld</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Reason</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {apworlds.map((a) => (
                  <Table.Tr key={a.id}>
                    <Table.Td>
                      {a.game ? a.label : a.filename}
                      <UploadedBy by={a.uploaded_by} from={a.uploaded_from} />
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4}>
                        <Badge color={statusColor[a.status]} variant="light">
                          {statusLabel[a.status] ?? a.status}
                        </Badge>
                        {a.replaces_builtin && (
                          <Badge color="orange" variant="outline">
                            replaces built-in
                          </Badge>
                        )}
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      {a.status === 'rejected' && (
                        <Text size="sm" c="red">
                          {a.error_message}{' '}
                          {a.error_code && (
                            <ErrorCode kind="apworld" id={a.id} code={a.error_code} />
                          )}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>
                      <Button
                        size="compact-xs"
                        variant={a.status === 'pending' ? 'light' : 'subtle'}
                        onClick={() => setReviewing(a)}
                      >
                        {a.status === 'pending' ? 'Review' : 'Details'}
                      </Button>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
      {reviewing && (
        <ReviewApworldModal
          apworld={reviewing}
          onClose={() => setReviewing(null)}
          onDone={() => {
            setReviewing(null)
            reload()
          }}
        />
      )}
    </Card>
  )
}
