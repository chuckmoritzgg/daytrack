const root = document.getElementById('app');
const COLORS = ['#2458c5', '#b8402f', '#2f7d4f', '#8a3b8f', '#0f7480', '#8a5a00'];
const MIN = 60000;
let me, person, day = midnight(new Date()), data, map, layer, shown, timer, ticket = 0;

function midnight(d, add = 0) { return new Date(d.getFullYear(), d.getMonth(), d.getDate() + add); }
const isToday = () => +day === +midnight(new Date());

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'style') Object.entries(v).forEach(([a, b]) => el.style.setProperty(a, b));
    else if (k in el && k !== 'list') el[k] = v;
    else if (v !== null && v !== undefined) el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return el;
}

async function api(path, method = 'GET', body) {
  let r;
  try {
    r = await fetch('/api' + path, {
      method, headers: { 'X-Daytrack': '1', ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body && JSON.stringify(body)
    });
  } catch { throw new Error('The server cannot be reached. Check your connection.'); }
  const json = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== '/login') { showLogin(); throw new Error('Log in first.'); }
  if (!r.ok) throw new Error(typeof json.detail === 'string' ? json.detail : json.detail?.[0]?.msg || 'Something went wrong on the server.');
  return json;
}

function toast(text) {
  const t = document.getElementById('toast');
  t.textContent = text;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.textContent = ''; }, 5000);
}

// A form that disables itself while saving and shows what went wrong next to its button.
function form(save, ...kids) {
  const error = h('p', { className: 'error', role: 'alert' });
  const f = h('form', { className: 'stack' }, kids, error);
  f.onsubmit = async e => {
    e.preventDefault();
    error.textContent = '';
    const buttons = f.querySelectorAll('button');
    buttons.forEach(b => { b.disabled = true; });
    try { await save(f.elements); } catch (x) { error.textContent = x.message; }
    buttons.forEach(b => { b.disabled = false; });
  };
  return f;
}

// Formatting --------------------------------------------------------------------------------------

const clock = ts => new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const num = (n, digits = 0) => n.toLocaleString([], { maximumFractionDigits: digits });
const length = m => m < 950 ? `${num(Math.round(m / 10) * 10)}\u00a0m` : `${num(m / 1000, m < 9950 ? 1 : 0)}\u00a0km`;
function duration(ms) {
  const m = Math.max(1, Math.round(ms / MIN));
  return m < 60 ? `${m}\u00a0min` : m % 60 ? `${Math.floor(m / 60)}\u00a0h ${m % 60}\u00a0min` : `${m / 60}\u00a0h`;
}
const speed = v => `${num(v, v < 10 ? 1 : 0)}\u00a0km/h`;
function dayName() {
  const diff = Math.round((midnight(new Date()) - day) / 86400000);
  if (diff === 0) return 'Today';
  if (diff === 1) return 'Yesterday';
  return day.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' });
}
const color = s => s.place ? COLORS[s.place.id % COLORS.length] : 'var(--unnamed)';
const title = s => s.place?.name || s.address?.split(',')[0] || 'Unnamed place';

// Login and new accounts --------------------------------------------------------------------------

async function showLogin(creating = false) {
  clearInterval(timer);
  dropMap();
  const signup = await api('/signup').catch(() => ({ open: false }));
  creating = creating === true && signup.open;
  root.replaceChildren(h('div', { className: 'login' }, form(
    async f => {
      await api(creating ? '/signup' : '/login', 'POST',
        { name: f.name.value, password: f.password.value, ...(f.code ? { code: f.code.value } : {}) });
      person = null;
      await start();
    },
    h('img', { src: '/icon.svg', alt: '' }), h('h1', {}, creating ? 'Create your account' : 'Daytrack'),
    creating && h('p', { className: 'hint' }, 'This is your login for Daytrack. You connect Google in the next step.'),
    h('label', {}, 'Name', h('input', { name: 'name', autocomplete: 'username', autocapitalize: 'none', maxLength: 60, required: true })),
    h('label', {}, 'Password', creating && h('small', {}, 'At least 8 characters.'), h('input', { name: 'password', type: 'password',
      autocomplete: creating ? 'new-password' : 'current-password', ...(creating ? { minLength: 8 } : {}), required: true })),
    creating && signup.code && h('label', {}, 'Invitation code', h('input', { name: 'code', autocomplete: 'off', required: true })),
    h('button', { className: 'main' }, creating ? 'Create account' : 'Log in'),
    signup.open && h('button', { type: 'button', className: 'plain', onclick: () => showLogin(!creating) },
      creating ? 'I already have an account' : 'Create an account'))));
}

