'use strict';
module.exports = {
  createRunner(deps) {
    const { gcu, waitMs } = deps;
    const fs = require('fs');
    const QQ_PATH = 'E:\\install\\qq\\QQ.exe';
    const outDir = 'W:/project/python_project/virtual_shop/outreach/';
    const queuePath = outDir + 'qq_groups_apply_queue.json';
    let cachedSearchApp = null;

    function idOf(line) { return parseInt(line.trim().match(/^(\d+)/)[1], 10); }
    function unwrap(r) {
      if (r && typeof r === 'object' && typeof r.state === 'string') return r.state;
      return typeof r === 'string' ? r : String(r || '');
    }

    async function getSearchApp(forceRebind) {
      if (cachedSearchApp && !forceRebind) return cachedSearchApp;
      const wins = await gcu.listWindows(QQ_PATH, { emit: false });
      const w = (wins || []).find(w => w.title === '全网搜索');
      if (!w) throw new Error('NO_SEARCH_WINDOW');
      cachedSearchApp = await gcu.getApp(QQ_PATH, { windowId: w.id });
      return cachedSearchApp;
    }

    async function withSearch(fn) {
      for (let i = 0; i < 2; i++) {
        try {
          const app = await getSearchApp(i > 0);
          return await fn(app);
        } catch (e) {
          cachedSearchApp = null;
          if (i === 1) throw e;
        }
      }
    }

    async function gsQ() {
      return withSearch(app => app.getState({ screenshot: false, disableDiffing: true, emit: false }).then(unwrap));
    }

    async function closeDlgsSafe() {
      const wins = await gcu.listWindows(QQ_PATH, { emit: false });
      const dlgs = (wins || []).filter(w => w.title === '加好友/群');
      for (const dw of dlgs) {
        try {
          const dApp = await gcu.getApp(QQ_PATH, { windowId: dw.id });
          const s = unwrap(await dApp.getState({ screenshot: false, disableDiffing: true, emit: false }));
          const cancelL = s.split('\n').find(l => l.includes('button "取消"')) || s.split('\n').find(l => l.includes('button "关闭"'));
          if (cancelL) {
            await dApp.click(idOf(cancelL));
            await waitMs(500);
          }
        } catch (e) {}
      }
    }

    function solveQuestion(q, gid) {
      const clean = String(q || '').trim();
      if (!clean) return { kind: 'none' };
      // Redirect hint like 群满加2群1129973906
      const redirM = clean.match(/(?:群满|满员)[^\d]{0,8}(\d{5,12})/) || clean.match(/(?:请加|加|进)\s*\d*\s*群\s*[:：]?\s*(\d{5,12})/);
      if (redirM && redirM[1] !== String(gid)) {
        return { kind: 'redirect_group', newGid: redirM[1] };
      }
      // Answer embedded like 1+1（答案2）
      const embM = clean.match(/答案\s*[:：是为]?\s*(-?\d+(?:\.\d+)?)/);
      if (embM) return { kind: 'auto_answer', val: embM[1] };

      if (/^[\d\s×xX*+\-÷/()（）=＝?？]+$/.test(clean) && /\d/.test(clean) && /[+\-*×xX÷\/]/.test(clean)) {
        // Take part before first '=' to strip trailing '=+' glitches
        let expr = clean.split(/[=＝]/)[0].replace(/\s/g, '').replace(/[?？]/g, '')
          .replace(/×|x|X/g, '*').replace(/÷/g, '/').replace(/（/g, '(').replace(/）/g, ')');
        // Strip trailing dangling operator
        expr = expr.replace(/[+\-*/.]+$/, '');
        if (expr && /^[\d()+*/.-]+$/.test(expr)) {
          try {
            const val = Function('"use strict"; return (' + expr + ');')();
            if (typeof val === 'number' && isFinite(val)) {
              return { kind: 'auto_answer', val: Number.isInteger(val) ? String(val) : String(Math.round(val * 100) / 100) };
            }
          } catch (e) {}
        }
      }
      if (/^\d+$/.test(clean.replace(/[=＝?？\s]/g, ''))) return { kind: 'auto_answer', val: clean.replace(/[=＝?？\s]/g, '') };
      if (/群号/.test(clean) && clean.length < 20) return { kind: 'auto_answer', val: String(gid) };
      if (/密码|口令|密钥|暗号/.test(clean)) return { kind: 'password_skip' };
      if (/加群原因|加群理由|入群原因|来意|为什么加|从哪|哪里来|哪来的|何处|来源/.test(clean)) return { kind: 'verify_text' };
      return { kind: 'subjective_skip' };
    }
    function saveQueue(q) {
      const tmp = queuePath + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(q, null, 1), 'utf8');
      fs.renameSync(tmp, queuePath);
    }

    async function run(maxN = 8) {
      const qData = JSON.parse(fs.readFileSync(queuePath, 'utf8'));
      qData.sort((a, b) => {
        const pa = (a.status === 'pending' && a.priorityRetry) ? 1 : 0;
        const pb = (b.status === 'pending' && b.priorityRetry) ? 1 : 0;
        return pb - pa;
      });
      saveQueue(qData);

      const results = [];
      const nowIso = new Date().toISOString();
      const held = qData.filter(x => x.status === 'pending' && x.holdUntil && x.holdUntil > nowIso);
      if (held.length > 0 && !deps.forceBypassHold) {
        return { blockedByCooldown: true, holdUntil: held[0].holdUntil, heldCount: held.length, results: [], queueStats: qData.reduce((m,x)=>{m[x.status]=(m[x.status]||0)+1;return m;}, {}) };
      }
      await closeDlgsSafe();
      let processed = 0;

      for (const item of qData) {
        if (processed >= maxN) break;
        if (item.status !== 'pending') continue;
        item.status = 'in_progress';
        item.attempts = (item.attempts || 0) + 1;
        processed++;
        const gid = String(item.group);

        try {
          let s = await gsQ();
          let editL = s.split('\n').find(l => l.includes('edit "输入搜索关键词"'));
          if (!editL) {
            await withSearch(async app => {
              await app.getState({ screenshot: true });
              try { await app.click([450, 55]); } catch (e) {}
            });
            await waitMs(1000);
            s = await gsQ();
            editL = s.split('\n').find(l => l.includes('edit "输入搜索关键词"'));
          }
          if (!editL) {
            item.status = 'search_box_unavailable';
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          await withSearch(async app => {
            const id = idOf(editL);
            await app.click(id);
            await app.setValue(id, gid);
          });
          await waitMs(250);
          await withSearch(async app => { await app.pressKey('Return'); });
          await waitMs(2100);

          s = await gsQ();
          const tabQ = s.split('\n').find(l => l.includes('tabitem "群聊"'));
          if (tabQ) {
            await withSearch(async app => { await app.click(idOf(tabQ)); });
            await waitMs(1700);
          }

          s = await gsQ();
          const lines = s.split('\n');
          if (s.includes('暂无搜索结果') && !lines.some(l => l.includes('button "加入"'))) {
            item.status = 'group_not_searchable'; item.note = '暂无搜索结果'; item.priorityRetry = false;
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          const listIdx = lines.findIndex(l => l.includes('window "群聊列表"'));
          const scopeLines = listIdx >= 0 ? lines.slice(listIdx) : lines;
          const cardBlocks = [];
          let cur = [];
          for (const l of scopeLines) {
            if (/^\s*\d+\s+group[ ,]/.test(l) && cur.length) { cardBlocks.push(cur); cur = [l]; }
            else cur.push(l);
          }
          if (cur.length) cardBlocks.push(cur);

          const targetBlock = cardBlocks.find(b => b.some(l => l.includes(gid)) && b.some(l => l.includes('button "加入"')));
          if (!targetBlock) {
            const hasEnter = scopeLines.some(l => /button "(进入群聊|发消息)"/.test(l));
            item.status = hasEnter ? 'already_in_group' : 'no_join_btn_found';
            item.note = hasEnter ? '搜索显示已入群/进入按钮' : 'no join btn';
            item.priorityRetry = false;
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          if (targetBlock.some(l => /text "禁言中"/.test(l))) {
            item.status = 'group_muted_forbidden'; item.note = '卡片标禁言中'; item.priorityRetry = false;
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }
          const groupTitleLine = targetBlock.find(l => l.includes('text "') && !l.includes(gid)) || '';
          if (/禁广|禁言|禁发广/.test(groupTitleLine)) {
            item.status = 'banned_group_skipped'; item.note = '群名禁广:' + groupTitleLine.slice(0, 60); item.priorityRetry = false;
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          const joinL = targetBlock.find(l => l.includes('button "加入"'));
          await withSearch(async app => { await app.click(idOf(joinL)); });
          await waitMs(2100);

          const allWins = await gcu.listWindows(QQ_PATH, { emit: false });
          const dlgWins = (allWins || []).filter(w => w.title === '加好友/群');
          let targetDlg = null, dlgS = '', dlgApp = null;
          for (const dw of dlgWins) {
            const dApp = await gcu.getApp(QQ_PATH, { windowId: dw.id });
            const ds = unwrap(await dApp.getState({ screenshot: false, disableDiffing: true, emit: false }));
            if (ds.includes(gid) || ds.includes(encodeURIComponent(gid)) || dlgWins.length === 1) {
              targetDlg = dw; dlgS = ds; dlgApp = dApp;
              break;
            }
          }

          if (!targetDlg || !dlgApp) {
            item.status = 'no_dialog_after_join'; item.priorityRetry = false;
            await closeDlgsSafe();
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          let opts = null;
          try {
            const docLine = dlgS.split('\n').find(l => l.includes('groupAdder?options='));
            const rawVal = docLine ? (docLine.match(/Value: "([^"]+)"/) || [,''])[1] : '';
            const qIdx = rawVal.indexOf('options=');
            if (qIdx >= 0) opts = JSON.parse(decodeURIComponent(rawVal.slice(qIdx + 8)));
          } catch (pe) { opts = null; }

          const gi = (opts && opts.groupInfo) || {};
          const memberNum = typeof gi.memberNum === 'number' ? gi.memberNum : null;
          const maxMemberNum = typeof gi.maxMemberNum === 'number' ? gi.maxMemberNum : null;
          const groupOption = gi.groupOption;
          const rawQ = gi.groupQuestion ? String(gi.groupQuestion) : '';
          const nick = (opts && opts.nick) || gid;
          const memStr = (memberNum !== null && maxMemberNum) ? (memberNum + '/' + maxMemberNum) : '';

          if (memberNum !== null && maxMemberNum !== null && memberNum >= maxMemberNum) {
            item.status = 'group_full'; item.note = nick + ' ' + memStr + ' [hard_num]'; item.priorityRetry = false;
            await closeDlgsSafe();
            saveQueue(qData);
            results.push({ group: gid, status: item.status, mem: memStr });
            continue;
          }
          if (/禁广|禁止广告/.test(nick)) {
            item.status = 'banned_group_skipped'; item.note = nick + ' [群名禁广]'; item.priorityRetry = false;
            await closeDlgsSafe();
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }

          const dLines = dlgS.split('\n');
          const editLines = dLines.filter(l => /^\s*\d+\s+edit(?:\s|,)/.test(l));
          const sendL = dLines.find(l => l.includes('button "发送"'));

          if (rawQ) {
            const qRes = solveQuestion(rawQ, gid);
            if (qRes.kind === 'redirect_group') {
              // Add target new group to queue if not exists, inheriting merchant info
              if (!qData.some(x => String(x.group) === String(qRes.newGid))) {
                const clone = Object.assign({}, item, { group: String(qRes.newGid), status: 'pending', note: '来源群 ' + gid + ' 群主指引: ' + rawQ.slice(0, 30), attempts: 0, priorityRetry: true });
                delete clone.priorityWhy;
                qData.push(clone);
              }
              item.status = 'redirected_to_new_group';
              item.note = nick + ' ' + memStr + ' -> 换2群 ' + qRes.newGid;
              item.priorityRetry = false;
              await closeDlgsSafe();
              saveQueue(qData);
              results.push({ group: gid, status: item.status, newGid: qRes.newGid });
              continue;
            }
            if (qRes.kind === 'password_skip' || qRes.kind === 'subjective_skip') {
              item.status = qRes.kind === 'password_skip' ? 'password_required_skipped' : 'has_question_skipped';
              item.note = nick + ' ' + memStr + ' Q:' + rawQ.slice(0, 40);
              item.priorityRetry = false;
              await closeDlgsSafe();
              saveQueue(qData);
              results.push({ group: gid, status: item.status, q: rawQ.slice(0, 25) });
              continue;
            }
            if (editLines.length === 0 || !sendL) {
              item.status = 'has_question_no_edit'; item.priorityRetry = false;
              await closeDlgsSafe();
              saveQueue(qData);
              results.push({ group: gid, status: item.status });
              continue;
            }
            const fillVal = qRes.kind === 'auto_answer' ? qRes.val : '同行商户，交流货源与上下游对接';
            await dlgApp.setValue(idOf(editLines[0]), fillVal);
            await waitMs(300);
            const chkDs = unwrap(await dlgApp.getState({ screenshot: false, disableDiffing: true, emit: false }));
            if (!chkDs.includes('Value: "' + fillVal + '"')) {
              item.status = 'question_set_failed'; item.note = 'Q:' + rawQ.slice(0, 25); item.priorityRetry = false;
              await closeDlgsSafe();
              saveQueue(qData);
              results.push({ group: gid, status: item.status });
              continue;
            }
            await dlgApp.click(idOf(sendL));
            await waitMs(2300);
            const afterWins = (await gcu.listWindows(QQ_PATH, { emit: false })).filter(w => w.title === '加好友/群');
            const stillOpen = afterWins.some(w => w.id === targetDlg.id);
            if (stillOpen) {
              let postDs = '';
              try { postDs = unwrap(await dlgApp.getState({ screenshot: false, disableDiffing: true, emit: false })); } catch (e) {}
              if (postDs.includes('安全原因') || postDs.includes('受限制')) {
                item.status = 'group_security_restricted';
                item.note = nick + ' ' + memStr + ' 该群因安全原因受限制';
                item.priorityRetry = false;
                await closeDlgsSafe();
                saveQueue(qData);
                results.push({ group: gid, status: item.status });
                continue;
              }
              if (postDs.includes('频繁') || postDs.includes('稍后')) {
                item.status = 'rate_limited_pause';
                item.note = nick + ' 触发限流提示，暂停本批';
                item.priorityRetry = false;
                saveQueue(qData);
                await closeDlgsSafe();
                results.push({ group: gid, status: item.status });
                const stEarly = {}; qData.forEach(x => { stEarly[x.status] = (stEarly[x.status] || 0) + 1; });
                return { results, queueStats: stEarly, stoppedByRateLimit: true };
              }
            }
            item.status = stillOpen ? 'send_unconfirmed_closed' : 'join_applied_ok';
            item.note = nick + ' ' + memStr + ' [Q:' + rawQ.slice(0, 18) + '->' + fillVal.slice(0, 10) + ']';
            item.priorityRetry = false;
            if (stillOpen) await closeDlgsSafe();
            saveQueue(qData);
            results.push({ group: gid, status: item.status, autoQ: rawQ.slice(0, 20), ans: fillVal.slice(0, 12) });
            continue;
          }
          if (editLines.length > 0) {
            await dlgApp.setValue(idOf(editLines[0]), '同行商户，交流货源与上下游对接');
            await waitMs(300);
            const chkDs = unwrap(await dlgApp.getState({ screenshot: false, disableDiffing: true, emit: false }));
            item.textSet = chkDs.includes('同行商户，交流货源与上下游对接');
          } else {
            item.textSet = 'no_edit_mode';
          }
          if (!sendL) {
            item.status = 'no_send_btn'; item.priorityRetry = false;
            await closeDlgsSafe();
            saveQueue(qData);
            results.push({ group: gid, status: item.status });
            continue;
          }
          await dlgApp.click(idOf(sendL));
          await waitMs(2300);
          const afterWins = (await gcu.listWindows(QQ_PATH, { emit: false })).filter(w => w.title === '加好友/群');
          const stillOpen = afterWins.some(w => w.id === targetDlg.id);
          if (stillOpen) {
            let postDs = '';
            try { postDs = unwrap(await dlgApp.getState({ screenshot: false, disableDiffing: true, emit: false })); } catch (e) {}
            if (postDs.includes('安全原因') || postDs.includes('受限制')) {
              item.status = 'group_security_restricted';
              item.note = nick + ' ' + memStr + ' 安全原因受限';
              item.priorityRetry = false;
              await closeDlgsSafe();
              saveQueue(qData);
              results.push({ group: gid, status: item.status });
              continue;
            }
            if (postDs.includes('频繁') || postDs.includes('稍后')) {
              item.status = 'rate_limited_pause';
              item.note = nick + ' 触发限流提示，暂停本批';
              item.priorityRetry = false;
              saveQueue(qData);
              await closeDlgsSafe();
              results.push({ group: gid, status: item.status });
              const stEarly2 = {}; qData.forEach(x => { stEarly2[x.status] = (stEarly2[x.status] || 0) + 1; });
              return { results, queueStats: stEarly2, stoppedByRateLimit: true };
            }
          }
          item.status = stillOpen ? 'send_unconfirmed_closed' : 'join_applied_ok';
          item.note = nick + ' ' + memStr + ' opt=' + groupOption + ' textSet=' + item.textSet;
          item.priorityRetry = false;
          if (stillOpen) await closeDlgsSafe();
          saveQueue(qData);
          results.push({ group: gid, status: item.status, textSet: item.textSet });

        } catch (e) {
          item.status = 'error_skipped';
          item.note = String((e && e.message) || e).slice(0, 120);
          item.priorityRetry = false;
          saveQueue(qData);
          results.push({ group: gid, status: item.status, err: item.note });
          await closeDlgsSafe().catch(() => {});
        }
      }

      const finalQ = JSON.parse(fs.readFileSync(queuePath, 'utf8'));
      const st = {};
      finalQ.forEach(x => { st[x.status] = (st[x.status] || 0) + 1; });
      return { results, queueStats: st };
    }

    async function checkJoinStatus(gid) {
      let s = await gsQ();
      let editL = s.split('\n').find(l => l.includes('edit "输入搜索关键词"'));
      if (!editL) return { gid, err: 'no_edit' };
      await withSearch(async app => { await app.setValue(idOf(editL), String(gid)); });
      await waitMs(250);
      await withSearch(async app => { await app.pressKey('Return'); });
      await waitMs(2000);
      s = await gsQ();
      const tabQ = s.split('\n').find(l => l.includes('tabitem "群聊"'));
      if (tabQ) {
        await withSearch(async app => { await app.click(idOf(tabQ)); });
        await waitMs(1600);
      }
      s = await gsQ();
      const lines = s.split('\n');
      const listIdx = lines.findIndex(l => l.includes('window "群聊列表"'));
      const scopeLines = listIdx >= 0 ? lines.slice(listIdx) : lines;
      const hasJoin = scopeLines.some(l => l.includes('button "加入"'));
      const enterBtns = scopeLines.filter(l => /button "(进入群聊|发消息)"/.test(l)).map(l => l.trim().slice(0, 80));
      const statusTxt = scopeLines.filter(l => /text "(已加入|申请中|禁言中)"/.test(l)).map(l => l.trim());
      return { gid, hasJoinBtn: hasJoin, enterBtns, statusTxt };
    }

    async function requeueItems(gidArr) {
      const q = JSON.parse(fs.readFileSync(queuePath, 'utf8'));
      let cnt = 0;
      for (const it of q) {
        if (gidArr.map(String).includes(String(it.group))) {
          it.status = 'pending'; it.priorityRetry = true; cnt++;
        }
      }
      saveQueue(q);
      return cnt;
    }

    return { run, checkJoinStatus, requeueItems, closeDlgsSafe };
  }
};