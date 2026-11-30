import { useState, type ChangeEvent } from 'react'
import { useFrappeGetCall } from 'frappe-react-sdk'
import { FileText, Search, Upload, X } from 'lucide-react'

import { useBuilder } from '../hooks/useBuilder'
import { useNotifications } from '../hooks/useNotifications'
import { API_METHODS, makeCallKey } from '../lib/api'
import { getErrorMessage } from '../lib/errors'
import { fileNameFromUrl, isPublicFileUrl } from '../lib/builder'
import type { ApiResponse } from '../types'

type PublicFile = { name: string; file_name: string; file_url: string; file_size?: number }

// EM-06: choose or upload a public file for a "Public file" button instead of pasting a URL.
export function PublicFilePicker({ value, onChange, disabled }: { value: unknown; onChange: (url: string) => void; disabled?: boolean }) {
  const { templateName, templateDoctype, sdk } = useBuilder()
  const { notify } = useNotifications()
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const [uploading, setUploading] = useState(false)
  const params = { template_name: templateName, template_doctype: templateDoctype, search: search.trim() }
  const files = useFrappeGetCall<ApiResponse<PublicFile[]>>(API_METHODS.listFiles, params, open ? makeCallKey(API_METHODS.listFiles, params) : null, { revalidateOnFocus: false })
  const current = String(value || '')

  const choose = (url: string) => {
    onChange(url)
    setOpen(false)
  }

  const upload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setUploading(true)
    try {
      const result = await sdk.fileUpload.upload(file, { isPrivate: false, folder: 'Home/Attachments', doctype: templateDoctype, docname: templateName })
      if (!isPublicFileUrl(result.file_url)) {
        notify('The file was saved as private. Recipients cannot open private files.', 'error')
        return
      }
      choose(result.file_url)
      notify('File uploaded', 'success')
    } catch (error) {
      notify(getErrorMessage(error, 'The file could not be uploaded.'), 'error')
    } finally {
      setUploading(false)
    }
  }

  return <div className="public-file-picker" data-testid="public-file-picker">
    <div className="public-file-picker__current">
      <FileText size={15} />
      <span title={current}>{current ? fileNameFromUrl(current) : 'No file chosen'}</span>
      <button type="button" className="secondary-button" disabled={disabled} onClick={() => setOpen(!open)}>{open ? 'Close' : current ? 'Change file' : 'Choose file'}</button>
    </div>
    {open && <div className="public-file-picker__panel">
      <label className="upload-control is-compact"><Upload size={16} /><span><strong>{uploading ? 'Uploading…' : 'Upload a file'}</strong><small>Saved as a public file</small></span><input type="file" disabled={disabled || uploading} onChange={(event) => void upload(event)} /></label>
      <label className="search-field"><Search size={14} /><input value={search} placeholder="Search public files" onChange={(event) => setSearch(event.target.value)} /></label>
      <div className="public-file-picker__list" role="listbox" aria-label="Public files">
        {files.isLoading && <small>Loading files…</small>}
        {Boolean(files.error) && <small className="field-error">{getErrorMessage(files.error, 'Files could not be loaded.')}</small>}
        {(files.data?.message || []).map((file) => <button type="button" role="option" aria-selected={file.file_url === current} key={file.name} className={file.file_url === current ? 'is-selected' : ''} onClick={() => choose(file.file_url)}>
          <FileText size={14} /><span>{file.file_name}</span>
        </button>)}
        {!files.isLoading && !files.error && !(files.data?.message || []).length && <small>No public files found.</small>}
      </div>
      {current && <button type="button" className="secondary-button" onClick={() => choose('')}><X size={13} /> Remove file</button>}
    </div>}
  </div>
}
