import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import api, { uploadPdfRequest } from '../services/api'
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
  const [loadingHistory, setLoadingHistory] = useState(false)
  const [mode, setMode] = useState('agent')
  const [uploading, setUploading] = useState(false)
  const [sending, setSending] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [chatError, setChatError] = useState('')
  const [restoredDraft, setRestoredDraft] = useState('')

  const activeDocIdRef = useRef(null)

  // Load uploaded documents on mount
  useEffect(() => {
    let cancelled = false
    async function fetchDocuments() {
      try {
        const res = await api.get('/api/documents')
        if (cancelled) return
        const docs = res.data || []
        const sorted = [...docs].sort(
          (a, b) => new Date(b.created_at) - new Date(a.created_at)
        )
        setDocuments(sorted)
        if (sorted.length > 0) {
          const docId = sorted[0].id || sorted[0].document_id
          activeDocIdRef.current = docId
          setDocument({
            id: docId,
            document_id: docId,
            filename: sorted[0].filename,
            total_pages: sorted[0].total_pages,
          })
        }
      } catch {
        // ignore initial fetch error
      }
    }
    fetchDocuments()
    return () => {
      cancelled = true
    }
  }, [])

  // Load server-persisted chat history whenever active document changes
  useEffect(() => {
    const docId = document?.id || document?.document_id || null
    activeDocIdRef.current = docId
    setMessages([])
    setChatError('')

    if (!docId) {
      setLoadingHistory(false)
      return
    }

    let cancelled = false
    setLoadingHistory(true)

    async function loadMessages() {
      try {
        const res = await api.get(`/api/documents/${docId}/messages`)
        if (cancelled || activeDocIdRef.current !== docId) return
        setMessages(Array.isArray(res.data) ? res.data : [])
      } catch {
        if (!cancelled && activeDocIdRef.current === docId) {
          setMessages([])
        }
      } finally {
        if (!cancelled && activeDocIdRef.current === docId) {
          setLoadingHistory(false)
        }
      }
    }

    loadMessages()
    return () => {
      cancelled = true
    }
  }, [document?.id, document?.document_id])

  async function handleUpload(file) {
    setUploadError('')
    setUploading(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await uploadPdfRequest(formData)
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
      activeDocIdRef.current = docId
      setDocument(uploadedDoc)
    } catch (err) {
      setUploadError(err.response?.data?.detail || 'Upload failed.')
    } finally {
      setUploading(false)
    }
  }

  function handleSelectDocument(doc) {
    if ((document?.id || document?.document_id) === doc.id) return
    setChatError('')
    activeDocIdRef.current = doc.id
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
    if (!window.confirm('Delete this document and its chat history?')) return
    setUploadError('')
    try {
      await api.delete(`/api/documents/${docId}`)
      const remaining = documents.filter((d) => d.id !== docId)
      setDocuments(remaining)
      if (remaining.length > 0) {
        activeDocIdRef.current = remaining[0].id
        setDocument({
          id: remaining[0].id,
          document_id: remaining[0].id,
          filename: remaining[0].filename,
          total_pages: remaining[0].total_pages,
        })
      } else {
        activeDocIdRef.current = null
        setDocument(null)
        setMessages([])
      }
    } catch (err) {
      setUploadError(err.response?.data?.detail || 'Delete failed.')
    }
  }

  async function handleClearChat() {
    const docId = document?.id || document?.document_id
    if (!docId || messages.length === 0) return
    if (!window.confirm('Clear chat history for this document?')) return
    try {
      await api.delete(`/api/documents/${docId}/messages`)
      if (activeDocIdRef.current === docId) {
        setMessages([])
        setChatError('')
      }
    } catch (err) {
      setChatError(err.response?.data?.detail || 'Failed to clear chat history.')
    }
  }

  async function handleSend(q) {
    const targetDocId = document?.id || document?.document_id
    if (!targetDocId) return

    const priorHistory = messages.slice(-6).map((m) => ({
      role: m.role,
      content: m.content,
    }))
    const tempId = `temp_${Date.now()}`

    setMessages((prev) => [
      ...prev,
      { id: tempId, role: 'user', content: q, source_pages: [] },
    ])
    setSending(true)
    setChatError('')

    try {
      const endpoint = mode === 'agent' ? '/api/chat/agent' : '/api/chat'
      const res = await api.post(endpoint, {
        document_id: targetDocId,
        question: q,
        history: priorHistory,
      })

      if (activeDocIdRef.current !== targetDocId) {
        return
      }

      setMessages((prev) => [
        ...prev,
        {
          id: `ans_${Date.now()}`,
          role: 'assistant',
          content: res.data.answer,
          source_pages: res.data.source_pages || [],
          tool_steps: res.data.tool_steps || [],
          mode: res.data.mode || mode,
        },
      ])
    } catch (err) {
      if (activeDocIdRef.current === targetDocId) {
        // Remove failed optimistic turn and restore user's typed draft for easy retry
        setMessages((prev) => prev.filter((m) => m.id !== tempId))
        setRestoredDraft(q)
        setChatError(err.response?.data?.detail || 'Chat failed. Please try again.')
      }
    } finally {
      setSending(false)
    }
  }

  const handleDraftConsumed = useCallback(() => {
    setRestoredDraft('')
  }, [])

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
          <Link
            to="/"
            className="font-semibold text-sm hover:text-blue-600 dark:hover:text-blue-400"
          >
            Chat with PDF
          </Link>
          <div className="flex items-center gap-2 sm:gap-3 flex-wrap justify-end">
            {document && messages.length > 0 && (
              <button
                type="button"
                onClick={handleClearChat}
                disabled={sending}
                className="border border-gray-300 dark:border-zinc-800 px-2.5 py-1 text-xs text-gray-600 dark:text-zinc-400 hover:bg-gray-50 dark:hover:bg-zinc-900 disabled:opacity-50"
              >
                Clear Chat
              </button>
            )}

            <button
              type="button"
              onClick={() =>
                setMode((prev) => (prev === 'agent' ? 'rag' : 'agent'))
              }
              className={`border px-3 py-1 text-xs transition-colors ${
                mode === 'agent'
                  ? 'border-blue-600 text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-950/30'
                  : 'border-gray-300 dark:border-zinc-800 text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900'
              }`}
            >
              {mode === 'agent' ? 'Mode: AI Agent' : 'Mode: Standard RAG'}
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              className="border border-gray-300 dark:border-zinc-800 px-3 py-1 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
            >
              {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
            </button>

            {user?.role === 'admin' && (
              <Link
                to="/admin"
                className="text-blue-600 dark:text-blue-400 text-sm"
              >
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
          loadingHistory={loadingHistory}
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
          restoredDraft={restoredDraft}
          onDraftConsumed={handleDraftConsumed}
        />
      </div>
    </div>
  )
}