// Day ---------------------------------------------------------------------------------------------

function dropMap() { map?.remove(); map = null; }

function showDay() {
  clearInterval(timer);
  dropMap();
  if (!me.google && !me.demo && !me.people.length) return showConnect();
  person = me.people.find(p => p.id === person?.id) || me.people[0];
  const header = h('header', {},
    h('div', { className: 'people' }, me.people.map(p => h('button', {
      'aria-pressed': String(p === person), onclick: () => { person = p; shown = null; showDay(); }
    }, p.name))),
    h('div', { className: 'menu' }, h('button', { onclick: () => showPlaces() }, 'Places'), h('button', { onclick: showSettings }, 'Settings')));
  root.replaceChildren(h('div', { className: 'day' }, header, h('div', { id: 'map' }), h('div', { className: 'panel' })));
  map = L.map('map', { zoomControl: false }).setView([50, 10], 4);
  L.control.zoom({ position: 'bottomright' }).addTo(map);
  L.tileLayer(me.tiles.url, { attribution: me.tiles.credit, maxZoom: 19 }).addTo(map);
  map.createPane('dimmed').style.zIndex = 390;   // below the clicked trip
  layer = L.layerGroup().addTo(map);
  map.on('click', () => { if (shown) focus(null); });
  map.on('zoomend', thinLabels);
  if (!person) return showEmpty();
  load(true);
  timer = setInterval(() => { if (!document.hidden && isToday()) refresh(); }, 60000);
}

function showEmpty() {
  root.querySelector('.panel').append(h('div', { className: 'stack' }, h('h1', {}, 'Nobody is sharing with you yet'),
    h('p', {}, `When someone shares their location with ${me.google?.email || 'your Google account'} in Google Maps, they appear here by themselves.`),
    h('button', { onclick: act.now }, 'Check now')));
  timer = setInterval(async () => { me = await api('/me').catch(() => me); if (me.people.length) showDay(); }, 60000);
}

function showConnect() {
  root.replaceChildren(h('div', { className: 'settings' },
    h('header', {}, h('h1', {}, 'Connect your Google account'), h('button', { onclick: showSettings }, 'Settings')),
    h('p', {}, 'Daytrack then keeps a history of everyone who shares their location with you in Google Maps.'),
    connectSteps(start)));
}

async function refresh() {
  try { me = await api('/me'); person = me.people.find(p => p.id === person?.id); if (person) await load(false); } catch { /* the next round tries again */ }
}

async function load(fit) {
  const mine = ++ticket;
  try {
    const got = await api(`/people/${person.id}/timeline?start=${+day}&end=${+midnight(day, 1)}`);
    if (mine !== ticket || !map) return;
    data = got;
    renderDay();
    renderMap(fit);
  } catch (e) { if (mine === ticket) toast(e.message); }
}

function go(days) { day = midnight(day, days); shown = null; load(true); }

