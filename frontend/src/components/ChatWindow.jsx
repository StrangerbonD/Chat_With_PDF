import { useEffect, useRef } from 'react'

export default function ChatWindow({
  messages,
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
      {error && <p className="text-red-600 dark:text-red-400 text-sm">{error}</p>}

      {messages.length === 0 && !sending && (
        <div className="text-gray-500 dark:text-zinc-500 text-sm space-y-1">
          <p>{hasDocument ? 'Ask a question about your PDF.' : 'Upload a PDF first.'}</p>
          {hasDocument && mode === 'agent' && (
            <p className="text-xs text-gray-400 dark:text-zinc-600">
              Agent mode enabled: you can ask questions, summarize specific pages, compare multiple PDFs, generate a quiz, or ask to email the summary to your inbox.
            </p>
          )}
        </div>
      )}

      {messages.map((msg, i) => (
        <div
          key={i}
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
            className={`px-3 py-2 text-sm border whitespace-pre-wrap ${
              msg.role === 'user'
                ? 'bg-blue-600 text-white border-blue-600'
                : 'bg-white dark:bg-zinc-950 text-gray-900 dark:text-zinc-100 border-gray-200 dark:border-zinc-800'
            }`}
          >
            {msg.content}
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
          {mode === 'agent' ? 'Agent is thinking and running tools...' : 'Loading...'}
        </div>
      )}

      <div ref={messagesEndRef} />
    </div>
  )
}
