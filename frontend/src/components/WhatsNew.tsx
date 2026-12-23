import { Alert, Button, List, Loader, Modal, Stack, Text } from '@mantine/core'
import { useEffect, useState } from 'react'
import { getWhatsNew, type WhatsNew as Notes } from '../api/client'

function NotesModal({ onClose }: { onClose: () => void }) {
  const [found, setFound] = useState<Notes | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    getWhatsNew(controller.signal)
      .then(setFound)
      .catch((e: unknown) => {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : String(e))
      })
    return () => controller.abort()
  }, [])

  return (
    <Modal opened onClose={onClose} title="What's new" size="lg">
      {error && <Alert color="red">{error}</Alert>}
      {!found && !error && <Loader size="sm" />}
      {found && (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            Version {found.version}, {new Date(`${found.date}T00:00:00`).toLocaleDateString()}.
            Everything new since the last release.
          </Text>
          <List spacing="xs" size="sm">
            {found.notes.map((note) => (
              <List.Item key={note}>{note}</List.Item>
            ))}
          </List>
        </Stack>
      )}
    </Modal>
  )
}

/** Opens the latest release notes (docs/releasing.md). */
export function WhatsNew() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size="compact-sm" variant="subtle" onClick={() => setOpen(true)}>
        What's new
      </Button>
      {open && <NotesModal onClose={() => setOpen(false)} />}
    </>
  )
}
