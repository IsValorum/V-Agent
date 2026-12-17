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
      destroy: () => invoke('plugin:window|destroy', {label}),
      isMaximized: () => invoke('plugin:window|is_maximized', {label}),
      onCloseRequested: handler => {
        const transform = internals && internals.transformCallback;
        if (!invoke || typeof transform !== 'function') return Promise.resolve(()=>{});
        const target = {kind: 'Window', label};
        const eventHandler = transform(async event => {
          const closeEvent = {
            event: event && event.event,
            id: event && event.id,
            prevented: false,
            preventDefault() { this.prevented = true; },
            isPreventDefault() { return this.prevented; }
          };
          try { await handler(closeEvent); }
          catch (error) { console.warn('Close request:', error); closeEvent.preventDefault(); }
          if (!closeEvent.isPreventDefault()) {
            try { await invoke('plugin:window|destroy', {label}); }
            catch (error) { console.warn('Window destroy:', error); }
          }
        });
        return invoke('plugin:event|listen', {event: 'tauri://close-requested', target, handler: eventHandler})
          .then(eventId => () => invoke('plugin:event|unlisten', {event: 'tauri://close-requested', eventId}));
      },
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
