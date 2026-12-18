import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import api from '../services/api'
import { useAuth } from '../context/AuthContext'
import { useTheme } from '../context/ThemeContext'
import PdfUploader from '../components/PdfUploader'
import ChatWindow from '../components/ChatWindow'
import ChatInput from '../components/ChatInput'

export default function Chat() {
  const { user, logout } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const [documents, setDocuments] = useState([])
  const [document, setDocument] = useState(null)
  const [messages, setMessages] = useState([])
  const [mode, setMode] = useState('agent')
  const [uploading, setUploading] = useState(false)
  const [sending, setSending] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [chatError, setChatError] = useState('')

  // Load uploaded documents on mount
  useEffect(() => {
    async function fetchDocuments() {
      try {
        const res = await api.get('/api/documents')
        const docs = res.data || []
        const sorted = [...docs].sort(
          (a, b) => new Date(b.created_at) - new Date(a.created_at)
        )
        setDocuments(sorted)
        if (sorted.length > 0) {
          const docId = sorted[0].id || sorted[0].document_id
          setDocument({
            id: docId,
            document_id: docId,
            filename: sorted[0].filename,
            total_pages: sorted[0].total_pages,
          })
        }
      } catch {
        // ignore
      }
    }
    fetchDocuments()
  }, [])

  // Load chat history from localStorage whenever the active document changes
  useEffect(() => {
    const docId = document?.id || document?.document_id
    if (docId) {
      try {
        const saved = localStorage.getItem(`chat_history_${docId}`)
        if (saved) {
          setMessages(JSON.parse(saved))
        } else {
          setMessages([])
        }
      } catch {
        setMessages([])
      }
    } else {
      setMessages([])
    }
  }, [document?.id, document?.document_id])

  // Persist messages to localStorage whenever messages update
  useEffect(() => {
    const docId = document?.id || document?.document_id
    if (docId && messages.length > 0) {
      try {
        localStorage.setItem(`chat_history_${docId}`, JSON.stringify(messages))
      } catch {
        // ignore
      }
    }
  }, [messages, document?.id, document?.document_id])

  async function handleUpload(file) {
    setUploadError('')
    setUploading(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await api.post('/api/documents/upload', formData)
      const docId = res.data.id || res.data.document_id
      const uploadedDoc = {
        id: docId,
        document_id: docId,
        filename: res.data.filename,
        total_pages: res.data.total_pages,
        created_at: new Date().toISOString(),
      }
      setDocuments((prev) => [
        uploadedDoc,
        ...prev.filter((d) => d.id !== docId),
      ])
      setDocument(uploadedDoc)
      setMessages([])
    } catch (err) {
      setUploadError(err.response?.data?.detail || 'Upload failed.')
    } finally {
      setUploading(false)
    }
  }

  function handleSelectDocument(doc) {
    setChatError('')
    setDocument({
      id: doc.id,
      document_id: doc.id,
      filename: doc.filename,
      total_pages: doc.total_pages,
    })
  }

  async function handleDelete() {
    const docId = document?.id || document?.document_id
    if (!docId) return
    if (!window.confirm('Delete this document?')) return
    setUploadError('')
    try {
      await api.delete(`/api/documents/${docId}`)
      localStorage.removeItem(`chat_history_${docId}`)
      const remaining = documents.filter((d) => d.id !== docId)
      setDocuments(remaining)
      if (remaining.length > 0) {
        setDocument({
          id: remaining[0].id,
          document_id: remaining[0].id,
          filename: remaining[0].filename,
          total_pages: remaining[0].total_pages,
        })
      } else {
        setDocument(null)
        setMessages([])
      }
    } catch (err) {
      setUploadError(err.response?.data?.detail || 'Delete failed.')
    }
  }

  async function handleSend(q) {
    const docId = document?.id || document?.document_id
    if (!docId) return
    setMessages((prev) => [...prev, { role: 'user', content: q, source_pages: [] }])
    setSending(true)
    setChatError('')
    try {
      const endpoint = mode === 'agent' ? '/api/chat/agent' : '/api/chat'
      const res = await api.post(endpoint, {
        document_id: docId,
        question: q,
      })
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: res.data.answer,
          source_pages: res.data.source_pages || [],
          tool_steps: res.data.tool_steps || [],
          mode: res.data.mode || mode,
        },
      ])
    } catch (err) {
      setChatError(err.response?.data?.detail || 'Chat failed.')
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="flex flex-col md:flex-row h-screen bg-white dark:bg-black text-gray-900 dark:text-zinc-100 transition-colors">
      {/* Sidebar */}
      <div className="w-full md:w-64 border-b md:border-b-0 md:border-r border-gray-200 dark:border-zinc-800 p-4 shrink-0 bg-white dark:bg-black">
        <PdfUploader
          document={document}
          documents={documents}
          uploading={uploading}
          error={uploadError}
          onUpload={handleUpload}
          onSelect={handleSelectDocument}
          onDelete={handleDelete}
        />
      </div>

      {/* Main */}
      <div className="flex flex-col flex-1 min-h-0 bg-white dark:bg-black">
        {/* Header */}
        <div className="border-b border-gray-200 dark:border-zinc-800 px-4 py-3 flex items-center justify-between shrink-0 bg-white dark:bg-black">
          <Link to="/" className="font-semibold text-sm hover:text-blue-600 dark:hover:text-blue-400">
            Chat with PDF
          </Link>
          <div className="flex items-center gap-2 sm:gap-3 flex-wrap justify-end">
            <button
              type="button"
              onClick={() => setMode((prev) => (prev === 'agent' ? 'rag' : 'agent'))}
              className={`border px-3 py-1 text-xs transition-colors ${
                mode === 'agent'
                  ? 'border-blue-600 text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/30'
                  : 'border-gray-300 dark:border-zinc-800 text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900'
              }`}
            >
              {mode === 'agent' ? 'Mode: AI Agent' : 'Mode: Standard RAG'}
            </button>

            {/* Minimal Theme Toggle - Plain text only, no icons */}
            <button
              type="button"
              onClick={toggleTheme}
              className="border border-gray-300 dark:border-zinc-800 px-3 py-1 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
            >
              {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
            </button>

            {user?.role === 'admin' && (
              <Link to="/admin" className="text-blue-600 dark:text-blue-400 text-sm">
                Admin
              </Link>
            )}
            <button
              type="button"
              onClick={logout}
              className="border border-gray-300 dark:border-zinc-800 px-3 py-1 text-sm text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
            >
              Logout
            </button>
          </div>
        </div>

        {/* Messages */}
        <ChatWindow
          messages={messages}
          sending={sending}
          error={chatError}
          hasDocument={Boolean(document)}
          mode={mode}
        />

        {/* Input */}
        <ChatInput
          onSend={handleSend}
          disabled={!document}
          sending={sending}
        />
      </div>
    </div>
  )
}