function renderDay() {
  const from = +day, to = +midnight(day, 1), now = Date.now(), segs = data.segments;
  const live = s => isToday() && s === segs.at(-1) && now - s.end < 120 * MIN;
  const picker = h('input', { type: 'date', 'aria-label': 'Choose a day', max: iso(new Date()), value: iso(day) });
  picker.onclick = () => picker.showPicker?.();
  picker.onchange = () => { if (picker.value) { const [y, m, d] = picker.value.split('-'); day = new Date(y, m - 1, d); go(0); } };
  const kids = [h('div', { className: 'when' },
    h('button', { 'aria-label': 'Previous day', disabled: !person.first || person.first >= from, onclick: () => go(-1) }, '‹'),
    h('h1', {}, dayName(), picker),
    h('button', { 'aria-label': 'Next day', disabled: isToday(), onclick: () => go(1) }, '›'))];

  if (me.status.error) kids.push(h('div', { className: 'notice' },
    h('p', {}, `Google stopped answering${me.status.ok ? ` on ${new Date(me.status.ok).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}` : ''}. ${me.status.error}`),
    h('button', { className: 'plain', onclick: showSettings }, 'Open settings')));
  if (!person.recording) kids.push(h('p', { className: 'notice' }, `Recording is paused for ${person.name}.`));
  else if (!person.sharing) kids.push(h('p', { className: 'notice' }, `${person.name} is not sharing a location right now.`));

  if (!segs.length) kids.push(h('p', { className: 'sum' }, isToday() && data.last
    ? `Nothing to show yet. Last seen at ${clock(data.last)}; a stay appears after 10 minutes in one place.`
    : 'No locations were recorded on this day.'));
  else {
    const pct = t => (Math.min(Math.max(t, from), to) - from) / (to - from) * 100;
    kids.push(h('div', { className: 'strip', 'aria-hidden': 'true' }, segs.map(s => h('i', {
      className: s.type, style: { left: pct(s.start) + '%', width: pct(s.end) - pct(s.start) + '%', ...(s.type === 'stay' ? { background: color(s) } : {}) }
    }))), h('div', { className: 'hours', 'aria-hidden': 'true' }, [0, 6, 12, 18, 24].map(x => h('span', {}, x))));
    const sum = h('p', { className: 'sum' });
    data.summary.places.forEach(p => sum.append(h('b', {}, p.name || 'Elsewhere'), ` ${duration(p.ms)}, `));
    if (data.summary.moving) sum.append(h('b', {}, 'On the way'), ` ${duration(data.summary.moving)} and ${length(data.summary.distance)}` + (data.summary.top ? `, up to ${speed(data.summary.top)} at ${clock(data.summary.top_at)}` : ''));
    else sum.lastChild.textContent = sum.lastChild.textContent.slice(0, -2);
    kids.push(sum);
    kids.push(h('ol', { className: 'track' }, segs.map((s, i) => h('li', {}, segment(s, i, live(s), from, to),
      s.type === 'stay' && !s.place && h('button', { className: 'plain name-it', onclick: () => placeDialog({ lat: s.lat, lon: s.lon, address: s.address }, () => load(false)) }, 'Save this place')))));
  }
  root.querySelector('.panel').replaceChildren(...kids);
}
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

function segment(s, i, live, from, to) {
  const start = Math.max(s.start, from), end = Math.min(s.end, to), ms = end - start;
  const quiet = s.silence && `No updates from ${clock(s.silence[0])} to ${clock(s.silence[1])}`;
  const props = { className: `seg ${s.type}${s.silence && s.type === 'trip' ? ' vague' : ''}`, 'aria-current': String(shown === s.start), 'data-start': s.start, onclick: () => focus(s) };
  if (s.type === 'trip') {
    const text = s.speed === null ? `About ${length(s.distance)} away` : `${duration(ms)}, ${length(s.distance)}`;
    return h('button', props, h('span', { className: 'times' }), h('span', { className: 'bar' }), h('span', { className: 'text' },
      h('strong', {}, text), h('span', {}, s.speed === null ? quiet : `${speed(s.speed)} on average${s.top ? `, ${speed(s.top)} at most` : ''}`),
      s.speed !== null && s.stopped >= 3 * MIN && h('span', {}, `Stood still for ${duration(s.stopped)}`),
      live && h('span', {}, 'On the way now')));
  }
  const height = Math.min(170, Math.max(58, Math.sqrt(ms / MIN) * 6.5));
  return h('button', { ...props, style: { '--c': color(s), height: height + 'px' } },
    h('span', { className: 'times' }, h('b', {}, s.start < from ? '' : clock(s.start)), h('b', {}, live || s.end >= to ? '' : clock(s.end))),
    h('span', { className: 'bar' }),
    h('span', { className: 'text' }, h('strong', {}, title(s)),
      h('span', {}, live ? `${s.start < from ? 'All day' : duration(ms)} so far, seen at ${clock(s.end)}` : duration(ms)),
      quiet && h('span', {}, quiet)));
}

