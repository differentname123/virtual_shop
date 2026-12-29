const fs = require('fs');

function parseCSV(s) {
  const rows = []; let row = [], cur = '', inQ = false;
  s = s.replace(/^\uFEFF/, '');
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (inQ) {
      if (c === '"') { if (s[i + 1] === '"') { cur += '"'; i++; } else inQ = false; }
      else cur += c;
    } else {
      if (c === '"') inQ = true;
      else if (c === ',') { row.push(cur); cur = ''; }
      else if (c === '\n') { row.push(cur); rows.push(row); row = []; cur = ''; }
      else if (c !== '\r') cur += c;
    }
  }
  if (cur || row.length) { row.push(cur); rows.push(row); }
  return rows;
}
function toCSV(rows) {
  return rows.map(r => r.map(v => {
    v = v == null ? '' : String(v);
    return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  }).join(',')).join('\r\n');
}

const base = 'W:/project/python_project/virtual_shop/outreach/';
const rf = JSON.parse(fs.readFileSync(base + 'tg_personal_dm_results.json', 'utf8'));
const tList = JSON.parse(fs.readFileSync(base + 'tg_personal_todo_clean.json', 'utf8'));

const remaining = tList.filter(x => !rf[x.idx] || rf[x.idx].done === false).map(x => ({ idx: x.idx, u: x.username, tc: x.textCode }));
const doneVals = Object.values(rf).filter(v => v.done);
const sentTotal = doneVals.filter(v => v.sent).length;

// 1. Expanded TG CSV sync by original 0-based data row index (item.idx)
const extPath = 'C:/Users/zxh/.gemini/antigravity/brain/73342936-a173-427c-a04f-c6f7dee8cd2f/all_telegram_targets_expanded.csv';
const extRows = parseCSV(fs.readFileSync(extPath, 'utf8'));
const extHead = extRows[0];
const stCol = extHead.findIndex(h => h.trim() === '状态');
let syncedExt = 0;
for (const item of tList) {
  if (item.idx >= 2000) continue;
  const r = rf[item.idx];
  if (!r || !r.done) continue;
  const i = item.idx + 1;
  if (i >= extRows.length) continue;
  let label;
  if (r.sent) label = '[x]已发送(个人号直连_' + (r.textCode || '') + ')';
  else if (r.status === 'mutual_only_restricted') label = '[~]TG仅互关未达_需B渠道';
  else label = '[~]' + (r.status || '未完成');
  while (extRows[i].length < extHead.length) extRows[i].push('');
  extRows[i][stCol] = label;
  syncedExt++;
}
const ts = Date.now();
fs.writeFileSync(extPath + '.bak_sync_' + ts, fs.readFileSync(extPath));
fs.writeFileSync(extPath, toCSV(extRows), 'utf8');

// 2. 992 CSV sync by TG username (only newly confirmed sent)
const m992Path = 'C:/Users/zxh/.gemini/antigravity/brain/73342936-a173-427c-a04f-c6f7dee8cd2f/all_partners_zero_omission.csv';
const rows = parseCSV(fs.readFileSync(m992Path, 'utf8'));
const head = rows[0], data = rows.slice(1);
const col = k => head.indexOf(k);

const sentByU = {};
for (const k of Object.keys(rf)) {
  const r = rf[k];
  if (r && r.done && r.sent && r.username) {
    const u = String(r.username).toLowerCase().replace(/^@/, '');
    sentByU[u] = r.textCode || '2A';
  }
}
let updated992 = 0;
for (const r of data) {
  if (r[col('勾选')] === '[x]') continue;
  const tgField = r[col('公开TG商务号')] || '';
  const toks = tgField.match(/[a-zA-Z0-9_]{4,32}/g) || [];
  const hitU = toks.map(x => x.toLowerCase()).find(u => sentByU[u]);
  if (hitU) {
    r[col('勾选')] = '[x]';
    r[col('核验状态')] = 'TG个人号已发(' + sentByU[hitU] + '原文已确认)';
    updated992++;
  }
}
fs.writeFileSync(m992Path + '.bak_sync_' + ts, fs.readFileSync(m992Path));
fs.writeFileSync(m992Path, toCSV([head, ...data]), 'utf8');

const tierCnt = {};
let totalX = 0;
for (const r of data) {
  const t = r[col('分级')] || '空';
  if (!tierCnt[t]) tierCnt[t] = { total: 0, x: 0 };
  tierCnt[t].total++;
  if (r[col('勾选')] === '[x]') { tierCnt[t].x++; totalX++; }
}

fs.appendFileSync(base + '通宵硬门禁精简进度.log', '[' + new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(11, 19) + '] TG个人号队列同步CSV完成 syncedExt=' + syncedExt + ' updated992=' + updated992 + ' totalX=' + totalX + '\n', 'utf8');

console.log(JSON.stringify({ remaining, sentTotalTgPersonal: sentTotal, syncedExt, updated992, totalX, tierCnt }, null, 1));
