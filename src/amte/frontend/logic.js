// Pure view-model helpers for the AMTE single-page app.
// Rendering code always writes dynamic values via textContent (never HTML sinks).

// edge_case probes only apply to programming items; every other family applies to both types.
export function familyApplicable(familyId, questionType) {
  return familyId !== 'edge_case' || questionType === 'programming';
}

export function applicableFamilies(config, item) {
  const qtype = item ? item.spec.question_type : null;
  return config.families.filter((id) => familyApplicable(id, qtype));
}

export function clampTolerance(value) {
  let n = Math.round(Number(value));
  if (Number.isNaN(n)) n = 0;
  return Math.max(0, Math.min(50, n));
}

export function configPayload(config, families) {
  const percent = clampTolerance(config.tolerance);
  return {
    families,
    grader_profile: config.profile,
    score_tolerance: percent / 100,
  };
}

export function fmtTol(tol) {
  return `${Number((Number(tol) * 100).toFixed(2))}%`;
}

export function linesToList(text) {
  return String(text || '').split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
}

export function parseJsonField(label, raw, fallback) {
  const text = (raw || '').trim();
  if (!text) return fallback;
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new Error(`${label} is not valid JSON: ${err.message}`);
  }
}

export function buildSpecFromForm(values) {
  const rubric = parseJsonField('Rubric', values.rubric, null);
  if (!Array.isArray(rubric)) throw new Error('Rubric must be a JSON array.');
  const testsRaw = parseJsonField('Tests', values.tests, []);
  if (!Array.isArray(testsRaw)) throw new Error('Tests must be a JSON array.');
  const alts = parseJsonField('Alternative answers', values.alternatives, []);
  if (!Array.isArray(alts)) throw new Error('Alternative answers must be a JSON array.');
  const qtype = values.questionType;
  return {
    title: values.title.trim(),
    question_type: qtype,
    question_text: values.questionText,
    reference_answer: values.referenceAnswer,
    intended_competency: values.competency.trim(),
    bloom_level: values.bloom.trim() || null,
    rubric,
    constraints: linesToList(values.constraints),
    competency_signals: linesToList(values.signals),
    acceptable_alternative_methods: linesToList(values.methods),
    alternative_answers: alts.map(String),
    function_name: qtype === 'programming' ? (values.functionName.trim() || null) : null,
    tests: qtype === 'programming' ? testsRaw : [],
  };
}

export function diffSummary(changes) {
  const list = Array.isArray(changes) ? changes : [];
  const counts = { added: 0, removed: 0, changed: 0 };
  for (const change of list) {
    if (change && Object.prototype.hasOwnProperty.call(counts, change.kind)) counts[change.kind] += 1;
  }
  return { total: list.length, ...counts };
}

export function jobIsActive(job) {
  return !!job && (job.status === 'queued' || job.status === 'running');
}
