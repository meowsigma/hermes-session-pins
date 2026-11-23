// Public-SDK lifecycle shims and controlled I/O; NOT native Ink acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import cp from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import register from '../tui/pins.mjs';

function harness(t) {
  const originalHome = process.env.HERMES_HOME;
  const home = fs.mkdtempSync(join(tmpdir(), 'pins-lifecycle-'));
  fs.writeFileSync(join(home, 'state.db'), 'synthetic metadata file');
  process.env.HERMES_HOME = home;
  const effects = [], pending = [];
  let state, app;
  t.mock.method(cp, 'execFile', (_file, _args, options, callback) => {
    assert.equal(options.env.HERMES_HOME, home);
    pending.push(callback);
    return { kill() {}, stdin: { end() {} } };
  });
  syncBuiltinESMExports();
  const sdk = { h: (type, props) => ({ type, props }), React: { useEffect: fn => effects.push(fn) },
    defineWidgetApp: a => (app = a),
    updateWidget: (_app, fn) => { if (state) state = fn(state); },
    isCtrl: (key, ch, target) => key.ctrl && ch.toLowerCase() === target };
  register(sdk);
  t.after(() => {
    t.mock.restoreAll();
    syncBuiltinESMExports();
    if (originalHome === undefined) delete process.env.HERMES_HOME;
    else process.env.HERMES_HOME = originalHome;
    fs.rmSync(home, { recursive: true, force: true });
  });
  const h = {
    get state() { return state; }, pending, home,
    resetRegistration() { register(sdk); },
    open(arg = '') { state = app.init(arg); const view = app.render({ state }); view.type(view.props); },
    mount() { effects.shift()(); },
    key(key, ch = '') { state = app.reduce(state, { key, ch }); },
    succeed(rows = [{ id: 'exact-key', title: 'Project', pinned: true }]) { pending.shift()(null, JSON.stringify({ home, rows })); },
  };
  h.open(); h.mount(); h.succeed();
  assert.equal(h.state.loading, false);
  h.key({ escape: true });
  assert.equal(h.state, null);
  return h;
}

test('reopen remembers the tab and exact selected chat while clearing search', t => {
  const h = harness(t);
  h.open(); h.mount();
  h.key({ ctrl: true }, 'r');
  h.succeed([
    { id: 'pinned-a', title: 'Alpha', pinned: true },
    { id: 'other-b', title: 'Other project', pinned: false },
    { id: 'pinned-c', title: 'Third', pinned: true },
  ]);
  h.key({ rightArrow: true });
  h.key({}, 'Other');
  h.key({ escape: true });
  h.open(); h.mount();
  assert.equal(h.state.loading, false);
  assert.equal(h.state.query, '');
  assert.equal(h.state.all, true);
  assert.equal(h.state.rows[h.state.index].id, 'other-b');
  assert.equal(h.pending.length, 0);
});

test('a fresh inventory restores selection by ID after rows reorder', t => {
  const h = harness(t);
  const rows = [
    { id: 'alpha', title: 'Alpha', pinned: true },
    { id: 'other', title: 'Other', pinned: false },
    { id: 'third', title: 'Third', pinned: true },
  ];
  h.open(); h.mount(); h.key({ ctrl: true }, 'r'); h.succeed(rows);
  h.key({ rightArrow: true }); h.key({ downArrow: true }); h.key({ escape: true });
  fs.appendFileSync(join(h.home, 'state.db'), 'changed');
  h.open(); h.mount();
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
  h.succeed([rows[2], rows[0], rows[1]]);
  assert.equal(h.state.all, true);
  assert.equal(h.state.rows[h.state.index].id, 'other');
});

test('typing during a fresh load takes priority over remembered selection', t => {
  const h = harness(t);
  const rows = [
    { id: 'alpha', title: 'Alpha', pinned: true },
    { id: 'other', title: 'Alpha other', pinned: false },
  ];
  h.open(); h.mount(); h.key({ ctrl: true }, 'r'); h.succeed(rows);
  h.key({ rightArrow: true }); h.key({ downArrow: true }); h.key({ escape: true });
  fs.appendFileSync(join(h.home, 'state.db'), 'changed');
  h.open(); h.mount(); h.key({}, 'Alpha'); h.succeed(rows);
  assert.equal(h.state.query, 'Alpha');
  assert.equal(h.state.index, 0);
});

