/* The desktop window gets a small, explicit bridge instead of the whole window.__TAURI__ API. */
(() => {
  const internals = window.__TAURI_INTERNALS__;
  const invoke = internals && typeof internals.invoke === 'function'
    ? (command, args) => internals.invoke(command, args) : null;
  const label = internals?.metadata?.currentWindow?.label || 'main';

  function getCurrentWindow() {
    return {
      label,
      minimize: () => invoke('plugin:window|minimize', {label}),
      toggleMaximize: () => invoke('plugin:window|toggle_maximize', {label}),
      close: () => invoke('plugin:window|close', {label}),
      isMaximized: () => invoke('plugin:window|is_maximized', {label}),
      onResized: callback => {
        const handler = () => {
          try { callback({payload: {width: window.innerWidth, height: window.innerHeight}}); } catch (error) { console.warn(error); }
        };
        window.addEventListener('resize', handler);
        return () => window.removeEventListener('resize', handler);
      }
    };
  }

  window.VALDesktop = invoke
    ? {isDesktop: true, invoke, getCurrentWindow}
    : {isDesktop: false, invoke: null, getCurrentWindow: null};
})();
