import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, type QuarantineOverview } from '../api'
import { absoluteTime, timeAgo } from '../format'
import { Notice } from './Notice'
import { ScoreBar } from './ScoreBar'

export function QuarantinePage({ slug }: { slug: string }) {
  const [data, setData] = useState<QuarantineOverview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(() => {
    api
      .quarantine(slug)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : 'Could not load.'))
  }, [slug])

  useEffect(load, [load])

  const act = async (key: string, action: () => Promise<unknown>) => {
    setBusy(key)
    setError(null)
    try {
      await action()
      load()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Quarantine</h1>
          <p className="muted">
            Quarantined tests still run, but their failures no longer fail CI. Fix them, then
            release them.
          </p>
        </div>
      </div>

      {error && <Notice tone="critical" title="Something went wrong">{error}</Notice>}
      {!data && !error && <p className="muted">Loading…</p>}

      {data && (
        <>
          <h2 className="section-title">
            Suggested by the score <span className="muted">({data.suggestions.length})</span>
          </h2>
          {data.suggestions.length === 0 ? (
            <p className="muted">No suggestions: no test with 10+ runs scores 0.15 or more.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col" className="wide">Test</th>
                    <th scope="col">Score</th>
                    <th scope="col" />
                  </tr>
                </thead>
                <tbody>
                  {data.suggestions.map((t) => (
                    <tr key={t.id}>
                      <td className="wide">
                        <a className="test-name" href={`#/tests/${t.id}`}>
                          {t.name}
                        </a>
                        <div className="muted small mono">{t.classname}</div>
                        <div className="reason">{t.reason}</div>
                      </td>
                      <td>
                        <ScoreBar score={t.score} flagged />
                      </td>
                      <td className="num">
                        <button
                          type="button"
                          className="primary"
                          disabled={busy !== null}
                          onClick={() =>
                            act(t.id, () => api.quarantineTest(slug, t.id, { source: 'suggestion' }))
                          }
                        >
                          {busy === t.id ? 'Quarantining…' : 'Quarantine'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h2 className="section-title">
            In quarantine <span className="muted">({data.active.length})</span>
          </h2>
          {data.active.length === 0 ? (
            <p className="muted">No tests are quarantined.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col" className="wide">Test</th>
                    <th scope="col">Since</th>
                    <th scope="col">Last result</th>
                    <th scope="col" />
                  </tr>
                </thead>
                <tbody>
                  {data.active.map((item) => (
                    <tr key={item.entry_id}>
                      <td className="wide">
                        <a className="test-name" href={`#/tests/${item.test.id}`}>
                          {item.test.name}
                        </a>
                        <span className="tag tag-quarantine">quarantined</span>
                        <div className="muted small mono">{item.test.classname}</div>
                        {item.reason && <div className="reason">{item.reason}</div>}
                      </td>
                      <td title={absoluteTime(item.quarantined_at)}>
                        {timeAgo(item.quarantined_at)}
                        <div className="muted small">
                          {item.source === 'suggestion' ? 'from suggestion' : 'manual'}
                        </div>
                      </td>
                      <td>{item.test.last_status ?? '—'}</td>
                      <td className="num">
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => act(item.entry_id, () => api.releaseTest(slug, item.entry_id))}
                        >
                          {busy === item.entry_id ? 'Releasing…' : 'Release'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h2 className="section-title">Use it in CI (pytest)</h2>
          <p className="muted">
            Install the uploader package and add one flag. Quarantined tests then count as
            expected failures instead of failing the build.
          </p>
          <pre>{`pip install "git+https://github.com/uzair-07/Capstone-Flakeradar#subdirectory=uploader"
FLAKERADAR_URL=${window.location.origin} FLAKERADAR_PROJECT=${slug} \\
FLAKERADAR_TOKEN=<token> pytest --flakeradar-quarantine`}</pre>
          <p className="muted small">
            Other test runners can read the same list:{' '}
            <code>GET /api/v1/projects/{slug}/quarantine.json</code> with the CI token.
          </p>
        </>
      )}
    </>
  )
}
