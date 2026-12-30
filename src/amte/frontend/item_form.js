// Assessment create/edit modal. Dynamic text is written with textContent.
import { h, openModal, closeModal, toast } from './ui.js';
import { buildSpecFromForm } from './logic.js';

let fieldSeq = 0;

export function openItemModal(ctx, existing) {
  const s = existing ? existing.spec : null;
  const defaultRubric = JSON.stringify([
    { id: 'c_main', name: 'Main concept', description: '', max_marks: 6, evaluation: 'concepts', concept_groups: [['main concept']], question_signals: [] },
  ], null, 2);

  const titleIn = h('input', { type: 'text', value: s ? s.title : '', maxlength: '200' });
  const typeSel = h('select', {},
    h('option', { value: 'short_answer', selected: !s || s.question_type === 'short_answer' }, 'Short answer'),
    h('option', { value: 'programming', selected: !!s && s.question_type === 'programming' }, 'Programming'),
  );
  const fnIn = h('input', { type: 'text', value: s && s.function_name ? s.function_name : '', placeholder: 'e.g. sort_numbers', maxlength: '61' });
  const compIn = h('input', { type: 'text', value: s ? s.intended_competency : '', maxlength: '500' });
  const bloomIn = h('input', { type: 'text', value: s && s.bloom_level ? s.bloom_level : '', placeholder: 'e.g. Analyze', maxlength: '60' });
  const questionIn = h('textarea', { rows: '4', value: s ? s.question_text : '' });
  const refIn = h('textarea', { class: 'code', value: s ? s.reference_answer : '' });
  const constraintsIn = h('textarea', { rows: '3', value: s ? (s.constraints || []).join('\n') : '' });
  const signalsIn = h('textarea', { rows: '3', value: s ? (s.competency_signals || []).join('\n') : '' });
  const methodsIn = h('textarea', { rows: '3', value: s ? (s.acceptable_alternative_methods || []).join('\n') : '' });
  const altsIn = h('textarea', { class: 'code', value: s ? JSON.stringify(s.alternative_answers || [], null, 2) : '[]' });
  const testsIn = h('textarea', { class: 'code', value: s ? JSON.stringify(s.tests || [], null, 2) : '[]' });
  const rubricIn = h('textarea', { class: 'code', value: s ? JSON.stringify(s.rubric, null, 2) : defaultRubric });
  const idIn = existing ? null : h('input', { type: 'text', value: '', placeholder: 'optional, e.g. my-item-id', maxlength: '64' });
  const errorBox = h('div', { class: 'form-error', role: 'alert', style: { display: 'none' } });
  const saveBtn = h('button', { class: 'btn primary', type: 'button' }, existing ? 'Save as new version' : 'Create assessment');

  const field = (label, input, cls = '') => {
    if (!input.id) {
      fieldSeq += 1;
      input.id = `field-${fieldSeq}`;
    }
    return h('div', { class: `field ${cls}` }, h('label', { for: input.id }, label), input);
  };

  async function save() {
    errorBox.style.display = 'none';
    try {
      const spec = buildSpecFromForm({
        title: titleIn.value,
        questionType: typeSel.value,
        questionText: questionIn.value,
        referenceAnswer: refIn.value,
        competency: compIn.value,
        bloom: bloomIn.value,
        rubric: rubricIn.value,
        constraints: constraintsIn.value,
        signals: signalsIn.value,
        methods: methodsIn.value,
        alternatives: altsIn.value,
        tests: testsIn.value,
        functionName: fnIn.value,
      });
      saveBtn.disabled = true;
      let saved;
      if (existing) {
        saved = await ctx.api(`/api/items/${ctx.enc(existing.id)}`, { method: 'PUT', body: spec });
      } else {
        const idValue = idIn.value.trim() || null;
        saved = await ctx.api('/api/items', { method: 'POST', body: { id: idValue, spec } });
      }
      closeModal();
      await ctx.refreshItems();
      ctx.renderSidebar();
      await ctx.selectItem(saved.id);
      toast(existing ? `Saved ${saved.id} as v${saved.version}.` : `Created ${saved.id}.`);
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.style.display = 'block';
      saveBtn.disabled = false;
    }
  }
  saveBtn.addEventListener('click', save);

  const modal = h('div', { class: 'modal' },
    h('div', { class: 'spread' },
      h('h3', {}, existing ? `Edit assessment · ${existing.id} (v${existing.version})` : 'New assessment'),
      h('button', { class: 'btn small ghost', type: 'button', onClick: closeModal }, 'Close'),
    ),
    h('div', { class: 'form-grid' },
      field('Title', titleIn),
      field('Question type', typeSel),
      existing ? null : field('Assessment ID (optional)', idIn),
      field('Function name (programming only)', fnIn),
      field('Intended competency', compIn),
      field('Bloom level', bloomIn),
      field('Question text', questionIn, 'full'),
      field('Reference answer', refIn, 'full'),
      field('Constraints (one per line)', constraintsIn),
      field('Competency signals (one per line)', signalsIn),
      field('Acceptable alternative methods (one per line)', methodsIn, 'full'),
      field('Accepted alternative answers', altsIn, 'full'),
      field('Example test cases', testsIn, 'full'),
      field('Grading rubric', rubricIn, 'full'),
    ),
    errorBox,
    h('div', { class: 'modal-actions' },
      h('button', { class: 'btn ghost', type: 'button', onClick: closeModal }, 'Cancel'),
      saveBtn,
    ),
  );
  openModal(modal);
}
