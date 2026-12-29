// Pure UIA Telegram helper v3: bind app ONCE outside, zero getApp inside, Send-button invoke sending.
function createTgHelper(gcu, waitMs, app) {
  const idn = (line) => {
    const m = String(line || '').trim().match(/^(\d+)/);
    return m ? parseInt(m[1], 10) : null;
  };
  const extractStr = (r) => {
    if (!r) return '';
    if (typeof r === 'string') return r;
    if (typeof r.state === 'string') return r.state;
    if (typeof r.tree === 'string') return r.tree;
    if (typeof r.text === 'string') return r.text;
    return '';
  };
  const getS = async () => {
    let s = '';
    for (let i = 0; i < 8; i++) {
      const r = await app.getState({ screenshot: false, disableDiffing: true, emit: false });
      s = extractStr(r);
      if (s && s.includes('MainWindow') && s.length > 1500) return s;
      await waitMs(1000);
    }
    return s || '';
  };

  const findSearchInner = (s) => {
    const lines = s.split('\n');
    const line = lines.find(l => /edit "Search"/.test(l) && l.includes('InputField::Inner') && !l.includes('viewport'));
    if (!line) return { id: null, value: '' };
    const vm = line.match(/Value: "((?:[^"\\]|\\.)*)"/);
    return { id: idn(line), value: vm ? vm[1] : '' };
  };

  const blurSearch = async () => {
    const s = await getS();
    const tb = s.split('\n').find(l => /^\s*\d+\s+titlebar /.test(l));
    if (tb) {
      await app.performSecondaryAction(idn(tb), 'set_focus');
      await waitMs(500);
    }
  };

  const clearSearch = async () => {
    let s = await getS();
    let si = findSearchInner(s);
    if (si.id && si.value) {
      await app.setValue(si.id, '');
      await waitMs(500);
      s = await getS();
    }
    const cancelLine = s.split('\n').find(l => /button "Cancel search"/.test(l));
    if (cancelLine) {
      await app.performSecondaryAction(idn(cancelLine), 'invoke');
      await waitMs(600);
    }
    await blurSearch();
  };

  const openBySearch = async (query, opts = {}) => {
    await clearSearch();
    // Also clear current chat draft if it looks like leftover link or our prior text (only when allowed by caller)
    const s0 = await getS();
    const si = findSearchInner(s0);
    if (!si.id) return { ok: false, err: 'no_search_box' };
    await app.setValue(si.id, query);
    await waitMs(opts.waitAfterSearch || 3000);
    const s1 = await getS();
    const lines = s1.split('\n');
    const chatIdx = lines.findIndex(l => l.includes('list "Chats"'));
    const scope = chatIdx >= 0 ? lines.slice(chatIdx + 1, chatIdx + 600) : lines;
    const cand = [];
    for (const l of scope) {
      const m = l.match(/listitem "((?:[^"\\]|\\.)*)"/);
      if (m) cand.push({ id: idn(l), label: m[1] });
    }
    const rawQ = query.toLowerCase().replace(/^https?:\/\/t\.me\//, '').replace(/^@/, '').split('/')[0];
    const score = (lbl) => {
      const ll = lbl.toLowerCase();
      if (/^folder /.test(ll) || /^saved messages/i.test(ll) || ll.includes('https://t.me')) return -100;
      if (opts.onlyPrivate && /^(group|channel|bot)[,，]/i.test(ll)) return -80;
      let sc = 0;
      if (ll.includes(rawQ)) sc += 10;
      if (opts.preferType && ll.startsWith(opts.preferType.toLowerCase() + ',')) sc += 5;
      if (opts.rejectBot && ll.startsWith('bot,')) sc -= 30;
      return sc;
    };
    cand.sort((a, b) => score(b.label) - score(a.label));
    if (!cand.length) return { ok: false, err: 'no_candidates' };
    const top = cand[0];
    if (score(top.label) < 0) return { ok: false, err: 'bad_top_candidate', topLabels: cand.slice(0, 5).map(c => c.label) };
    await app.performSecondaryAction(top.id, 'invoke');
    await waitMs(2200);
    await blurSearch();
    const s2 = await getS();
    const winTitleLine = s2.split('\n').find(l => /^\s*\d+\s+window "/.test(l)) || '';
    const wm = winTitleLine.match(/window "((?:[^"\\]|\\.)*)"/);
    return { ok: true, clickedLabel: top.label, windowTitle: wm ? wm[1] : winTitleLine };
  };

  const parseState = (s) => {
    const lines = s.split('\n');
    const winTitleLine = lines.find(l => /^\s*\d+\s+window "/.test(l)) || '';
    const wm = winTitleLine.match(/window "((?:[^"\\]|\\.)*)"/);
    const msgStart = lines.findIndex(l => l.includes('list "Messages"'));
    let baseIndent = 0, endIdx = lines.length;
    if (msgStart >= 0) {
      baseIndent = lines[msgStart].match(/^\s*/)[0].length;
      for (let i = msgStart + 1; i < lines.length; i++) {
        if (lines[i].trim() && lines[i].match(/^\s*/)[0].length <= baseIndent) { endIdx = i; break; }
      }
    }
    const messages = [];
    let cur = null;
    if (msgStart >= 0) {
      for (let i = msgStart + 1; i < endIdx; i++) {
        const l = lines[i].trim();
        if (/^\d+\s+listitem/.test(l)) {
          if (cur) messages.push(cur);
          const m = l.match(/^\d+\s+listitem(?:\s+"((?:[^"\\]|\\.)*)")?/);
          cur = { rawLabel: m && m[1] ? m[1] : '', sender: '', msg: '', delivery: '', time: '', status: '', type: '' };
        } else if (cur && /^\d+\s+dataitem/.test(l)) {
          const dm = l.match(/^\d+\s+dataitem(?:\s+"([^"]*)")?(?:,\s+Value:\s+"((?:[^"\\]|\\.)*)")?/);
          if (dm) {
            const name = dm[1] || '', val = dm[2] || '';
            if (name === 'Sender') cur.sender = val;
            else if (name === 'Message') cur.msg = val;
            else if (name === 'Delivery') cur.delivery = val;
            else if (name === 'Time') cur.time = val;
            else if (name === 'Type') cur.type = val;
            else if (!name && val === 'Seen') cur.status = 'Seen';
            else if (!name && val && !cur.status) cur.status = val;
          }
        } else if (cur && /^\d+\s+separator/.test(l)) {
          messages.push(cur); messages.push({ sep: 'UNREAD_BELOW' }); cur = null;
        }
      }
      if (cur) messages.push(cur);
    }
    // Bottom controls and dialog buttons across whole MainWidget ChatWidget section
    const controls = [];
    let writeEditId = null, writeEditVal = '';
    let sendBtnId = null, joinBtnId = null, infoBtnId = null, unpinBtnId = null, topBarSnippet = [];
    let inChatWidget = false;
    for (let i = 0; i < lines.length; i++) {
      const l = lines[i], t = l.trim();
      if (t.includes('class HistoryView::ChatWidget"')) inChatWidget = true;
      else if (inChatWidget && t.includes('class Dialogs::Widget"')) inChatWidget = false;
      if (!inChatWidget) continue;
      if (/button "Info"/.test(t)) infoBtnId = idn(t);
      if (/button "Unpin"/.test(t)) unpinBtnId = idn(t);
      const bm = t.match(/button "((?:[^"\\]|\\.)*)"/);
      if (bm && !/Minimize|Restore|Close|Call|Info|Chat menu|Go back|Search messages|Add attachment|Choose emoji|Record Voice|AI Editor|Article|Jump to bottom|Jump to mention/.test(bm[1])) {
        controls.push(bm[1]);
        if (/^Send$|^Send$/.test(bm[1]) || bm[1] === '发送') sendBtnId = idn(t);
        if (/join|加入/i.test(bm[1])) joinBtnId = idn(t);
      }
      if (/edit "Write a message/.test(t) && t.includes('InputField::Inner') && !t.includes('viewport')) {
        writeEditId = idn(t);
        const vm = t.match(/Value: "((?:[^"\\]|\\.)*)"/);
        writeEditVal = vm ? vm[1] : '';
      }
    }
    return {
      windowTitle: wm ? wm[1] : '',
      messages,
      controls: [...new Set(controls)].slice(0, 12),
      canWrite: !!writeEditId,
      writeEditId,
      writeEditVal,
      sendBtnId,
      joinBtnId,
      infoBtnId
    };
  };

  const readCurrent = async () => parseState(await getS());

  const openBySearchAndRead = async (query, opts = {}) => {
    const op = await openBySearch(query, opts);
    if (!op.ok) return { query, ok: false, open: op };
    const st = await readCurrent();
    return {
      query, ok: true, clicked: op.clickedLabel, windowTitle: st.windowTitle,
      bottom: st.controls, canWrite: st.canWrite, hasJoin: !!st.joinBtnId,
      messages: st.messages.slice(-(opts.maxMsgs || 20)).map(m => m.sep ? '--- UNREAD ---' : {
        sender: m.sender, delivery: m.delivery, status: m.status, time: m.time,
        msg: (m.msg || m.rawLabel || '').slice(0, opts.msgLen || 240)
      })
    };
  };

  const ensureDraftCleared = async () => {
    for (let k = 0; k < 3; k++) {
      const st = await readCurrent();
      if (!st.canWrite || !st.writeEditId || !st.writeEditVal) return;
      await app.performSecondaryAction(st.writeEditId, 'set_focus');
      await app.setValue(st.writeEditId, '');
      await waitMs(600);
    }
  };

  const sendTextToCurrent = async (text) => {
    if (!text || /退款|全额退|不过包退/.test(text)) return { ok: false, err: 'forbidden_word_or_empty' };
    await ensureDraftCleared();
    const st0 = await readCurrent();
    if (!st0.canWrite || !st0.writeEditId) {
      return { ok: false, err: 'no_write_box', windowTitle: st0.windowTitle, bottom: st0.controls };
    }
    const probe = text.replace(/\s+/g, '').slice(0, 12);

    // Real editor paste (setValue alone does not populate Qt internal buffer for private chat send)
    await app.performSecondaryAction(st0.writeEditId, 'set_focus');
    await waitMs(350);
    await app.paste(text);
    await waitMs(900);
    let st1 = await readCurrent();
    let pasteOk = (st1.writeEditVal || '').replace(/\s+/g, '').includes(probe);
    if (!pasteOk) {
      try { await app.click(st0.writeEditId); } catch (e) {}
      await waitMs(350);
      await app.performSecondaryAction(st0.writeEditId, 'set_focus');
      await app.paste(text);
      await waitMs(900);
      st1 = await readCurrent();
      pasteOk = (st1.writeEditVal || '').replace(/\s+/g, '').includes(probe);
    }
    if (!pasteOk) {
      await ensureDraftCleared();
      return { ok: false, err: 'paste_not_accepted', draftLen: (st1.writeEditVal || '').length };
    }

    await app.pressKey('Enter');
    await waitMs(2500);
    let st3 = await readCurrent();
    const findLastMine = (st) => st.messages.filter(m => !m.sep && (m.sender === 'Me' || /^(Sent|Not seen|Seen)$/.test(m.delivery || ''))).slice(-1)[0];
    let lastMine = findLastMine(st3);
    let draftCleared = !st3.writeEditVal || st3.writeEditVal.length === 0;

    if (!draftCleared || !(lastMine && ((lastMine.msg || lastMine.rawLabel || '').includes('S903282')))) {
      if (st3.sendBtnId && st3.writeEditId) {
        await app.performSecondaryAction(st3.writeEditId, 'set_focus');
        await waitMs(200);
        await app.performSecondaryAction(st3.sendBtnId, 'invoke');
        await waitMs(2500);
        st3 = await readCurrent();
        lastMine = findLastMine(st3) || lastMine;
        draftCleared = !st3.writeEditVal || st3.writeEditVal.length === 0;
      }
    }

    const matched = st3.messages.filter(m => !m.sep && (m.sender === 'Me' || /^(Sent|Not seen|Seen)$/.test(m.delivery || ''))).some(m => (m.msg || '').includes('S903282') || (m.rawLabel || '').includes('S903282'));
    if (!draftCleared && st3.canWrite && st3.writeEditId) {
      await ensureDraftCleared();
    }
    return {
      ok: !!(draftCleared && (matched || (lastMine && ((lastMine.msg || lastMine.rawLabel || '').includes('S903282'))))),
      method: 'paste',
      pasteOk,
      draftCleared: true,
      matchedInChat: !!matched,
      windowTitle: st3.windowTitle,
      lastMineMsg: lastMine ? (lastMine.msg || lastMine.rawLabel || '').slice(0, 100) : '',
      lastMineStatus: lastMine ? ((lastMine.delivery || '') + ' ' + (lastMine.time || '')).trim() : '',
      bottom: st3.controls
    };
  };

  const inspectAndJoin = async (handle, opts = {}) => {
    const clean = handle.replace(/^https?:\/\/t\.me\//, '').replace(/^@/, '').split('/')[0];
    const op = await openBySearch(clean, { preferType: opts.preferType || 'Group' });
    if (!op.ok) return { handle: clean, ok: false, err: 'open_failed', detail: op };
    let st = await readCurrent();
    // Avoid bot-only wrong match unless label matched
    const before = {
      title: st.windowTitle, clicked: op.clickedLabel, controls: st.controls,
      canWrite: st.canWrite, join: st.joinBtnId ? st.controls.filter(c => /join/i.test(c)) : [],
      msgTail: st.messages.slice(-15).map(m => m.sep ? 'UNREAD' : (m.sender || '') + ': ' + (m.msg || m.rawLabel || '').slice(0, 140))
    };
    let joinClicked = false, joinResult = null;
    if (!st.canWrite && st.joinBtnId) {
      const joinLabel = st.controls.find(c => /join/i.test(c)) || '';
      if (!/channel/i.test(joinLabel) && !/channel/i.test(st.windowTitle)) {
        // Looks like a group JOIN GROUP (or similar); try joining unless forbidJoin
        if (opts.allowJoin !== false) {
          await app.performSecondaryAction(st.joinBtnId, 'invoke');
          joinClicked = true;
          await waitMs(3500);
          st = await readCurrent();
          joinResult = { canWriteAfter: st.canWrite, bottomAfter: st.controls, titleAfter: st.windowTitle };
        }
      }
    }
    return {
      handle: clean, ok: true, before, joinClicked, joinResult,
      after: {
        title: st.windowTitle, canWrite: st.canWrite, controls: st.controls,
        msgs: st.messages.slice(-20).map(m => m.sep ? 'UNREAD' : (m.sender || '') + (m.delivery === 'Sent' ? '(Me)' : '') + ': ' + (m.msg || m.rawLabel || '').slice(0, 150))
      }
    };
  };

  return { getS, clearSearch, ensureDraftCleared, openBySearch, openBySearchAndRead, readCurrent, sendTextToCurrent, inspectAndJoin };
}

module.exports = { createTgHelper };