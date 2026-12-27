// The conversation's task checklist in its own floating window. The plan lives in the agent
// process; this window reads and writes it through /api/harness/plan and never keeps its own copy.
(function () {
  const STATUS_LABEL = {pending: 'Pendiente', in_progress: 'En curso', completed: 'Completado'};
  const STATUS_NEXT = {pending: 'in_progress', in_progress: 'completed', completed: 'pending'};
  const STATUS_GLYPH = {pending: '', in_progress: '›', completed: '✓'};
  let loadSeq = 0;
  let saving = false;
  let lastTodos = [];

  function host() {
    return document.getElementById('planHost');
  }

  function conversationId(create = false) {
    try {
      if (create && typeof ensureConversationId === 'function') return String(ensureConversationId() || '');
      if (typeof activeChatId === 'function') return String(activeChatId() || '');
    } catch {}
    return '';
  }

  function winOpen() {
    return !!(window.VALWindows && window.VALWindows.isOpen && window.VALWindows.isOpen('plan'));
  }

  function syncButton(todos = lastTodos) {
    const button = document.getElementById('openPlan');
    if (!button) return;
    button.setAttribute('aria-expanded', String(winOpen()));
    const list = Array.isArray(todos) ? todos : [];
    const total = list.length;
    const done = list.filter(item => item?.status === 'completed').length;
    const status = !total ? '' : (done === total ? 'completed' : 'active');
    const lit = status === 'active' || status === 'completed';
    button.classList.toggle('agent-active', lit);
    button.classList.toggle('plan-active', status === 'active');
    button.classList.toggle('plan-completed', status === 'completed');
    button.dataset.planStatus = status;
    button.title = total ? `${uiText('Plan de tareas')} (${done}/${total})` : uiText('Plan de tareas');
    button.setAttribute('aria-label', button.title);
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
    const line = box.querySelector('.plan-note');
    if (line) line.textContent = text || '';
  }

  async function load() {
    const box = host();
    if (!box) return;
    const chat = conversationId();
    const seq = ++loadSeq;
    if (!chat) {
      render([], 'Sin plan para este chat nuevo. El agente lo crea cuando la tarea tiene varios pasos, o añade pasos aquí.');
      return;
    }
    try {
      const data = await requestJSON('/api/harness/plan?conversation_id=' + encodeURIComponent(chat), {cache: 'no-store'});
      if (seq !== loadSeq || conversationId() !== chat) return;
      render(Array.isArray(data?.todos) ? data.todos : []);
    } catch (error) {
      if (seq !== loadSeq) return;
      lastTodos = [];
      syncButton();
      renderError(error.message || 'No se pudo leer el plan.');
    }
  }

  function relayout() {
    if (winOpen()) window.VALWindows?.arrange?.();
  }

  function refresh() {
    load();
    syncButton();
  }

  async function change(payload, field) {
    if (saving) return;
    const chat = conversationId(payload.action === 'add');
    if (!chat) return;
    if (payload.action === 'add') {
      const text = String(payload.text || '').trim();
      if (!text) {
        feedback(uiText('Escribe un paso.'));
        field?.focus();
        return;
      }
      payload = {...payload, text};
    }
    saving = true;
    const buttons = host()?.querySelectorAll('button') || [];
    buttons.forEach(button => { button.disabled = true; });
    try {
      const data = await requestJSON('/api/harness/plan', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({conversation_id: chat, ...payload})
      });
      saving = false;
      render(Array.isArray(data?.todos) ? data.todos : []);
    } catch (error) {
      saving = false;
      buttons.forEach(button => { button.disabled = false; });
      feedback(error.message || uiText('No se pudo actualizar el plan.'));
    }
  }

  function renderError(message) {
    const box = host();
    if (!box) return;
    box.textContent = '';
    box.append(element('p', 'mini plan-empty', uiText(message)));
    relayout();
  }

  function appendAddForm(box) {
    const form = element('form', 'plan-add');
    const input = element('input', 'plan-input');
    input.type = 'text';
    input.maxLength = 300;
    input.placeholder = uiText('Nuevo paso…');
    input.setAttribute('aria-label', uiText('Nuevo paso…'));
    const addBtn = element('button', 'soft-btn primary', uiText('Añadir'));
    addBtn.type = 'submit';
    form.onsubmit = (event) => {
      event.preventDefault();
      change({action: 'add', text: input.value}, input);
    };
    form.append(input, addBtn);
    box.append(form);
  }

  function render(todos, emptyMessage = 'Sin plan activo. El agente crea una lista de pasos en tareas largas, o añade pasos aquí.') {
    const box = host();
    if (!box) return;
    const items = Array.isArray(todos) ? todos : [];
    lastTodos = items;
    syncButton(items);
    box.textContent = '';

    if (items.length) {
      const done = items.filter(item => item?.status === 'completed').length;
      const pct = Math.round((done / items.length) * 100);
      const head = element('div', 'plan-head');
      const badge = element('span', 'plan-status', `${done} / ${items.length} ${uiText('Completado').toLowerCase()}`);
      badge.dataset.status = done === items.length ? 'completed' : 'active';
      const clearBtn = makeButton(uiText('Quitar'), false, () => change({action: 'clear'}));
      clearBtn.classList.add('plan-clear');
      clearBtn.title = uiText('Limpiar plan');
      head.append(badge, clearBtn);

      const bar = element('div', 'plan-progress');
      bar.setAttribute('role', 'progressbar');
      bar.setAttribute('aria-valuemin', '0');
      bar.setAttribute('aria-valuemax', String(items.length));
      bar.setAttribute('aria-valuenow', String(done));
      const fill = element('span', 'plan-progress-fill');
      fill.style.width = pct + '%';
      fill.dataset.status = badge.dataset.status;
      bar.append(fill);

      const list = element('ul', 'plan-list');
      items.forEach((item, index) => {
        const status = STATUS_LABEL[item?.status] ? item.status : 'pending';
        const row = element('li', 'plan-item');
        row.dataset.status = status;

        const toggle = element('button', 'plan-check', STATUS_GLYPH[status]);
        toggle.type = 'button';
        toggle.dataset.status = status;
        toggle.title = uiText(STATUS_LABEL[status]);
        toggle.setAttribute('aria-label', `${index + 1}. ${item.content || ''} — ${uiText(STATUS_LABEL[status])}`);
        toggle.onclick = () => change({action: 'status', index, status: STATUS_NEXT[status]});

        const text = element('span', 'plan-item-text', item?.content || '');
        // The window is i18n-observed (for its static head); never translate user/model-authored steps.
        text.dataset.userContent = '1';
        const remove = element('button', 'plan-item-remove', '×');
        remove.type = 'button';
        remove.title = uiText('Quitar');
        remove.setAttribute('aria-label', uiText('Quitar'));
        remove.onclick = () => change({action: 'remove', index});

        row.append(toggle, text, remove);
        list.append(row);
      });
      box.append(head, bar, list);
    } else {
      box.append(element('p', 'mini plan-empty', uiText(emptyMessage)));
    }

    appendAddForm(box);
    const noteLine = element('p', 'mini plan-note', '');
    noteLine.setAttribute('role', 'status');
    box.append(noteLine);
    relayout();
  }

  function init() {
    const win = document.getElementById('planWindow');
    const open = document.getElementById('openPlan');
    if (open) {
      open.onclick = (event) => {
        event.preventDefault();
        if (window.VALWindows) window.VALWindows.toggle('plan');
      };
    }
    if (win) {
      win.addEventListener('fw:open', () => { syncButton(); load(); });
      win.addEventListener('fw:close', () => { syncButton(); });
    }
    window.VALI18n?.onChange?.(() => { load(); });
    syncButton();
  }

  window.VALPlanWindow = {load, refresh, render};
  init();
})();
