const message = document.querySelector('#message');
window.BookBridge.bind(document,window.BookBridgeUI);
const fallbackError = window.BookBridge.message('error_config');

const showError = (cfg, detail = '') => {
  if (!message) return;
  message.textContent = cfg?.labels?.error || fallbackError;
  if (detail) message.textContent += ` (${detail})`;
};

const validPath = (path, extension) => {
  if (
    typeof path !== 'string' ||
    !path ||
    !/^[A-Za-z0-9_./-]+$/.test(path) ||
    path.startsWith('/') ||
    path.includes('\\') ||
    path.split('/').some((part) => part === '' || part === '.' || part === '..') ||
    !path.endsWith(extension)
  ) {
    throw new Error('invalid path');
  }
};

let cfg;
try {
  const payload=await window.BookBridge.preferences();
  cfg = payload?.reader;

  if (!cfg || !Array.isArray(cfg.engines)) throw new Error('config');

  const requested = new URL(window.location.href).searchParams.get('engine') || 'pdf';
  const engine = cfg.engines.find((entry) => (
    entry && entry.id === requested && entry.enabled === true
  ));

  if (!engine) throw new Error('config');

  validPath(engine.module, '.mjs');

  const addons = cfg.addons ?? [];
  if (!Array.isArray(addons)) throw new Error('config');
  const enabledAddons = [];
  for (const addon of addons) {
    if (!addon || addon.enabled !== true) continue;
    if(addon.engines&&!addon.engines.includes(engine.id))continue;
    if (!addon.id || !addon.module || !/^[A-Za-z0-9_-]+$/.test(addon.id)) throw new Error('config');
    validPath(addon.module, '.mjs');
    enabledAddons.push(addon);
  }
  const addonPaths = [...new Set(enabledAddons.map((addon) => addon.module))];
  const moduleSet = new Set([engine.module]);
  if (addonPaths.some((path) => moduleSet.has(path) || (moduleSet.add(path), false))) throw new Error('config');

  const scripts = engine.scripts ?? [];
  if (!Array.isArray(scripts)) throw new Error('config');

  const paths = [];
  const pathSet = new Set();
  for (const script of scripts) {
    validPath(script, '.js');
    if (!pathSet.has(script)) {
      pathSet.add(script);
      paths.push(script);
    }
  }

  // Modules download together, the engine included; installation keeps the configured order.
  document.head.append(Object.assign(document.createElement('link'), { rel: 'modulepreload', href: `/reader/${engine.module}` }));
  const addonModules = enabledAddons.map((addon) => import(`./${addon.module}`).catch(() => null));

  for (const path of paths) {
    await new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = `/reader/${path}`;
      script.async = false;
      script.addEventListener('load', resolve, { once: true });
      script.addEventListener('error', reject, { once: true });
      document.head.appendChild(script);
    });
  }

  document.documentElement.dataset.readerEngine = engine.id;

  const params = new URL(window.location.href).searchParams;
  const addonContext = {
    reader: cfg,
    kind: params.get('kind'),
    id: params.get('book') || params.get('id'),
    documentId: params.get('id'),
    selectionLimit: payload.selection_limit,
    locationProtocol: payload.location_protocol,
  };
  const addonStatus = document.querySelector('#readerOptions')?.appendChild(
    Object.assign(document.createElement('p'), { role: 'status', hidden: true }),
  );
  for (const [index, addon] of enabledAddons.entries()) {
    try {
      const module = await addonModules[index];
      await module.install({ ...addonContext, addon });
    } catch {
      console.warn(addon.id);
      if (addonStatus) {
        addonStatus.hidden = false;
        addonStatus.textContent = cfg.labels?.addon_error ? window.BookBridge.text(cfg.labels, 'addon_error', { name: addon.label || addon.id }) : '';
      }
    }
  }

  await import(`./${engine.module}`);
} catch (error) {
  const detail = error instanceof Error && /^\d+$/.test(error.message)
    ? error.message
    : '';
  showError(cfg, detail);
}

