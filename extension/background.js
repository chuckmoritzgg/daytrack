const api = globalThis.browser ?? chrome;
const SIGN_IN = 'https://accounts.google.com/EmbeddedSetup';
const MAX_WAIT = 15 * 60 * 1000;
let busy = false, opening = false;

const job = async () => (await api.storage.session.get('job')).job;
const save = value => api.storage.session.set({ job: value });

async function openGoogle() {
  if (opening) return;   // The button and the permission event both ask for this.
  opening = true;
  try { await openOnce(); } finally { opening = false; }
}

async function openOnce() {
  const current = await job();
  if (!current || current.googleTab) return;
  await api.cookies.remove({ url: SIGN_IN, name: 'oauth_token' });   // one left from an earlier try no longer works
  const tab = await api.tabs.create({ url: SIGN_IN });
  await save({ ...current, googleTab: tab.id, started: Date.now() });
}

api.runtime.onMessage.addListener((message, sender, reply) => {
  (message.open ? openGoogle() : save({ tabId: message.tabId, origin: message.origin })).then(() => reply(true));
  return true;
});
api.permissions.onAdded.addListener(openGoogle);

// Google leaves the one-time token in this cookie once the person has agreed.
api.cookies.onChanged.addListener(async ({ cookie, removed }) => {
  if (removed || cookie.name !== 'oauth_token' || !cookie.value.startsWith('oauth2_4/') || busy) return;
  busy = true;
  try {
    const current = await job();
    if (!current?.googleTab || Date.now() - current.started > MAX_WAIT) return;
    await api.storage.session.remove('job');
    await deliver(current, cookie.value);
    await api.cookies.remove({ url: SIGN_IN, name: 'oauth_token', storeId: cookie.storeId });
  } finally { busy = false; }
});

// Runs in the Daytrack page, so the request carries that page's own login.
async function hand(origin, token) {
  if (location.origin !== origin) return false;
  let error = null;
  try {
    const r = await fetch('/api/google', {
      method: 'POST', headers: { 'X-Daytrack': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ oauth_token: token })
    });
    if (!r.ok) error = (await r.json().catch(() => ({}))).detail || 'Daytrack did not accept the sign-in.';
  } catch { error = 'The Daytrack server cannot be reached.'; }
  window.postMessage({ daytrack: 'google', error: error && String(error) }, location.origin);
  return true;
}

async function loaded(tabId) {
  for (let i = 0; i < 60; i++) {
    if ((await api.tabs.get(tabId)).status === 'complete') return;
    await new Promise(r => setTimeout(r, 250));
  }
}

async function deliver({ tabId, origin, googleTab }, token) {
  let done = false;
  const run = async id => {
    const [{ result }] = await api.scripting.executeScript({ target: { tabId: id }, func: hand, args: [origin, token] });
    return result;
  };
  try {
    await api.tabs.update(tabId, { active: true });   // also reloads the page if the browser had unloaded it
    await loaded(tabId);
    done = await run(tabId);
  } catch { /* the page was closed */ }
  if (!done) {
    const tab = await api.tabs.create({ url: origin + '/' });
    await loaded(tab.id);
    await run(tab.id);
  }
  await api.tabs.remove(googleTab).catch(() => {});
}
