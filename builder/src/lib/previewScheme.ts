// EM-15: show the compiled email in light or dark mode, independent of the Desk theme.
// The compiler writes dark rules twice: inside @media (prefers-color-scheme:dark) and with a
// [data-ogsc] prefix (Outlook.com). Dark adds data-ogsc to <html>; light removes the media block.

export type PreviewScheme = 'light' | 'dark'

const DARK_MEDIA = /@media\s*\(\s*prefers-color-scheme\s*:\s*dark\s*\)\s*\{/gi

export function hasDarkModeRules(html: string): boolean {
  DARK_MEDIA.lastIndex = 0
  return DARK_MEDIA.test(html) || /\[data-ogsc\]/i.test(html)
}

function stripDarkMediaBlocks(html: string): string {
  let result = ''
  let cursor = 0
  DARK_MEDIA.lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = DARK_MEDIA.exec(html))) {
    let depth = 1
    let index = match.index + match[0].length
    while (index < html.length && depth > 0) {
      if (html[index] === '{') depth += 1
      else if (html[index] === '}') depth -= 1
      index += 1
    }
    result += html.slice(cursor, match.index)
    cursor = index
    DARK_MEDIA.lastIndex = index
  }
  return result + html.slice(cursor)
}

function setHtmlAttribute(html: string, attribute: string): string {
  if (/<html\b/i.test(html)) return html.replace(/<html\b/i, `<html ${attribute}`)
  return `<html ${attribute}><body>${html}</body></html>`
}

export function applyPreviewScheme(html: string, scheme: PreviewScheme): string {
  const source = String(html || '')
  if (scheme === 'dark') {
    return setHtmlAttribute(source, 'data-ogsc="" data-etb-preview-scheme="dark" style="color-scheme:dark"')
  }
  return setHtmlAttribute(stripDarkMediaBlocks(source), 'data-etb-preview-scheme="light" style="color-scheme:light"')
}
