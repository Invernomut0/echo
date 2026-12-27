import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { PrismAsyncLight as SyntaxHighlighter } from 'react-syntax-highlighter'
import { oneDark } from 'react-syntax-highlighter/dist/esm/styles/prism'

/** Markdown as ECHO writes it in chat: the diary pages show their files the same way. */
const markdownComponents: Components = {
  code({ children, className, node: _node, ...rest }) {
    const match = /language-(\w+)/.exec(className ?? '')
    const text = String(children)
    const isBlock = Boolean(match) || text.endsWith('\n')
    if (isBlock) {
      return (
        <SyntaxHighlighter
          style={oneDark}
          language={match?.[1] ?? 'text'}
          PreTag="div"
          customStyle={{ borderRadius: 8, fontSize: 13, margin: '8px 0', padding: '12px 16px' }}
        >
          {text.replace(/\n$/, '')}
        </SyntaxHighlighter>
      )
    }
    return (
      <code className={className} {...rest}>
        {children}
      </code>
    )
  },
}

const MarkdownContent = memo(function MarkdownContent({ content }: { content: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
      {content}
    </ReactMarkdown>
  )
})

export default MarkdownContent