function renderMap(fit) {
  layer.clearLayers();
  const bounds = [], trips = data.segments.filter(s => s.type === 'trip');
  const chosen = trips.find(s => s.start === shown);
  for (const s of trips) {
    const path = s.path.map(p => [p[0], p[1]]), wide = s === chosen ? 3 : 0;
    const line = o => L.polyline(path, {
      lineCap: 'round', lineJoin: 'round', bubblingMouseEvents: false, pane: chosen && s !== chosen ? 'dimmed' : 'overlayPane', ...o
    }).on('click', () => focus(s)).addTo(layer);
    if (s.speed === null) line({ color: '#56627a', weight: 3 + wide, dashArray: '2 8' });
    else { line({ color: '#152033', weight: 9 + wide }); line({ color: '#ffc83d', weight: 5 + wide }); }
    if (s !== chosen) line({ weight: 26, opacity: 0 });   // easier to hit with a finger
    bounds.push(...path);
  }
  if (chosen) waypoints(chosen);
  const done = new Set();
  for (const s of data.segments.filter(s => s.type === 'stay')) {
    const at = s.place ? [s.place.lat, s.place.lon] : [s.lat, s.lon], key = s.place ? s.place.id : at.map(x => x.toFixed(3)).join();
    bounds.push(at);
    if (done.has(key)) continue;
    done.add(key);
    const m = L.marker(at, { icon: L.divIcon({ className: 'pin', iconSize: [20, 20] }), alt: title(s) }).addTo(layer);
    m.getElement().style.setProperty('--c', color(s));
    m.bindTooltip(document.createTextNode(title(s)), { permanent: true, direction: 'top', offset: [0, -10], className: 'tag' });
    m.getTooltip().getElement()?.style.setProperty('--c', color(s));
    m.on('click', () => focus(s));
  }
  if (fit && bounds.length) map.fitBounds(bounds, { padding: [50, 50], maxZoom: 16, animate: false });
}

// Dots on every waypoint of the clicked trip, and time and speed on every second one.
function waypoints(s) {
  s.path.forEach(([lat, lon, ts, v], i) => {
    const text = clock(ts) + (v === null ? '' : `, ${speed(v)}`);
    const dot = L.circleMarker([lat, lon], { radius: 5, color: '#152033', weight: 2, fillColor: '#fff', fillOpacity: 1, bubblingMouseEvents: false }).addTo(layer);
    dot.bindTooltip(text, i % 2 ? { className: 'way' } : { permanent: true, direction: 'right', offset: [8, 0], className: 'way always' });
    if (i % 2) dot.on('click', () => dot.openTooltip());
  });
  thinLabels();
}

