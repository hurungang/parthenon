/**
 * Escapes HTML special characters in a string for safe embedding.
 */
export function escapeHtml(str: string): string {
  return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

// ── Tolerant normalisation for LLM-authored markdown ────────────────────────
// Agent replies are model-generated markdown that is frequently slightly
// malformed. These helpers repair the common defects before the text reaches
// react-markdown / remark-gfm, without touching fenced code blocks.

const _FENCE_RE = /^\s*(`{3,}|~{3,})/
const _HEADING_NO_SPACE_RE = /^(#{1,6})([^#\s])/
const _BULLET_NO_SPACE_RE = /^(\s*)(-)(?=[^\s\d-])/
const _UNICODE_BULLET_RE = /^(\s*)[•·▪◦‣]\s*/
const _ORDERED_PAREN_RE = /^(\s*)(\d+)\)\s*/
const _BOLD_PADDED_RE = /\*\*\s+([^*\n]+?)\s+\*\*/g
const _BR_TAG_RE = /<br\s*\/?>/gi
const _BLOCK_START_RE = /^(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|>|\||<)/
const _TABLE_BLOCK_PREFIX_RE = /^(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|>)/
const _HR_RE = /^\s*:?-{3,}:?\s*$/

/** Inline-code spans, kept verbatim (never normalised or HTML-escaped). */
const _INLINE_CODE_SPLIT_RE = /(`[^`\n]*`)/

/** HTML void elements (may legitimately appear unpaired). */
const _VOID_TAGS = new Set([
  'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
  'link', 'meta', 'param', 'source', 'track', 'wbr',
])

/** Matches a real tag token: `<name`, `</name`, or `<name ...>`. The
 * `(?=[\s/>])` guard excludes autolinks (`<https://…>`, `<user@example.com>`)
 * because those have `:` / `@` immediately after the name. */
const _TAG_TOKEN_RE =
  /<(\/?)([a-zA-Z][\w:-]*)(?=[\s/>])((?:"[^"]*"|'[^']*'|[^'">])*)>/g

