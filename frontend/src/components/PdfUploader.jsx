import { useRef, useState } from 'react'

const MAX_FILE_MB = 20
const MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024

export default function PdfUploader({
  document,
  documents = [],
  uploading,
  error,
  onUpload,
  onSelect,
  onDelete,
}) {
  const fileInputRef = useRef(null)
  const [localError, setLocalError] = useState('')

  function handleFileChange(e) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return

    if (!file.name.toLowerCase().endsWith('.pdf')) {
      setLocalError('Only PDF files (.pdf) are allowed.')
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setLocalError(`File exceeds maximum size of ${MAX_FILE_MB} MB.`)
      return
    }

    setLocalError('')
    onUpload(file)
  }

  const displayError = localError || error

  return (
    <div className="flex flex-col gap-3 h-full">
      <div>
        <p className="text-xs uppercase tracking-wider text-gray-500 dark:text-zinc-500 mb-1">
          Active Document
        </p>
        <p className="text-sm font-medium truncate text-gray-900 dark:text-white">
          {document ? document.filename : 'No document'}
        </p>
        {document && document.total_pages > 0 && (
          <p className="text-xs text-gray-500 dark:text-zinc-400">
            {document.total_pages} page(s)
          </p>
        )}
      </div>

      {displayError && (
        <p role="alert" className="text-red-600 dark:text-red-400 text-xs">
          {displayError}
        </p>
      )}

      <input
        ref={fileInputRef}
        type="file"
        accept="application/pdf,.pdf"
        aria-label="Select PDF file to upload"
        className="hidden"
        onChange={handleFileChange}
      />

      <button
        type="button"
        onClick={() => fileInputRef.current?.click()}
        disabled={uploading}
        className="border border-gray-300 dark:border-zinc-800 text-gray-800 dark:text-zinc-200 px-3 py-1.5 text-sm disabled:opacity-50 hover:bg-gray-50 dark:hover:bg-zinc-900"
      >
        {uploading ? 'Uploading...' : 'Upload PDF'}
      </button>

      {document && (
        <button
          type="button"
          onClick={onDelete}
          disabled={uploading}
          className="border border-gray-300 dark:border-zinc-800 px-3 py-1.5 text-sm text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 disabled:opacity-50"
        >
          Delete Active
        </button>
      )}

      {documents.length > 0 && (
        <div className="pt-3 border-t border-gray-200 dark:border-zinc-800 flex-1 overflow-y-auto">
          <p className="text-xs uppercase tracking-wider text-gray-500 dark:text-zinc-500 mb-2">
            Your PDFs ({documents.length})
          </p>
          <div className="flex flex-col gap-1.5">
            {documents.map((doc) => {
              const isActive = (document?.id || document?.document_id) === doc.id
              return (
                <button
                  key={doc.id}
                  type="button"
                  onClick={() => onSelect && onSelect(doc)}
                  className={`text-left px-2.5 py-1.5 text-xs border transition-colors ${
                    isActive
                      ? 'border-blue-600 bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300 font-medium'
                      : 'border-gray-200 dark:border-zinc-800 text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900'
                  }`}
                >
                  <div className="truncate">{doc.filename}</div>
                  <div className="text-[11px] text-gray-500 dark:text-zinc-500">
                    {doc.total_pages} page(s)
                  </div>
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
