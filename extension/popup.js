const api = globalThis.browser ?? chrome;
const text = document.getElementById('text'), go = document.getElementById('go');

// Runs in the open page: is this Daytrack, and is someone logged in?
async function look() {
  try {
    const signup = await fetch('/api/signup').then(r => r.json());
    if (typeof signup.demo !== 'boolean') return 'other';
    if (signup.demo) return 'demo';
    return (await fetch('/api/me')).ok ? 'ready' : 'login';
  } catch { return 'other'; }
}

(async () => {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  let state = 'other';
  try { [{ result: state }] = await api.scripting.executeScript({ target: { tabId: tab.id }, func: look }); } catch { /* not a normal page */ }
  if (state !== 'ready') {
    text.textContent = {
      login: 'Log in to Daytrack on this page first, then open this again.',
      demo: 'This Daytrack runs in demo mode, which cannot connect Google.'
    }[state] || 'Open your Daytrack page, then open this again.';
    return;
  }
  const url = new URL(tab.url);
  text.textContent = `Google opens in a new tab. Log in and press “I agree”. Your sign-in then goes to your Daytrack at ${url.host} and nowhere else.`;
  go.hidden = false;
  go.onclick = async () => {
    // Asked for this one address, so the sign-in can still be delivered if the browser unloads the page.
    const granted = api.permissions.request({ origins: [`${url.protocol}//${url.hostname}/*`] });
    // Saved before the answer: some browsers close this window while they ask.
    api.runtime.sendMessage({ tabId: tab.id, origin: url.origin });
    if (await granted) { await api.runtime.sendMessage({ open: true }); window.close(); }
    else text.textContent = 'Daytrack cannot be reached without that permission. Press the button to try again.';
  };
})();
