// The conversation's long-running objective in its own floating window. The goal lives in the agent
// process; this window reads and writes it through /api/harness/goal and never keeps its own copy.
(function () {
  const STATUS_LABEL = {active: 'En curso', paused: 'En pausa', completed: 'Completado'};
  let loadSeq = 0;
  let saving = false;
  let lastGoal = null;

  function host() {
    return document.getElementById('goalHost');
  }

  function conversationId(create = false) {
    try {
      if (create && typeof ensureConversationId === 'function') return String(ensureConversationId() || '');
      if (typeof activeChatId === 'function') return String(activeChatId() || '');
    } catch {}
    return '';
  }

  function winOpen() {
    return !!(window.VALWindows && window.VALWindows.isOpen && window.VALWindows.isOpen('goal'));
  }

  function syncButton(goal = lastGoal) {
    const button = document.getElementById('openGoal');
    if (!button) return;
    button.setAttribute('aria-expanded', String(winOpen()));
    // Active goals glow yellow while they are being worked on; completed goals stay green.
    // Paused or absent goals leave the button unlit.
    const status = goal?.status || '';
    const lit = status === 'active' || status === 'completed';
    button.classList.toggle('agent-active', lit);
    button.classList.toggle('goal-active', status === 'active');
    button.classList.toggle('goal-completed', status === 'completed');
    button.dataset.goalStatus = status;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function makeButton(label, primary, onclick) {
    const button = element('button', 'soft-btn' + (primary ? ' primary' : ''), label);
    button.type = 'button';
    button.onclick = () => { if (!saving) onclick(); };
    return button;
  }

  function feedback(text) {
    const box = host();
    if (!box) return;
    const line = box.querySelector('.goal-note');
    if (line) line.textContent = text || '';
  }

  async function load() {
    const box = host();
    if (!box) return;
    const chat = conversationId();
    const seq = ++loadSeq;
    if (!chat) {
      renderEmpty('Sin objetivo para este chat nuevo. El agente lo crea cuando la tarea es larga, o escríbelo aquí.', true);
      return;
    }
    try {
      const data = await requestJSON('/api/harness/goal?conversation_id=' + encodeURIComponent(chat), {cache: 'no-store'});
      if (seq !== loadSeq || conversationId() !== chat) return;
      render(data && data.goal);
    } catch (error) {
      if (seq !== loadSeq) return;
      lastGoal = null;
      syncButton();
      renderEmpty(error.message || 'No se pudo leer el objetivo.', false);
    }
  }

  function relayout() {
    // AUTO_HEIGHT windows size from their content; rendering new content must ask for a new layout.
    if (winOpen()) window.VALWindows?.arrange?.();
  }

  function refresh() {
    // Load even with the panel closed: the top-bar button must show that a goal is active.
    load();
    syncButton();
  }

  async function change(action, text, field) {
    if (saving) return;
    // Setting a goal in a brand-new chat creates its conversation identifier now; the first
    // message later attaches to that same conversation, so the goal is already there.
    const chat = conversationId(action === 'set');
    if (!chat) return;
    if (action === 'set') {
      text = String(text || '').trim();
      if (!text) {
        feedback('Escribe un objetivo.');
        field?.focus();
        return;
      }
    }
    saving = true;
    const buttons = host()?.querySelectorAll('button') || [];
    buttons.forEach(button => { button.disabled = true; });
    try {
      await requestJSON('/api/harness/goal', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({conversation_id: chat, action, text})
      });
      saving = false;
      load();
    } catch (error) {
      saving = false;
      buttons.forEach(button => { button.disabled = false; });
      feedback(error.message || 'No se pudo cambiar el objetivo.');
    }
  }

  function renderEmpty(message, withForm) {
    const box = host();
    if (!box) return;
    lastGoal = null;
    syncButton();
    box.textContent = '';
    box.append(element('p', 'mini goal-empty', uiText(message)));
    if (withForm) appendForm(box, '');
    relayout();
  }

  function appendForm(box, initial) {
    const label = element('label', 'mini goal-label', uiText('Objetivo de esta conversación'));
    const field = element('textarea', 'goal-text');
    field.rows = 3;
    field.maxLength = 1000;
    field.value = initial || '';
    field.placeholder = uiText('Objetivo de esta conversación');
    label.htmlFor = field.id = 'goalWindowInput';
    const actions = element('div', 'goal-actions');
    const save = makeButton(uiText('Guardar objetivo'), true, () => change('set', field.value, field));
    actions.append(save);
    box.append(label, field, actions, element('p', 'mini goal-note', ''));
    box.querySelector('.goal-note').setAttribute('role', 'status');
    relayout();
  }

  function render(goal) {
    const box = host();
    if (!box) return;
    lastGoal = goal || null;
    syncButton(lastGoal);
    box.textContent = '';
    if (!goal) {
      renderEmpty('Sin objetivo. El agente lo crea cuando la tarea es larga, o escríbelo aquí.', true);
      return;
    }
    const head = element('div', 'goal-head');
    const badge = element('span', 'goal-status', uiText(STATUS_LABEL[goal.status] || goal.status));
    badge.dataset.status = goal.status || '';
    head.append(badge);
    box.append(head, element('p', 'goal-title', goal.text || ''));

    const editGoal = () => {
      box.textContent = '';
      appendForm(box, goal.text || '');
      box.querySelector('.goal-text')?.focus();
    };
    const actions = element('div', 'goal-actions');
    actions.append(makeButton(uiText('Editar'), goal.status === 'completed', editGoal));
    if (goal.status === 'paused') {
      actions.append(makeButton(uiText('Reanudar'), true, () => change('resume')));
    } else if (goal.status !== 'completed') {
      actions.append(makeButton(uiText('Pausar'), false, () => change('pause')));
    }
    if (goal.status !== 'completed') actions.append(makeButton(uiText('Marcar completado'), false, () => change('complete')));
    const remove = makeButton(uiText('Eliminar'), false, () => change('clear'));
    remove.classList.add('goal-danger');
    actions.append(remove);
    box.append(actions, element('p', 'mini goal-note', ''));
    box.querySelector('.goal-note').setAttribute('role', 'status');
    relayout();
  }

  function init() {
    const win = document.getElementById('goalWindow');
    const open = document.getElementById('openGoal');
    if (open) {
      open.onclick = (event) => {
        event.preventDefault();
        if (window.VALWindows) window.VALWindows.toggle('goal');
      };
    }
    if (win) {
      win.addEventListener('fw:open', () => { syncButton(); load(); });
      win.addEventListener('fw:close', () => { syncButton(); });
    }
    window.VALI18n?.onChange?.(() => { load(); });
    syncButton();
  }

  window.VALGoalWindow = {load, refresh, render};
  init();
})();
