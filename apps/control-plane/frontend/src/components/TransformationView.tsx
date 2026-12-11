/**
 * The side-by-side that makes the pipeline reviewable.
 *
 * The default view puts the source OpenAPI operation next to the tool definition generated
 * from it. That pairing is the whole point of the console: a reviewer approving a
 * transformation should be able to see both ends of it, not just the output.
 *
 * The provider tabs then show the same tool definition projected into two public formats,
 * which is how the provider-neutrality claim is made inspectable rather than asserted.
 */

import { useMemo, useState } from 'react'
import type { AdapterProjection, AnalyzedOperation, ToolDefinition } from '../api/types'

type Pane = 'compare' | 'source' | 'canonical' | 'openai' | 'anthropic'

interface Props {
  operation: AnalyzedOperation
  tool: ToolDefinition
  projections?: Record<string, AdapterProjection>
}

// Short labels so the row never wraps at the console's working width. The longer names are
// on the pane captions and the explanatory text, where there is room for them.
const TABS: [Pane, string][] = [
  ['compare', 'Side by side'],
  ['source', 'Source operation'],
  ['canonical', 'Tool definition'],
  ['openai', 'OpenAI'],
  ['anthropic', 'Anthropic'],
]

export function TransformationView({ operation, tool, projections }: Props) {
  const [pane, setPane] = useState<Pane>('compare')

  const fromVersion = operation.source_operation === null
  const input = fromVersion ? operation.tool : operation.source_operation

  const providerContent = useMemo(() => {
    if (pane !== 'openai' && pane !== 'anthropic') return null
    const projection = projections?.[pane]
    if (!projection) {
      return { note: `Publish this connector to see its ${pane} projection.` }
    }
    const projected = projection.tools.find(
      (entry) =>
        (entry as { name?: string }).name === tool.tool_name ||
        ((entry as { function?: { name?: string } }).function?.name ?? '') === tool.tool_name,
    )
    return (
      projected ?? {
        note: `No ${pane} projection for this tool in published version ${projection.version}.`,
        diagnostics: projection.diagnostics.filter((d) => d.tool_name === tool.tool_name),
      }
    )
  }, [pane, tool, projections])

  return (
    <section className="transformation">
      <div className="tabs" role="tablist" aria-label="Transformation stage">
        {TABS.map(([value, label]) => (
          <button
            key={value}
            role="tab"
            aria-selected={pane === value}
            className={pane === value ? 'tab tab--active' : 'tab'}
            onClick={() => setPane(value)}
          >
            {value === 'source' && fromVersion ? 'Published tool' : label}
          </button>
        ))}
      </div>

      {pane === 'compare' && (
        <>
          <p className="hint">
            {fromVersion
              ? 'Compare the selected published tool with the current review.'
              : 'Compare the source OpenAPI operation with its generated tool definition.'}
          </p>
          <div className="compare">
            <figure className="compare__pane">
              <figcaption className="compare__label">
                <span className="compare__step">Input</span> {fromVersion ? 'Published tool' : 'OpenAPI operation'}
              </figcaption>
              <pre className="code" data-testid="pane-source">
                {JSON.stringify(input, null, 2)}
              </pre>
            </figure>
            <div className="compare__arrow" aria-hidden="true">
              →
            </div>
            <figure className="compare__pane">
              <figcaption className="compare__label">
                <span className="compare__step compare__step--out">Output</span> Tool definition
              </figcaption>
              <pre className="code" data-testid="pane-canonical">
                {JSON.stringify(tool, null, 2)}
              </pre>
            </figure>
          </div>
        </>
      )}

      {pane === 'source' && (
        <>
          <p className="hint">
            {fromVersion ? 'The tool definition from the selected published version.'
              : 'The operation as declared in the uploaded document, including reference pointers.'}
          </p>
          <pre className="code code--tall" data-testid="pane-source">
            {JSON.stringify(input, null, 2)}
          </pre>
        </>
      )}

      {pane === 'canonical' && (
        <>
          <p className="hint">
            This representation is defined by this project. It is not an industry standard — the
            provider tabs show it projected into two public formats.
          </p>
          <pre className="code code--tall" data-testid="pane-canonical">
            {JSON.stringify(tool, null, 2)}
          </pre>
        </>
      )}

      {(pane === 'openai' || pane === 'anthropic') && (
        <>
          <p className="hint">
            {projections?.[pane] && <strong>Published version {projections[pane].version}. </strong>}
            {pane === 'openai'
              ? 'Strict function calling requires every property to be listed as required, so optional arguments are widened to accept null. The adapter can remove those placeholders before validation against the canonical schema.'
              : 'This target accepts ordinary JSON Schema, so optionality survives unchanged and nothing has to be normalized.'}
          </p>
          <pre className="code code--tall" data-testid={`pane-${pane}`}>
            {JSON.stringify(providerContent, null, 2)}
          </pre>
        </>
      )}
    </section>
  )
}
