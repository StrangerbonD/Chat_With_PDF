import { useEffect, useRef } from 'react'

function renderInline(text) {
  if (!text) return null
  const parts = String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold">
          {part.slice(2, -2)}
        </strong>
      )
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code
          key={idx}
          className="font-mono text-xs px-1 py-0.5 bg-gray-100 dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800"
        >
          {part.slice(1, -1)}
        </code>
      )
    }
    return part
  })
}

function FormattedMessage({ content }) {
  const blocks = String(content || '').split(/(```[\s\S]*?```)/g)
  return (
    <div className="space-y-2 leading-relaxed">
      {blocks.map((block, bIdx) => {
        if (block.startsWith('```') && block.endsWith('```')) {
          const code = block.replace(/^```[a-zA-Z0-9_-]*\n?/, '').replace(/```$/, '')
          return (
            <pre
              key={bIdx}
              className="overflow-x-auto p-2.5 text-xs font-mono bg-gray-100 dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800"
            >
              <code>{code}</code>
            </pre>
          )
        }

        const lines = block.split('\n')
        return (
          <div key={bIdx} className="space-y-1.5">
            {lines.map((rawLine, lIdx) => {
              const line = rawLine.trimEnd()
              if (!line.trim()) return null

              const headingMatch = line.match(/^(#{1,3})\s+(.+)$/)
              if (headingMatch) {
                return (
                  <p key={lIdx} className="font-semibold text-gray-900 dark:text-white pt-1">
                    {renderInline(headingMatch[2])}
                  </p>
                )
              }

              const bulletMatch = line.match(/^\s*[-*]\s+(.+)$/)
              if (bulletMatch) {
                return (
                  <div key={lIdx} className="flex gap-2 pl-2">
                    <span className="select-none">-</span>
                    <span>{renderInline(bulletMatch[1])}</span>
                  </div>
                )
              }

              const numberedMatch = line.match(/^\s*(\d+\.)\s+(.+)$/)
              if (numberedMatch) {
                return (
                  <div key={lIdx} className="flex gap-2 pl-1">
                    <span className="font-medium select-none">{numberedMatch[1]}</span>
                    <span>{renderInline(numberedMatch[2])}</span>
                  </div>
                )
              }

              return <p key={lIdx}>{renderInline(line)}</p>
            })}
          </div>
        )
      })}
    </div>
  )
}

export default function ChatWindow({
  messages,
  loadingHistory = false,
  sending,
  error,
  hasDocument,
  mode = 'agent',
}) {
  const messagesEndRef = useRef(null)

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, sending])

  return (
    <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3 bg-white dark:bg-black">
      {error && (
        <p role="alert" className="text-red-600 dark:text-red-400 text-sm">
          {error}
        </p>
      )}

      {loadingHistory && messages.length === 0 && (
        <p className="text-gray-500 dark:text-zinc-500 text-sm">
          Loading conversation...
        </p>
      )}

      {!loadingHistory && messages.length === 0 && !sending && (
        <div className="text-gray-500 dark:text-zinc-500 text-sm space-y-1">
          <p>
            {hasDocument
              ? 'Ask a question about your PDF.'
              : 'Upload a PDF first.'}
          </p>
          {hasDocument && mode === 'agent' && (
            <p className="text-xs text-gray-400 dark:text-zinc-600">
              Agent mode enabled: ask multi-turn follow-up questions, summarize specific pages, compare multiple PDFs, generate a quiz, or ask to email the summary to your inbox.
            </p>
          )}
        </div>
      )}

      {messages.map((msg, i) => (
        <div
          key={msg.id || i}
          className={`max-w-2xl ${
            msg.role === 'user' ? 'self-end' : 'self-start'
          }`}
        >
          {msg.role === 'assistant' &&
            Array.isArray(msg.tool_steps) &&
            msg.tool_steps.length > 0 && (
              <details className="mb-1.5 border border-gray-200 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-950 px-2.5 py-1.5 text-xs text-gray-600 dark:text-zinc-400">
                <summary className="cursor-pointer font-medium text-gray-700 dark:text-zinc-300">
                  Agent Steps ({msg.tool_steps.length})
                </summary>
                <ol className="mt-1.5 space-y-1 list-decimal list-inside">
                  {msg.tool_steps.map((step, idx) => (
                    <li key={idx}>
                      <span className="font-mono text-gray-800 dark:text-zinc-200">
                        {step.tool}
                      </span>
                      {step.summary ? `: ${step.summary}` : ''}
                    </li>
                  ))}
                </ol>
              </details>
            )}

          <div
            className={`px-3 py-2 text-sm border ${
              msg.role === 'user'
                ? 'bg-blue-600 text-white border-blue-600 whitespace-pre-wrap'
                : 'bg-white dark:bg-zinc-950 text-gray-900 dark:text-zinc-100 border-gray-200 dark:border-zinc-800'
            }`}
          >
            {msg.role === 'user' ? (
              msg.content
            ) : (
              <FormattedMessage content={msg.content} />
            )}
          </div>

          {msg.role === 'assistant' &&
            msg.source_pages &&
            msg.source_pages.length > 0 && (
              <p className="text-xs text-gray-500 dark:text-zinc-400 mt-1">
                Pages: {msg.source_pages.join(', ')}
              </p>
            )}
        </div>
      ))}

      {sending && (
        <div className="self-start px-3 py-2 text-sm border border-gray-200 dark:border-zinc-800 text-gray-500 dark:text-zinc-400 bg-white dark:bg-zinc-950">
          {mode === 'agent'
            ? 'Agent is thinking and running tools...'
            : 'Loading...'}
        </div>
      )}

      <div ref={messagesEndRef} />
    </div>
  )
}