// Labels that would cover one another wait until the map is zoomed in further.
function thinLabels() {
  const taken = [];
  document.querySelectorAll('#map .way.always').forEach(el => {
    const a = el.getBoundingClientRect();
    const free = taken.every(b => a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
    el.style.visibility = free ? '' : 'hidden';
    if (free) taken.push(a);
  });
}

// Clicking the same thing again, or the empty map, shows everything as before.
function focus(s) {
  shown = !s || shown === s.start ? null : s.start;
  root.querySelectorAll('.seg').forEach(b => b.setAttribute('aria-current', String(b.dataset.start === String(shown))));
  renderMap(false);
  if (!shown) return;
  if (s.type === 'trip') map.fitBounds(s.path.map(p => [p[0], p[1]]), { paddingTopLeft: [40, 45], paddingBottomRight: [120, 30], maxZoom: 16, animate: false });
  else map.setView([s.lat, s.lon], 16);
  thinLabels();
}

// Places ------------------------------------------------------------------------------------------

function dialog(...kids) {
  const d = h('dialog', {}, kids);
  d.onclose = () => d.remove();
  document.body.append(d);
  d.showModal();
  return d;
}

const placeColor = p => COLORS[p.id % COLORS.length];

// The places book.
async function showPlaces() {
  clearInterval(timer);
  try {
    const places = await api('/places');
    const at = data?.segments?.find(s => s.type === 'stay');
    const middle = at || places[0] || { lat: 50, lon: 10 };
    dropMap();
    const list = h('ul', { className: 'book' });
    const fill = find => list.replaceChildren(...places.filter(p => `${p.name} ${p.address}`.toLowerCase().includes(find.toLowerCase())).map(p => {
      const who = p.person_id && me.people.find(x => x.id === p.person_id)?.name;
      return h('li', {}, h('button', { onclick: () => placeDialog(p, showPlaces) }, h('i', { style: { background: placeColor(p) } }),
        h('span', {}, h('strong', {}, p.name), h('span', {}, p.address || 'No address yet'),
          h('span', {}, `Within ${num(p.radius)} m${who ? `, only for ${who}` : ''}`))));
    }));
    fill('');
    root.replaceChildren(h('div', { className: 'settings' },
      h('header', {}, h('h1', {}, 'Places'), h('button', { className: 'main', onclick: start }, 'Done')),
      h('div', { className: 'stack' },
        !places.length && h('p', {}, 'Save the places you know here, or press “Save this place” on a stay in the day view. Earlier days pick up the nickname too.'),
        places.length > 7 && h('label', {}, 'Search', h('input', { type: 'search', oninput: e => fill(e.target.value) })),
        list, h('div', {}, h('button', { onclick: () => placeDialog({ lat: middle.lat, lon: middle.lon }, showPlaces) }, 'Add a place')))));
  } catch (e) { toast(e.message); }
}

// Adds or changes a place. `place` has an id once it is saved.
function placeDialog(place, done) {
  let spot = [place.lat, place.lon];
  const box = h('div', { className: 'spot' });
  const address = h('input', { name: 'address', value: place.address || '', maxLength: 200, autocomplete: 'off' });
  const radius = h('input', { name: 'radius', type: 'number', min: 30, max: 2000, value: place.radius || 150, required: true });
  const d = dialog(form(async f => {
    await api(place.id ? `/places/${place.id}` : '/places', place.id ? 'PUT' : 'POST', {
      name: f.name.value, address: address.value, lat: spot[0], lon: spot[1], radius: +radius.value, person_id: +f.who.value || null });
    d.close();
    await done();
  }, h('h2', {}, place.id ? 'Change place' : 'Save a place'),
    h('label', {}, 'Nickname', h('input', { name: 'name', value: place.name || '', placeholder: 'School', required: true, maxLength: 60, autocomplete: 'off' })),
    h('label', {}, 'Address', address),
    h('div', {}, box, h('p', { className: 'hint' }, 'Tap the map to move the place.')),
    h('label', {}, 'Radius in metres', h('small', {}, 'Everything this close to the middle counts as the place.'), radius),
    h('label', {}, 'Used for', h('select', { name: 'who' }, h('option', { value: '' }, 'Everyone I follow'),
      me.people.map(p => h('option', { value: p.id, selected: p.id === place.person_id }, `Only ${p.name}`)))),
    h('div', { className: 'row' }, h('button', { className: 'main' }, 'Save place'), h('button', { type: 'button', onclick: () => d.close() }, 'Cancel'),
      place.id && h('button', { type: 'button', className: 'danger', onclick: async () => {
        if (!await confirmDialog(`Delete the place ${place.name}? The history stays.`, 'Delete place')) return;
        try { await api(`/places/${place.id}`, 'DELETE'); d.close(); await done(); } catch (e) { toast(e.message); }
      } }, 'Delete'))));
  const own = L.map(box, { zoomControl: false }).setView(spot, 15);
  L.control.zoom({ position: 'bottomright' }).addTo(own);
  L.tileLayer(me.tiles.url, { attribution: me.tiles.credit, maxZoom: 19 }).addTo(own);
  const circle = L.circle(spot, { radius: +radius.value, color: '#2458c5', weight: 3, fillOpacity: .2 }).addTo(own);
  const dot = L.circleMarker(spot, { radius: 5, color: '#fff', weight: 2, fillColor: '#2458c5', fillOpacity: 1 }).addTo(own);
  radius.oninput = () => { if (+radius.value >= 30) circle.setRadius(+radius.value); };
  own.fitBounds(circle.getBounds(), { padding: [30, 30], maxZoom: 17, animate: false });
  if (!place.id && !place.address) own.setZoom(14);
  let typed = !!place.id && !!address.value;
  address.oninput = () => { typed = true; };
  own.on('click', async e => {
    const { lat, lng } = e.latlng.wrap();
    spot = [lat, lng];
    circle.setLatLng(spot);
    dot.setLatLng(spot);
    if (typed) return;
    const found = await api(`/address?lat=${lat}&lon=${lng}`).catch(() => null);
    if (found && !typed) address.value = found.address;
  });
  d.addEventListener('close', () => own.remove());
}

// Settings ----------------------------------------------------------------------------------------

async function showSettings() {
  clearInterval(timer);
  try {
    me = await api('/me');
    person = me.people.find(p => p.id === person?.id) || me.people[0];
    dropMap();
    root.replaceChildren(h('div', { className: 'settings' },
      h('header', {}, h('h1', {}, 'Settings'), h('button', { className: 'main', onclick: start }, 'Done')),
      googleSection(), peopleSection(), recordingSection(), accountSection()));
  } catch (e) { toast(e.message); }
}

function act(label, className, run, question) {
  return h('button', { type: 'button', className, onclick: async e => {
    if (question && !await confirmDialog(question, label)) return;
    const b = e.target;
    b.disabled = true;
    try { await run(); await showSettings(); } catch (x) { toast(x.message); }
    b.disabled = false;
  } }, label);
}
function confirmDialog(question, label) {
  return new Promise(done => {
    const d = dialog(h('div', { className: 'stack' }, h('p', {}, question), h('div', { className: 'row' },
      h('button', { className: 'main', onclick: () => { done(true); d.close(); } }, label),
      h('button', { onclick: () => d.close() }, 'Cancel'))));
    d.addEventListener('close', () => done(false));
  });
}

act.now = async e => {
  e.target.disabled = true;
  try { await api('/google/read', 'POST'); await start(); } catch (x) { toast(x.message); }
};

function connectSteps(done) {
  const connect = body => async f => { await api('/google', 'POST', body(f)); toast('Google connected'); await done(); };
  const link = (href, text, className) => h('a', { href, className, target: '_blank', rel: 'noopener' }, text);
  return h('div', { className: 'stack' },
    h('p', { className: 'hint' }, 'Google has no permission for shared locations that a website could ask for, so a small browser extension carries the sign-in over. You need it only for connecting.'),
    h('ol', { className: 'steps' },
      h('li', {}, 'Add the extension to your browser. ',
        h('a', { href: '/daytrack-extension.zip', className: 'button', download: '' }, 'Download the extension'),
        h('span', { className: 'hint' }, 'Chrome or Edge on a computer: unzip it, open chrome://extensions, switch on Developer mode, press “Load unpacked” and choose the folder. For Firefox, also on Android phones, see the README.')),
      h('li', {}, 'Come back to this page and click the Daytrack icon among your browser’s extensions.'),
      h('li', {}, 'Press “Sign in with Google”, log in, and press “I agree”. This page then continues by itself.')),
    h('details', {}, h('summary', {}, 'Copy the sign-in by hand instead'),
      h('ol', {},
        h('li', {}, 'On a computer, open ', link('https://accounts.google.com/EmbeddedSetup', 'accounts.google.com/EmbeddedSetup'), ', log in and press “I agree”. The page may keep loading after that; leave it open.'),
        h('li', {}, 'On that page press F12. Open Storage (Firefox) or Application (Chrome, Edge), then Cookies, then accounts.google.com.'),
        h('li', {}, 'Copy the value next to ', h('code', {}, 'oauth_token'), ' and paste it here within a few minutes.')),
      form(connect(f => ({ oauth_token: f.token.value })),
        h('label', {}, 'oauth_token', h('input', { name: 'token', placeholder: 'oauth2_4/…', autocomplete: 'off', required: true })),
        h('button', { className: 'main' }, 'Connect Google'))),
    h('p', { className: 'hint' }, 'The sign-in is stored on this server and gives wide access to your Google account, so only do this on a server you trust. You can end it at any time in your Google account under Security, Your devices.'),
    h('details', {}, h('summary', {}, 'Use browser cookies instead'),
      h('p', { className: 'hint' }, 'A fallback. Google often ends these sessions after hours or days.'),
      h('ol', {},
        h('li', {}, 'In a Firefox private window, sign in at ', link('https://www.google.com/maps', 'google.com/maps'), '.'),
        h('li', {}, 'Export the cookies for google.com with a cookies.txt extension.'),
        h('li', {}, 'Close the window without signing out, and paste the file’s content here.')),
      form(connect(f => ({ cookies: f.cookies.value })),
        h('label', {}, 'Cookies', h('textarea', { name: 'cookies', spellcheck: false, required: true })),
        h('button', { className: 'main' }, 'Connect Google'))));
}

function googleSection() {
  const { google, status } = me;
  const when = t => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  return h('section', {}, h('h2', {}, 'Google account'),
    me.demo ? h('p', {}, 'This is the demo with invented people. Set DEMO=0 and restart to connect Google.')
    : !google ? connectSteps(showSettings)
    : h('div', { className: 'stack' },
      h('p', {}, `Connected${google.email ? ` as ${google.email}` : ''}. ` + (status.ok ? `Last read ${when(status.ok)}, ${status.sharing} ${status.sharing === 1 ? 'person' : 'people'} sharing with you.` : '')),
      status.error && h('p', { className: 'error' }, status.error),
      h('div', { className: 'row' }, act('Read locations now', '', () => api('/google/read', 'POST')),
        act('Disconnect', 'danger', () => api('/google', 'DELETE'), 'Disconnect Google? Recorded history stays, but nothing new is added.')),
      h('details', { open: !!status.sign_in }, h('summary', {}, 'Sign in again'), connectSteps(showSettings))));
}

function peopleSection() {
  return h('section', {}, h('h2', {}, 'People'),
    !me.people.length && h('p', {}, 'People appear here once they share their location with your Google account.'),
    me.people.map(p => h('div', { className: 'item' }, form(async f => {
      await api(`/people/${p.id}`, 'PUT', { nickname: f.nickname.value, recording: f.recording.checked });
      toast('Saved'); await showSettings();
    }, h('label', {}, p.google_name + (p.sharing ? '' : ' (not sharing now)'), h('input', { name: 'nickname', value: p.nickname, placeholder: 'Show a different name', maxLength: 60 })),
      h('label', { className: 'check' }, h('input', { type: 'checkbox', name: 'recording', checked: p.recording }), 'Record history'),
      h('div', { className: 'row' }, h('button', {}, 'Save'),
        act('Delete history', 'danger', () => api(`/people/${p.id}/history`, 'DELETE'), `Delete everything recorded for ${p.name}? This cannot be undone.`))))));
}

function recordingSection() {
  const settings = me.settings;
  return h('section', {}, h('h2', {}, 'Recording'), form(async f => {
    const days = +f.days.value;
    if (days && (!settings.retention_days || days < settings.retention_days)
      && !await confirmDialog(`Delete all history older than ${days} days, now and from here on? This cannot be undone.`, 'Delete older history')) return;
    await api('/settings', 'PUT', { retention_days: days });
    toast('Saved');
    settings.retention_days = days;
  }, h('p', {}, 'Locations are read every 5 minutes, and every 3 minutes while someone is on the way.'),
    h('label', {}, 'Keep history for … days', h('small', {}, '0 keeps it for good.'),
      h('input', { name: 'days', type: 'number', min: 0, max: 36500, value: settings.retention_days, required: true })),
    h('div', {}, h('button', { className: 'main' }, 'Save'))));
}

function accountSection() {
  return h('section', {}, h('h2', {}, `Your login, ${me.name}`), form(async f => {
    await api('/password', 'POST', { current: f.current.value, new: f.fresh.value });
    f.current.value = f.fresh.value = '';
    toast('Password changed');
  }, h('label', {}, 'Current password', h('input', { name: 'current', type: 'password', autocomplete: 'current-password', required: true })),
    h('label', {}, 'New password', h('small', {}, 'At least 8 characters.'), h('input', { name: 'fresh', type: 'password', autocomplete: 'new-password', minLength: 8, required: true })),
    h('div', { className: 'row' }, h('button', {}, 'Change password'))),
    h('div', {}, h('button', { onclick: async () => { try { await api('/logout', 'POST'); me = person = data = null; showLogin(); } catch (e) { toast(e.message); } } }, 'Log out')),
    h('details', {}, h('summary', {}, 'Delete account'), form(async f => {
      await api('/account/delete', 'POST', { password: f.password.value });
      me = person = data = null;
      toast('Account deleted');
      showLogin();
    }, h('p', { style: { 'margin-top': '.8rem' } }, 'Deletes your login, your Google sign-in and all recorded history from this server. This cannot be undone.'),
      h('label', {}, 'Password', h('input', { name: 'password', type: 'password', autocomplete: 'current-password', required: true })),
      h('div', {}, h('button', { className: 'danger' }, 'Delete account and history')))));
}

// Start -------------------------------------------------------------------------------------------

async function start() {
  try { me = await api('/me'); showDay(); }
  catch (e) {
    if (e.message !== 'Log in first.') root.replaceChildren(h('div', { className: 'login' }, h('div', { className: 'stack' },
      h('h1', {}, 'Offline'), h('p', {}, e.message), h('button', { className: 'main', onclick: start }, 'Try again'))));
  }
}
// The browser extension reports here after it has handed over a Google sign-in.
window.addEventListener('message', async e => {
  if (e.source !== window || e.origin !== location.origin || e.data?.daytrack !== 'google') return;
  if (e.data.error) return toast(e.data.error);
  await start();
  toast('Google connected');
});
document.addEventListener('visibilitychange', () => { if (!document.hidden && map && person && isToday()) refresh(); });
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js');
start();