for (const [name, key, ch = ''] of [
  ['Tab', { tab: true }], ['Left', { leftArrow: true }], ['Right', { rightArrow: true }],
  ['Up', { upArrow: true }], ['Down', { downArrow: true }],
  ['Page Up', { pageUp: true }], ['Page Down', { pageDown: true }],
  ['Backspace', { backspace: true }], ['Delete', { delete: true }], ['Clear', { ctrl: true }, 'u'],
]) test(`${name} during loading cancels automatic selection restoration`, t => {
  const h = harness(t);
  const rows = [
    { id: 'alpha', title: 'Alpha', pinned: true },
    { id: 'other', title: 'Other', pinned: true },
  ];
  h.open(); h.mount(); h.key({ ctrl: true }, 'r'); h.succeed(rows);
  h.key({ rightArrow: true }); h.key({ downArrow: true }); h.key({ escape: true });
  fs.appendFileSync(join(h.home, 'state.db'), 'changed');
  h.open(); h.mount(); h.key(key, ch); h.succeed(rows);
  assert.equal(h.state.index, 0);
});

test('explicit refresh cancels pending restoration and ignores the cancelled reply', t => {
  const h = harness(t);
  const rows = [
    { id: 'alpha', title: 'Alpha', pinned: true },
    { id: 'other', title: 'Other', pinned: true },
  ];
  h.open(); h.mount(); h.key({ ctrl: true }, 'r'); h.succeed(rows);
  h.key({ rightArrow: true }); h.key({ downArrow: true }); h.key({ escape: true });
  fs.appendFileSync(join(h.home, 'state.db'), 'changed');
  h.open(); h.mount(); h.key({ ctrl: true }, 'r');
  h.succeed(rows);
  assert.equal(h.state.loading, true, 'cancelled response cannot land');
  h.succeed(rows);
  assert.equal(h.state.index, 0);
});

for (const [label, key, ch, action] of [
  ['resume', { return: true }, '', 'resume'], ['pin', { ctrl: true }, 'p', 'pin'],
]) test(`successful ${label} copy remembers position without using the real clipboard`, t => {
  const h = harness(t);
  const copied = [];
  t.mock.method(cp, 'execFileSync', (_file, _args, options) => { copied.push(options.input); });
  syncBuiltinESMExports();
  h.open('all'); h.mount(); h.key({ ctrl: true }, 'r');
  h.succeed([
    { id: 'alpha', title: 'Alpha', pinned: true },
    { id: 'other', title: 'Other', pinned: false },
  ]);
  h.key({ downArrow: true }); h.key(key, ch);
  assert.equal(h.state, null);
  assert.deepEqual(copied, [`/${action} other`]);
  h.open(); h.mount();
  assert.equal(h.state.all, true);
  assert.equal(h.state.rows[h.state.index].id, 'other');
});

for (const arg of ['all', 'find', 'list', 'manage', 'Alpha']) test(`explicit ${arg} launch keeps its existing semantics`, t => {
  const h = harness(t);
  h.open('all'); h.mount(); h.key({ ctrl: true }, 'r');
  h.succeed([{ id: 'alpha', title: 'Alpha', pinned: true }, { id: 'other', title: 'Other', pinned: false }]);
  h.key({ downArrow: true }); h.key({ escape: true });
  h.open(arg); h.mount();
  assert.equal(h.state.all, ['all', 'find'].includes(arg));
  assert.equal(h.state.query, arg === 'Alpha' ? 'Alpha' : '');
  assert.equal(h.state.index, 0);
});

