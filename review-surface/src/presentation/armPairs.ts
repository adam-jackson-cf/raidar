import type { ExperimentRecord } from '@/api/types';

export interface ArmPair {
  fromArm: string;
  toArm: string;
  source: ExperimentRecord;
  target: ExperimentRecord;
}

function indexArmBuckets(
  experiments: ExperimentRecord[],
  matchKey: (experiment: ExperimentRecord) => string,
) {
  const byArm = new Map<string, ExperimentRecord[]>();
  const firstByArmAndKey = new Map<string, Map<string, ExperimentRecord>>();
  for (const experiment of experiments) {
    if (!experiment.arm) continue;
    const armList = byArm.get(experiment.arm) ?? [];
    armList.push(experiment);
    byArm.set(experiment.arm, armList);

    const keyed = firstByArmAndKey.get(experiment.arm) ?? new Map<string, ExperimentRecord>();
    const key = matchKey(experiment);
    if (!keyed.has(key)) keyed.set(key, experiment);
    firstByArmAndKey.set(experiment.arm, keyed);
  }
  return { byArm, firstByArmAndKey };
}

/**
 * Pair each experiment in a target arm with the first matching experiment in
 * the immediately preceding arm using O(n) pre-indexed lookup maps.
 */
export function pairAdjacentArmExperiments(
  experiments: ExperimentRecord[],
  options: {
    sortArms: (left: string, right: string) => number;
    matchKey: (experiment: ExperimentRecord) => string;
    selectedArms?: string[];
  },
): ArmPair[] {
  const { byArm, firstByArmAndKey } = indexArmBuckets(experiments, options.matchKey);
  const arms = [...byArm.keys()].sort(options.sortArms);
  const armIndex = new Map(arms.map((arm, idx) => [arm, idx]));
  const targetArms = options.selectedArms ?? arms;
  const pairs: ArmPair[] = [];

  for (const toArm of targetArms) {
    const idx = armIndex.get(toArm) ?? -1;
    if (idx <= 0) continue;
    const fromArm = arms[idx - 1];
    const previousByKey = firstByArmAndKey.get(fromArm);
    const current = byArm.get(toArm) ?? [];
    for (const target of current) {
      const source = previousByKey?.get(options.matchKey(target));
      if (source) pairs.push({ fromArm, toArm, source, target });
    }
  }
  return pairs;
}
