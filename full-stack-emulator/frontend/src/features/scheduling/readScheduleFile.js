export const YAML_MAX_BYTES = 1024 * 1024
export const CSV_MAX_BYTES = 32 * 1024 * 1024

// Keep the loaded filename and original text together. The native FileList is
// transient and cannot be restored when the Scheduling tab is mounted again.
export async function readScheduleFile(file, accept) {
  const extensions = accept.split(',').map((part) => part.trim().toLowerCase())
  if (!extensions.some((extension) => file.name.toLowerCase().endsWith(extension))) {
    throw new Error(`${file.name}: select a ${extensions.join(' or ')} file.`)
  }
  const maximum = extensions.includes('.csv') ? CSV_MAX_BYTES : YAML_MAX_BYTES
  if (file.size > maximum) throw new Error(`${file.name}: maximum file size is ${maximum / 1024 / 1024} MB.`)
  const text = await file.text()
  if (!text.trim()) throw new Error(`${file.name}: the selected file is empty.`)
  return { name: file.name, text }
}
