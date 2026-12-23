// Per-capability policy badges and locking. The switch values still live in S.functions;
// this layer only explains what the current agent level and PC access allow.
const CAPABILITY_BADGE_TEXT = {
  text: 'Todos los modos',
  light: 'Ligero+',
  balanced: 'Estándar+',
  advanced: 'Solo Completo',
  full_pc: 'Requiere Toda la PC',
  shell: 'Requiere aislamiento',
  extras: 'No disponible ahora'
};

function capabilityRequirement(key) {
  if (key === 'date') return {allowed: true, badge: ''};
  const mode = currentAgentMode();
  if (!modeAllowsFunc(key, mode)) {
    if (key === 'learning') return {allowed: false, badge: CAPABILITY_BADGE_TEXT.light};
    return {allowed: false, badge: CAPABILITY_BADGE_TEXT[CAPABILITY_MIN_MODE[key] || 'light']};
  }
  const extras = key === 'learning' || ['memory', 'skills', 'history'].includes(key);
  if (extras && !extrasAccessReady()) return {allowed: false, badge: CAPABILITY_BADGE_TEXT.extras};
  if (['console', 'computer', 'admin'].includes(key) && !funcAccessReady(key)) {
    return {allowed: false, badge: CAPABILITY_BADGE_TEXT.full_pc};
  }
  if (key === 'shell' && !funcAccessReady(key)) return {allowed: false, badge: CAPABILITY_BADGE_TEXT.shell};
  return {allowed: true, badge: CAPABILITY_BADGE_TEXT[CAPABILITY_MIN_MODE[key] || 'text']};
}

function syncCapabilityPolicyUI() {
  const busyNow = (typeof busy !== 'undefined' && busy) || (typeof engineBusy !== 'undefined' && engineBusy);
  for (const row of document.querySelectorAll('#toolsWindow .capability-row')) {
    const key = row.dataset.capability;
    const input = row.querySelector('input[id="f_' + key + '"]');
    if (!input) continue;
    const req = capabilityRequirement(key);
    row.dataset.capabilityState = req.allowed ? (effectiveFunc(key) ? 'on' : 'off') : 'locked';
    const badge = row.querySelector(':scope > .tool-capability-badge');
    if (badge) {
      const text = uiText(req.badge);
      if (badge.textContent !== text) badge.textContent = text;
      badge.hidden = !text;
    }
    input.disabled = busyNow || !req.allowed;
    input.setAttribute('aria-disabled', String(input.disabled));
  }
  const legend = document.getElementById('capabilityPolicyLegend');
  if (legend) {
    const text = uiText('Las bloqueadas indican el nivel o acceso que necesitan. Cada modo recuerda tus interruptores.');
    if (legend.textContent !== text) legend.textContent = text;
  }
}

function setupCapabilityPolicyUI() {
  if (document.getElementById('capabilityPolicyLegend')) return;
  const host = document.getElementById('controls-tools');
  if (!host) return;
  const controls = [...host.querySelectorAll('input[type="checkbox"][id^="f_"]')];
  for (const input of controls) {
    const key = input.id.slice(2);
    const label = input.closest('label.chk');
    if (!label) continue;
    let row = label.closest('.check-line');
    if (!row) {
      // Checkboxes without a help button were never wrapped by events.js; never use their
      // whole tool-group as the row, or two capabilities would share one badge.
      row = document.createElement('div');
      row.className = 'check-line';
      label.replaceWith(row);
      row.append(label);
    }
    row.classList.add('capability-row');
    row.dataset.capability = key;
    if (!row.querySelector(':scope > .tool-capability-badge')) {
      const badge = document.createElement('span');
      badge.className = 'tool-capability-badge';
      badge.setAttribute('aria-hidden', 'false');
      const help = row.querySelector(':scope > .help-trigger');
      if (help) row.insertBefore(badge, help); else row.append(badge);
    }
  }
  const legend = document.createElement('p');
  legend.id = 'capabilityPolicyLegend';
  legend.className = 'mini capability-policy-legend';
  legend.setAttribute('role', 'note');
  const anchor = document.getElementById('configureMCPs');
  if (anchor?.parentElement) anchor.after(legend); else host.prepend(legend);
  window.VALI18n?.onChange?.(syncCapabilityPolicyUI);
  syncCapabilityPolicyUI();
}
