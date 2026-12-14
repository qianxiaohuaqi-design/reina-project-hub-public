'use strict';

const api = '/api/project-mcp-review';
const node = id => document.getElementById(id);
const notice = node('notice');
const secret = node('new-secret');
const pageSize = 50;
let offset = 0;
let nextOffset = null;

async function request(path, value) {
  const response = await fetch(path, value === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Workspace-Request': '1' },
    body: JSON.stringify(value),
  });
  if (!response.ok) {
    const error = new Error((await response.json().catch(() => ({}))).detail || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function element(tag, text) {
  const item = document.createElement(tag);
  item.textContent = text;
  return item;
}

function button(text, handler) {
  const item = element('button', text);
  item.type = 'button';
  item.addEventListener('click', () => finish(handler, item));
  return item;
}

async function finish(handler, button) {
  if (button) button.disabled = true;
  notice.textContent = '';
  try { await handler(); }
  catch (error) { notice.textContent = error.message; }
  finally { if (button) button.disabled = false; }
}

async function load() {
  let results;
  try {
    const state = node('queue-state').value;
    results = await Promise.all(['principals', `operations?state=${state}&offset=${offset}&limit=${pageSize}`, 'audit']
      .map(path => request(`${api}/${path}`)));
  } catch (error) {
    if (error.status === 401) {
      node('sign-in').hidden = false;
      node('session').hidden = true;
      return;
    }
    throw error;
  }
  const [principals, operations, audits] = results.map(value => value.items);
  nextOffset = results[1].next_offset;
  node('previous-page').disabled = offset === 0;
  node('next-page').disabled = nextOffset === null;
  node('sign-in').hidden = true;
  node('session').hidden = false;
  const names = new Map(principals.map(item => [item.id, item.name]));
  node('principals').replaceChildren(...principals.map(item => {
    const row = element('p', `${item.name} · ${item.can_propose ? '可提交审批' : '只读'} · ${item.enabled ? '启用' : '停用'} `);
    row.append(button(item.enabled ? '停用' : '重新启用', async () => {
      await request(`${api}/principals/${item.id}`, { enabled: !item.enabled });
      await load();
    }));
    return row;
  }));
  node('queue').replaceChildren(...operations.map(item => {
    const card = element('article', '');
    card.append(element('h3', `${names.get(item.principal_id) || item.principal_id} · ${item.state}`));
    card.append(element('pre', JSON.stringify({ 当前: item.before, 提议: item.proposal }, null, 2)));
    if (item.state === 'pending' || item.state === 'approved') {
      for (const approve of item.state === 'pending' ? [true, false] : [false]) {
        card.append(button(approve ? '批准此提议' : '拒绝此提议', async () => {
          await request(`${api}/operations/${item.preview_id}`, { payload_hash: item.payload_hash, approve });
          await load();
        }));
      }
    }
    return card;
  }));
  if (!operations.length) node('queue').textContent = '暂无提议。';
  node('audit').replaceChildren(...audits.map(item => element('p', `${item.created_at} · ${names.get(item.principal_id) || item.principal_id} · ${item.actor} · ${item.event}`)));
}

node('login').addEventListener('submit', event => {
  event.preventDefault();
  finish(async () => {
    const field = event.target.elements.password;
    await request('/api/login', { password: field.value });
    field.value = '';
    await load();
  }, event.submitter);
});
node('register').addEventListener('submit', event => {
  event.preventDefault();
  finish(async () => {
    const values = new FormData(event.target);
    const item = await request(`${api}/principals`, { name: values.get('name'), can_propose: values.has('propose') });
    secret.querySelector('textarea').value = item.token;
    secret.hidden = false;
    event.target.reset();
    await load();
  }, event.submitter);
});
secret.querySelector('button').addEventListener('click', () => {
  secret.querySelector('textarea').value = '';
  secret.hidden = true;
});
node('refresh').addEventListener('click', event => finish(load, event.currentTarget));
node('queue-state').addEventListener('change', () => { offset = 0; finish(load); });
node('previous-page').addEventListener('click', () => {
  offset = Math.max(0, offset - pageSize);
  finish(load);
});
node('next-page').addEventListener('click', () => {
  if (nextOffset === null) return;
  offset = nextOffset;
  finish(load);
});
finish(load);
