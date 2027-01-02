// Quality element, experiment view: per problem, the arms' component curves,
// paired Δ vs baseline, SCB-dashboard distributions, the head-to-head
// checkpoint scatter and score sensitivity, then the trials to drill into.
import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Badge } from '@/components/Badge';
import { C } from '@/presentation/colors';
import { qualityApi } from '@/quality/api';
import { ProblemQualityView } from '@/quality/components/ProblemQualityView';
import { experimentKey, experimentLabel } from '@/quality/format';
import { matchesTarget } from '@/quality/links';
import type { QualityExperiment } from '@/quality/types';
import '@/quality/styles.css';

// The pre-registered primary outcome (analysis.primary_outcome in the lock, else the
// progression's default), labelled as the analysis report labels it; a solvable-set or
// errata-applied primary names the raw SCB outcome reported beside it.
function PrimaryOutcome({ experiment }: { experiment: QualityExperiment }) {
  if (!experiment.primary_outcome) return null;
  return (
    <p role="status" aria-label="Primary outcome" data-testid="primary-outcome" className="mb-3 text-xs" style={{ color: C.fg2 }}>
      Primary outcome:{' '}
      <code style={{ color: C.fg4 }}>{experiment.primary_outcome}</code>
      {experiment.primary_source && <span style={{ color: C.fg1 }}> ({experiment.primary_source})</span>}
      {experiment.primary_raw && (
        <span data-testid="primary-raw">
          {' '}
          · raw <code style={{ color: C.fg4 }}>{experiment.primary_raw}</code> reported beside it
        </span>
      )}
    </p>
  );
}

export function QualityPage() {
  const experiments = useQuery({ queryKey: ['quality-experiments'], queryFn: qualityApi.experiments });
  const runs = useQuery({ queryKey: ['quality-runs'], queryFn: qualityApi.runs });
  // Deep links (?experiment=&lock=&problem=) come from the comparison views and run detail.
  const [params, setParams] = useSearchParams();
  const list = useMemo(() => experiments.data?.experiments ?? [], [experiments.data]);
  const focusProblem = params.get('problem');
  const explicitTarget = params.has('experiment') || params.has('lock');
  const current = explicitTarget
    ? list.find((item) => matchesTarget(item, params.get('experiment'), params.get('lock')))
    : list[0];
  const select = (key: string) => {
    const item = list.find((entry) => experimentKey(entry) === key);
    if (!item) return;
    const next = new URLSearchParams({ experiment: item.experiment });
    if (item.lock_sha256) next.set('lock', item.lock_sha256.slice(0, 12));
    setParams(next, { replace: true });
  };

  let body: React.ReactNode;
  if (experiments.isLoading || runs.isLoading) {
    body = <p className="text-xs" style={{ color: C.fg1 }}>Loading quality data…</p>;
  } else if (experiments.isError || runs.isError) {
    body = (
      <p className="text-xs" style={{ color: C.red }}>
        Quality data could not be loaded. Run make review-surface-quality-data, then reload.
      </p>
    );
  } else if (!current && explicitTarget) {
    body = (
      <p role="alert" className="text-xs" style={{ color: C.orange }} data-testid="quality-target-not-found">
        The requested experiment or lock is not available in this projection. Choose an available experiment.
      </p>
    );
  } else if (!current) {
    body = (
      <p className="text-xs" style={{ color: C.fg1 }}>
        No assessed trials yet. Rescore a job with code-quality@5 and correctness@4, then run make review-surface-quality-data.
      </p>
    );
  } else {
    body = (
      <>
        <PrimaryOutcome experiment={current} />
        {current.problems.map((problem) => (
          <ProblemQualityView
            key={problem.problem}
            problem={problem}
            runs={runs.data?.runs ?? []}
            experiments={list}
            focused={problem.problem === focusProblem}
          />
        ))}
      </>
    );
  }

  return (
    <main aria-label="Quality" className="min-h-0 flex-1 overflow-y-auto px-6 py-4" data-testid="quality-page">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="text-sm font-semibold" style={{ color: C.fg5 }}>
          Quality
        </h1>
        {experiments.data?.synthetic && <Badge label="Synthetic" title="Synthetic fixture data, not benchmark evidence" />}
        {list.length > 0 && (
          <select
            aria-label="Experiment"
            className="q-focus ml-auto rounded px-2 py-1 text-xs"
            style={{ background: C.input, color: C.fg3, border: `1px solid ${C.borderLight}` }}
            value={current ? experimentKey(current) : ''}
            onChange={(event) => select(event.target.value)}
          >
            {!current && <option value="" disabled>Choose an experiment</option>}
            {list.map((item) => (
              <option key={experimentKey(item)} value={experimentKey(item)}>
                {experimentLabel(item)}
              </option>
            ))}
          </select>
        )}
      </div>
      {body}
    </main>
  );
}
