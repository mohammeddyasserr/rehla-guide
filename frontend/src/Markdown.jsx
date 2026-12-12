import { Fragment } from 'react'

// A small, dependency-free Markdown renderer for assistant replies.
// It intentionally renders React elements (never raw HTML), so model output
// cannot inject markup. Supported: headings, bold/italic, inline code,
// fenced code, links, blockquotes, ordered/unordered lists and rules.

const LINK_OR_EMPHASIS = /(\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|_[^_\n]+_|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))/g

function safeHref(url) {
  return /^(https?:\/\/|\/)/i.test(url) ? url : null
}

function renderInline(text, keyPrefix) {
  const nodes = []
  let lastIndex = 0
  const regex = new RegExp(LINK_OR_EMPHASIS.source, 'g')
  let match
  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) nodes.push(text.slice(lastIndex, match.index))
    const token = match[0]
    const key = `${keyPrefix}-${match.index}`
    if (token.startsWith('**') || token.startsWith('__')) {
      nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>)
    } else if (token.startsWith('`')) {
      nodes.push(<code key={key}>{token.slice(1, -1)}</code>)
    } else if (token.startsWith('[')) {
      const link = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/)
      const href = link ? safeHref(link[2]) : null
      nodes.push(
        href ? (
          <a key={key} href={href} target="_blank" rel="noreferrer noopener">
            {link[1]}
          </a>
        ) : (
          token
        ),
      )
    } else {
      nodes.push(<em key={key}>{token.slice(1, -1)}</em>)
    }
    lastIndex = regex.lastIndex
  }
  if (lastIndex < text.length) nodes.push(text.slice(lastIndex))
  return nodes.map((node, index) =>
    typeof node === 'string' ? <Fragment key={`${keyPrefix}-t-${index}`}>{node}</Fragment> : node,
  )
}

const BLOCK_START = /^(#{1,6}\s|```|\s*[*\-+]\s+|\s*\d+[.)]\s+|\s*>)/
const RULE = /^\s*(?:---+|\*\*\*+|___+)\s*$/

function renderBlocks(text) {
  const lines = String(text || '').replace(/\r\n/g, '\n').split('\n')
  const blocks = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i += 1
      continue
    }

    const fence = line.match(/^```(.*)$/)
    if (fence) {
      const language = fence[1].trim()
      const code = []
      i += 1
      while (i < lines.length && !/^```/.test(lines[i])) {
        code.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push(
        <pre className="md-pre" key={`pre-${blocks.length}`}>
          <code className={language ? `language-${language}` : undefined}>{code.join('\n')}</code>
        </pre>,
      )
      continue
    }

    const heading = line.match(/^(#{1,6})\s+(.*)$/)
    if (heading) {
      // Keep headings compact inside a chat bubble: markdown # -> h3.
      const level = Math.min(heading[1].length + 2, 6)
      const Tag = `h${level}`
      blocks.push(<Tag key={`h-${blocks.length}`}>{renderInline(heading[2], `h-${blocks.length}`)}</Tag>)
      i += 1
      continue
    }

    if (RULE.test(line)) {
      blocks.push(<hr key={`hr-${blocks.length}`} />)
      i += 1
      continue
    }

    if (/^\s*>\s?/.test(line)) {
      const quote = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quote.push(lines[i].replace(/^\s*>\s?/, ''))
        i += 1
      }
      blocks.push(
        <blockquote key={`q-${blocks.length}`}>
          {renderInline(quote.join(' '), `q-${blocks.length}`)}
        </blockquote>,
      )
      continue
    }

    if (/^\s*[*\-+]\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*[*\-+]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[*\-+]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ul key={`ul-${blocks.length}`}>
          {items.map((item, index) => (
            <li key={index}>{renderInline(item, `ul-${blocks.length}-${index}`)}</li>
          ))}
        </ul>,
      )
      continue
    }

    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items = []
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ol key={`ol-${blocks.length}`}>
          {items.map((item, index) => (
            <li key={index}>{renderInline(item, `ol-${blocks.length}-${index}`)}</li>
          ))}
        </ol>,
      )
      continue
    }

    const paragraph = [line]
    i += 1
    while (i < lines.length && lines[i].trim() && !BLOCK_START.test(lines[i]) && !RULE.test(lines[i])) {
      paragraph.push(lines[i])
      i += 1
    }
    blocks.push(
      <p key={`p-${blocks.length}`}>{renderInline(paragraph.join(' '), `p-${blocks.length}`)}</p>,
    )
  }

  return blocks
}

export default function Markdown({ text, className = '' }) {
  return <div className={`markdown-body ${className}`.trim()}>{renderBlocks(text)}</div>
}
