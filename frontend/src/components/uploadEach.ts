/** Uploads files one after another, so one that is refused doesn't stop the rest. Returns
 * what went wrong, a line per file (with its name, if there were several), or null. */
export async function uploadEach(
  files: File[],
  send: (file: File) => Promise<unknown>,
): Promise<string | null> {
  const errors: string[] = []
  for (const file of files) {
    try {
      await send(file)
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e)
      errors.push(files.length > 1 ? `${file.name}: ${message}` : message)
    }
  }
  return errors.length > 0 ? errors.join('\n') : null
}