function _stripCode(content: string): string {
  return content
    .replace(/```[\s\S]*?```/g, '')
    .replace(/~~~[\s\S]*?~~~/g, '')
    .replace(/`[^`\n]*`/g, '')
}

/** Apply `fn` to the parts of a line that are outside inline-code spans. */
function _outsideInlineCode(line: string, fn: (text: string) => string): string {
  return line
    .split(_INLINE_CODE_SPLIT_RE)
    .map((part) =>
      part.length >= 2 && part.startsWith('`') && part.endsWith('`') ? part : fn(part),
    )
    .join('')
}

/**
 * Tag names that are safe to leave for `rehype-raw`: void elements, or names
 * whose opening and closing tags balance across the document. Anything else
 * (`<T>`, `<div>` mentioned mid-sentence, …) is prose and must stay visible.
 */
function _balancedTagNames(content: string): Set<string> {
  const opens = new Map<string, number>()
  const closes = new Map<string, number>()
  const re = new RegExp(_TAG_TOKEN_RE.source, 'g')
  let match: RegExpExecArray | null
  while ((match = re.exec(content)) !== null) {
    const name = match[2].toLowerCase()
    if (match[1] === '/') {
      closes.set(name, (closes.get(name) ?? 0) + 1)
      continue
    }
    const selfClosing = match[3].trimEnd().endsWith('/')
    if (_VOID_TAGS.has(name) || selfClosing) continue
    opens.set(name, (opens.get(name) ?? 0) + 1)
  }
  const allowed = new Set<string>(_VOID_TAGS)
  for (const [name, count] of opens) {
    if (count > 0 && count === (closes.get(name) ?? 0)) allowed.add(name)
  }
  return allowed
}

/** Escape angle brackets of tag-looking tokens that are not real balanced HTML. */
function _escapeDisallowedTags(text: string, allowed: Set<string>): string {
  const re = new RegExp(_TAG_TOKEN_RE.source, 'g')
  return text.replace(re, (token, slash: string, rawName: string, attrs: string) => {
    const name = rawName.toLowerCase()
    const selfClosing = attrs.trimEnd().endsWith('/')
    if (_VOID_TAGS.has(name) || selfClosing || allowed.has(name)) return token
    return `&lt;${slash}${rawName}${attrs}&gt;`
  })
}

function _isFence(line: string): string | null {
  const match = line.match(_FENCE_RE)
  return match ? match[1][0] : null
}

function _isTableRow(line: string | undefined): boolean {
  if (line === undefined) return false
  const trimmed = line.trim()
  if (!trimmed || !trimmed.includes('|')) return false
  return !_TABLE_BLOCK_PREFIX_RE.test(trimmed)
}

function _isTableDelimiter(line: string | undefined): boolean {
  if (line === undefined) return false
  return /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$/.test(line)
}

function _tableColumnCount(line: string): number {
  const inner = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return Math.max(1, inner.split('|').length)
}

/** True when a line is ordinary paragraph prose that can receive a hard break. */
function _isParagraphLine(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed) return false
  if (_BLOCK_START_RE.test(trimmed)) return false
  if (_HR_RE.test(trimmed)) return false
  return true
}

/**
 * Line-level fixups: headings without a space (`##Heading`), bullets without a
 * space (`-item`) or with a unicode bullet (`• item`), `1)` ordered lists,
 * padded bold (`** text **`).
 */
function _normalizeProseLine(line: string): string {
  return line
    .replace(_HEADING_NO_SPACE_RE, '$1 $2')
    .replace(_UNICODE_BULLET_RE, '$1- ')
    .replace(_BULLET_NO_SPACE_RE, '$1$2 ')
    .replace(_ORDERED_PAREN_RE, '$1$2. ')
    .replace(_BOLD_PADDED_RE, '**$1**')
}

/**
 * Normalise an LLM-authored markdown string before handing it to remark.
 *
 * - `##Heading` → `## Heading`
 * - `-item` / `• item` / `1) item` → proper list items
 * - `** text **` → `**text**`
 * - `<br>` → markdown hard break
 * - consecutive prose lines → explicit hard breaks (chat replies often use
 *   single newlines where GitHub-Flavored Markdown would join the lines)
 *
 * Fenced code blocks are left byte-for-byte untouched.
 */
export function normalizeMarkdown(markdown: string): string {
  if (!markdown) return markdown
  const source = markdown.split(/\r?\n/)
  const lines: string[] = []
  const isCode: boolean[] = []
  const allowedTags = _balancedTagNames(_stripCode(markdown))
  let fence: string | null = null

  for (const raw of source) {
    const fenceChar = _isFence(raw)
    if (fence) {
      lines.push(raw)
      isCode.push(true)
      if (fenceChar === fence) fence = null
      continue
    }
    if (fenceChar) {
      fence = fenceChar
      lines.push(raw)
      isCode.push(true)
      continue
    }
    // `<br>` becomes a real line break, except inside inline code.
    const expanded = _outsideInlineCode(raw, (text) => text.replace(_BR_TAG_RE, '\n'))
    for (const segment of expanded.split('\n')) {
      const text = _outsideInlineCode(segment, (part) =>
        _escapeDisallowedTags(_normalizeProseLine(part), allowedTags),
      )
      lines.push(text)
      isCode.push(false)
    }
  }

  // Turn soft line breaks between paragraph lines into hard breaks.
  for (let i = 0; i < lines.length - 1; i += 1) {
    if (isCode[i] || isCode[i + 1]) continue
    if (!_isParagraphLine(lines[i]) || !_isParagraphLine(lines[i + 1])) continue
    if (!lines[i].endsWith('  ')) lines[i] += '  '
  }

  return normalizeMarkdownTables(lines.join('\n'))
}

/**
 * Make pipe tables GFM-valid even when the author omitted the delimiter row.
 *
 * Confirmation previews are emitted by the LLM as:
 *
 *     | Field | Value |
 *     | name  | x     |
 *
 * Without the `|---|---|` row GFM does not recognise a table at all, so the
 * preview rendered as raw pipe text (or a plain box). Insert the delimiter
 * after a header candidate (a pipe row that follows a non-row and is followed
 * by another pipe row) without touching already-valid tables or fenced code.
 */
export function normalizeMarkdownTables(markdown: string): string {
  if (!markdown || !markdown.includes('|')) return markdown
  const lines = markdown.split('\n')
  const out: string[] = []
  let fence: string | null = null

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]
    const fenceChar = _isFence(line)
    if (fence) {
      out.push(line)
      if (fenceChar === fence) fence = null
      continue
    }
    if (fenceChar) {
      fence = fenceChar
      out.push(line)
      continue
    }

    out.push(line)
    const next = lines[i + 1]
    if (
      _isTableRow(line) &&
      !_isTableDelimiter(line) &&
      !_isTableRow(lines[i - 1]) &&
      _isTableRow(next) &&
      !_isTableDelimiter(next) &&
      _tableColumnCount(line) === _tableColumnCount(next)
    ) {
      const columns = _tableColumnCount(line)
      out.push(`| ${Array.from({ length: columns }, () => '---').join(' | ')} |`)
    }
  }
  return out.join('\n')
}