for (const condition of ['removed', 'no longer pinned', 'empty']) test(`${condition} remembered target falls back only within fresh visible rows`, t => {
  const h = harness(t);
  h.open(); h.mount(); h.key({ ctrl: true }, 'r');
  h.succeed([{ id: 'alpha', title: 'Alpha', pinned: true }, { id: 'other', title: 'Other', pinned: true }]);
  h.key({ downArrow: true }); h.key({ escape: true });
  fs.appendFileSync(join(h.home, 'state.db'), 'changed');
  h.open(); h.mount();
  h.succeed(condition === 'empty' ? [] : [
    { id: 'alpha', title: 'Alpha', pinned: true },
    ...(condition === 'no longer pinned' ? [{ id: 'other', title: 'Other', pinned: false }] : []),
  ]);
  assert.equal(h.state.all, false);
  assert.equal(h.state.index, 0);
  assert.equal(h.state.loading, false);
  assert.equal(h.state.error, '');
  assert.equal(h.state.rows.filter(r => r.pinned).length, condition === 'empty' ? 0 : 1);
});

test('a new widget registration starts on Pinned rather than inheriting another window', t => {
  const h = harness(t);
  h.open('all'); h.mount(); h.key({ escape: true });
  h.resetRegistration();
  h.open(); h.mount();
  assert.equal(h.state.all, false);
  assert.equal(h.state.query, '');
  assert.equal(h.state.index, 0);
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
  h.succeed();
});

test('Ctrl+C remembers the tab while clearing the next search', t => {
  const h = harness(t);
  h.open('all'); h.mount(); h.key({}, 'Project'); h.key({ ctrl: true }, 'c');
  assert.equal(h.state, null);
  h.open(); h.mount();
  assert.equal(h.state.all, true);
  assert.equal(h.state.query, '');
});

test('a cached mount makes one metadata decision, not a second racy cache read', t => {
  const h = harness(t);
  const real = fs.statSync;
  let checks = 0;
  t.mock.method(fs, 'statSync', (...args) => {
    if (/\/state\.db(?:-wal)?$/.test(args[0]) && ++checks > 2) {
      throw Object.assign(new Error('synthetic second-check failure'), { code: 'EIO' });
    }
    return real(...args);
  });
  syncBuiltinESMExports();
  h.open();
  assert.equal(h.state.loading, false);
  h.mount();
  assert.equal(checks, 2, 'one DB + WAL check; no gap between two cache decisions');
  assert.equal(h.pending.length, 0);
  assert.equal(h.state.loading, false);
  h.key({ escape: true });
});

test('cache rejection clears selectable rows before reload, and late replies stay closed', t => {
  const h = harness(t);
  t.mock.method(fs, 'statSync', () => { throw Object.assign(new Error('synthetic metadata failure'), { code: 'EIO' }); });
  syncBuiltinESMExports();
  h.open();
  h.mount();
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
  assert.equal(h.pending.length, 1);
  h.key({ return: true });
  assert.equal(h.state.loading, true);
  h.key({ escape: true });
  h.succeed();
  assert.equal(h.state, null);
});

test('forced refresh bypasses cache and a failed refresh cannot restore old rows', t => {
  const h = harness(t);
  h.open(); h.mount();
  assert.equal(h.pending.length, 0);
  h.key({ ctrl: true }, 'r');
  assert.equal(h.pending.length, 1);
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
  h.pending.shift()(new Error('synthetic CLI failure'), '');
  assert.equal(h.state.loading, false);
  assert.deepEqual(h.state.rows, []);
  assert.match(h.state.error, /Could not read chats/);
  h.key({ escape: true });
  h.open();
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
});

test('a profile enablement edit invalidates a warm reopen and fences an in-flight reply', t => {
  const h = harness(t);
  const config = join(h.home, 'config.yaml');
  fs.writeFileSync(config, 'plugins: {enabled: [session-pins]}');
  h.open();
  assert.equal(h.state.loading, true);
  assert.deepEqual(h.state.rows, []);
  h.mount();
  fs.writeFileSync(config, 'plugins: {disabled: [session-pins]}');
  h.succeed();
  assert.equal(h.state.loading, false);
  assert.deepEqual(h.state.rows, []);
  assert.match(h.state.error, /configuration changed/);
});
