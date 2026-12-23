import { FileButton, type ButtonProps } from '@mantine/core'
import { useRef, type ReactNode } from 'react'

interface Props {
  accept: string
  onPick: (files: File[]) => void
  multiple?: boolean
  children: (props: { onClick: () => void } & ButtonProps) => ReactNode
}

/** A file button that forgets what was picked. The browser reports only a *change* of file,
 * so without this, picking the same file again after correcting it does nothing. */
export function FilePicker({ accept, onPick, multiple = false, children }: Props) {
  const reset = useRef<() => void>(null)
  return (
    <FileButton
      resetRef={reset}
      accept={accept}
      multiple={multiple}
      onChange={(picked: File | File[] | null) => {
        const files = Array.isArray(picked) ? picked : picked ? [picked] : []
        reset.current?.()
        if (files.length > 0) onPick(files)
      }}
    >
      {children}
    </FileButton>
  )
}