/**
 * Simple markdown-to-HTML converter.
 * Handles headings (h2-h4), strikethrough, bold, italic, inline code,
 * code blocks, unordered/ordered lists, blockquotes, horizontal rules,
 * and paragraphs.
 */
export function simpleMarkdownToHtml(md: string): string {
  let html = escapeHtml(md)

  // Headings (h2-h4)
  html = html.replace(/^#### (.+)$/gm, '<h4>$1</h4>')
  html = html.replace(/^### (.+)$/gm, '<h3>$1</h3>')
  html = html.replace(/^## (.+)$/gm, '<h2>$1</h2>')

  // Horizontal rules
  html = html.replace(/^---$/gm, '<hr>')

  // Blockquotes
  html = html.replace(/^&gt; (.+)$/gm, '<blockquote>$1</blockquote>')

  // Bold and italic
  html = html.replace(/\*\*\*(.+?)\*\*\*/g, '<strong><em>$1</em></strong>')
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
  html = html.replace(/\*(.+?)\*/g, '<em>$1</em>')

  // Inline code
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>')

  // Unordered lists
  html = html.replace(/^\s*[-*] (.+)$/gm, '<li>$1</li>')
  html = html.replace(/(<li>.*<\/li>\n?)+/g, (match) => `<ul>${match}</ul>`)

  // Ordered lists
  html = html.replace(/^\s*\d+\. (.+)$/gm, '<li>$1</li>')
  html = html.replace(/(<li>.*<\/li>\n?)+/g, (match) => {
    if (match.includes('<ul>')) return match
    return `<ol>${match}</ol>`
  })

  // Code blocks (fenced)
  html = html.replace(/<pre><code>([\s\S]*?)<\/code><\/pre>/g, (_, code) => {
    return `<pre><code>${code}</code></pre>`
  })

  // Fix consecutive blockquotes
  html = html.replace(/<\/blockquote>\n<blockquote>/g, '<br>')

  // Paragraphs: wrap remaining text lines in <p>
  const blockTags = ['h2', 'h3', 'h4', 'ul', 'ol', 'li', 'pre', 'blockquote', 'hr', 'code']
  const parts = html.split('\n\n')
  html = parts
    .map((part) => {
      const trimmed = part.trim()
      if (!trimmed) return ''
      const startsWithBlock = blockTags.some((tag) => {
        const regex = new RegExp(`^<${tag}[ >]`)
        return regex.test(trimmed)
      })
      if (startsWithBlock) return trimmed
      return `<p>${trimmed.replace(/\n/g, '<br>')}</p>`
    })
    .join('\n\n')

  return html
}
