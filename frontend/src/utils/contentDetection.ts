import DOMPurify from 'dompurify'

/**
 * Block-level HTML tags that indicate the content really is an HTML
 * document / fragment. Deliberately excludes generic or inline-looking
 * constructs (`List<String>`, `<T>`, `<div>` mentioned in prose) — those are
 * markdown prose and must not be hijacked into the HTML rendering path.
 */
const _BLOCK_TAGS =
  'html|head|body|div|p|table|thead|tbody|tfoot|tr|td|th|ul|ol|li|h[1-6]|' +
  'section|article|header|footer|main|aside|nav|pre|blockquote|figure|' +
  'figcaption|dl|dt|dd|form|details|summary|address'

const _OPENING_BLOCK_RE = new RegExp(`^\\s*<(?:${_BLOCK_TAGS})\\b[^>]*>`, 'im')
const _CLOSING_BLOCK_RE = new RegExp(`</(?:${_BLOCK_TAGS})\\s*>`, 'i')
const _SELF_CLOSING_BLOCK_RE = /^\s*<(?:hr|br|img)\b[^>]*\/?>\s*$/im
const _DOCTYPE_RE = /^\s*<!doctype\s+html/i

/** Remove fenced code blocks and inline code so their contents are not
 * mistaken for real markup (e.g. a code sample showing `<div>`). */
function _stripCode(content: string): string {
  return content
    .replace(/```[\s\S]*?```/g, '')
    .replace(/~~~[\s\S]*?~~~/g, '')
    .replace(/`[^`\n]*`/g, '')
}

/**
 * Decides whether a content string should be rendered as HTML rather than
 * markdown.
 *
 * The previous implementation treated ANY angle-bracket token as HTML, so an
 * agent reply mentioning a generic type (`List<String>`), a placeholder
 * (`<T>`) or a comparison could silently bypass markdown rendering and show
 * raw `## headings`, `**bold**` and pipe tables. This stricter check only
 * opts into the HTML path for genuine block-level markup: a doctype, or a
 * block-level opening tag that is actually closed (or a standalone
 * `<hr>`/`<br>`/`<img>`).
 */
export function looksLikeHtmlDocument(content: string): boolean {
  if (!content) return false
  const stripped = _stripCode(content)
  if (_DOCTYPE_RE.test(stripped)) return true
  return (
    _OPENING_BLOCK_RE.test(stripped) &&
    (_CLOSING_BLOCK_RE.test(stripped) || _SELF_CLOSING_BLOCK_RE.test(stripped))
  )
}

/**
 * Sanitizes an HTML string using DOMPurify, stripping disallowed tags and
 * attributes. Returns the sanitized HTML string safe for rendering via
 * `dangerouslySetInnerHTML`.
 */
export function sanitizeHtml(html: string): string {
  return DOMPurify.sanitize(html)
}
