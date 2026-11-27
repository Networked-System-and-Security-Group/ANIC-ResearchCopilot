/** Inline Host directory browser used when the Host has no native folder picker (e.g. a remote server). */
import { useEffect, useState } from 'react'
import { Button, IconChevronRightOutlineRegular, IconFolderCloseRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { DirectoryListing } from '@deepseek-ai/dsh-api-remotes/client'
import css from './ModePage.module.css'

/** Props of the inline directory browser. */
export interface DirectoryBrowserProps {
  readonly listDirectory: (path?: string) => Promise<DirectoryListing>
  readonly onChoose: (path: string) => void
  readonly onCancel: () => void
  readonly labels: { readonly use: string; readonly cancel: string; readonly loading: string; readonly empty: string }
}

/**
 * Browse Host directories one level at a time and choose one.
 * @param props - listing source, choice callbacks, and labels.
 * @returns the browser panel.
 */
export function DirectoryBrowser({ listDirectory, onChoose, onCancel, labels }: DirectoryBrowserProps) {
  const [path, setPath] = useState<string | undefined>(undefined)
  const [listing, setListing] = useState<DirectoryListing | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    setListing(null)
    setError(null)
    listDirectory(path).then(
      result => { if (live) setListing(result) },
      (reason: unknown) => { if (live) setError(reason instanceof Error ? reason.message : String(reason)) },
    )
    return () => { live = false }
  }, [listDirectory, path])

  const entries = listing?.entries.filter(entry => !entry.hidden) ?? []

  return (
    <div className={css.browser} data-research-directory-browser="">
      <div className={css.crumbs}>
        {listing?.crumbs.map((crumb, index) => (
          <span key={crumb.path} className={css.crumb}>
            {index > 0 && <IconChevronRightOutlineRegular size={12} />}
            <button type="button" className={css.crumbButton} onClick={() => { setPath(crumb.path) }}>{crumb.name}</button>
          </span>
        ))}
      </div>
      <div className={css.browserList}>
        {error !== null && <div className={css.error}>{error}</div>}
        {error === null && listing === null && <div className={css.hint}>{labels.loading}</div>}
        {listing !== null && entries.length === 0 && <div className={css.hint}>{labels.empty}</div>}
        {entries.map(entry => (
          <button key={entry.path} type="button" className={css.browserRow} onClick={() => { setPath(entry.path) }}>
            <IconFolderCloseRegular size={16} />
            <span>{entry.name}</span>
          </button>
        ))}
      </div>
      <div className={css.browserActions}>
        <span className={css.browserPath}>{listing?.path ?? ''}</span>
        <Button variant="ghost" size="sm" onClick={onCancel}>{labels.cancel}</Button>
        <Button
          variant="primary"
          size="sm"
          disabled={listing === null}
          onClick={() => { if (listing !== null) onChoose(listing.path) }}
        >
          {labels.use}
        </Button>
      </div>
    </div>
  )
}
