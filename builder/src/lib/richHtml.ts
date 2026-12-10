// NEW-REACH-4: single shared rich-text HTML sanitizer used by both Canvas.tsx (the main
// canvas text editor) and Inspector.tsx (the sidebar text editor). Previously each file had
// its own hand-rolled blocklist (script/style/iframe/object/embed/form tags, on* attributes,
// javascript:/data: URLs), which missed <svg>, <math>, xlink:href, vbscript:, srcdoc and more.
//
// This is a strict ALLOWLIST built on DOMPurify (an installed, well-vetted sanitizer), rather
// than another blocklist, so unknown-but-dangerous tags/attributes are rejected by default
// instead of needing to be enumerated.
import createDOMPurify, { type DOMPurify } from 'dompurify'

const ALLOWED_TAGS = [
  'p', 'div', 'span', 'br', 'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'sub', 'sup',
  'ul', 'ol', 'li', 'a', 'blockquote', 'pre', 'code',
]

const ALLOWED_ATTR = ['href', 'style', 'class', 'target', 'rel', 'title']

const PURIFY_CONFIG = {
  ALLOWED_TAGS,
  ALLOWED_ATTR,
  // Belt and braces on top of the allowlist: block the specific dangerous schemes/constructs
  // even if a future config change widens ALLOWED_ATTR to include src/action/formaction/xlink:href.
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|[^a-z][^:]*(?:[#/?]|$))/i,
  FORBID_TAGS: ['svg', 'math', 'style', 'script', 'iframe', 'object', 'embed', 'form', 'template'],
  FORBID_ATTR: ['srcdoc', 'xlink:href', 'formaction', 'action'],
  ALLOW_DATA_ATTR: false,
  USE_PROFILES: { html: true },
}

let purifier: DOMPurify | null = null

/** Resolve a DOMPurify instance bound to the current window (browser) or a provided one (tests). */
function getPurifier(explicit?: DOMPurify): DOMPurify {
  if (explicit) return explicit
  if (purifier) return purifier
  const globalWindow = (globalThis as { window?: unknown }).window
  purifier = (createDOMPurify as unknown as (root?: unknown) => DOMPurify)(globalWindow)
  return purifier
}

/**
 * Sanitize rich-text HTML from the builder's editors to a strict allowlist.
 * `instance` lets tests pass a DOMPurify bound to a jsdom window; browser callers omit it.
 */
export function sanitizeRichHtml(value: unknown, instance?: DOMPurify): string {
  const source = String(value ?? '<p>Write your message here</p>')
  const purify = getPurifier(instance)
  return purify.sanitize(source, PURIFY_CONFIG) as unknown as string
}
