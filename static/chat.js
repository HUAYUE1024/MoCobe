/**
 * MoCobe Chat - Production-grade streaming chat with bulletproof state persistence.
 *
 * Pending-state architecture:
 *   When the user sends a message, we write a "pending" record to localStorage
 *   containing everything needed to restore the UI after a page reload:
 *     - conversation id, user content, agent, model, timestamp
 *   On page load / session switch we check for a matching pending record.
 *   If found AND the DB has no assistant reply yet, we:
 *     1. Re-render the user message
 *     2. Insert the loading bubble
 *     3. Start a robust polling loop (up to 5 min) until the assistant reply appears
 *   When the response completes (or errors out), we clear the pending record.
 */
(function() {
    var $ = function(s) { return document.querySelector(s); };
    var $$ = function(s) { return Array.from(document.querySelectorAll(s)); };
    var S = { sessions: [], curId: null, busy: false, imgs: [], vids: [], auds: [], files: [], steps: [] };

    // ====================================================================
    //  PERSISTENCE — session id + pending request state
    // ====================================================================
    function saveId() {
        try { if (S.curId) localStorage.setItem('na_sid', S.curId); } catch(e) {}
    }
    function loadId() {
        try { return localStorage.getItem('na_sid'); } catch(e) { return null; }
    }
    function clearId() {
        try { localStorage.removeItem('na_sid'); } catch(e) {}
    }

    // --- Pending state helpers ---
    var PEND_KEY = 'na_pending_v2';

    function savePending(data) {
        try { localStorage.setItem(PEND_KEY, JSON.stringify(data)); } catch(e) {}
    }
    function loadPending() {
        try {
            var raw = localStorage.getItem(PEND_KEY);
            return raw ? JSON.parse(raw) : null;
        } catch(e) { return null; }
    }
    function clearPending() {
        try { localStorage.removeItem(PEND_KEY); } catch(e) {}
    }

    /** Check whether a pending record matches the given conversation id. */
    function getPendingFor(convId) {
        var p = loadPending();
        if (p && p.conv_id === convId) return p;
        return null;
    }

    // ====================================================================
    //  HELPERS
    // ====================================================================
    function esc(t) { return NA.esc(t); }
    function md(t) { return NA.md(t); }
    function scroll() { requestAnimationFrame(function() { var w = $('#mw'); if (w) w.scrollTop = w.scrollHeight; }); }
    function setStatus(t, txt) {
        var d = $('#dot'), s = $('#status');
        if (d) d.className = t === 'busy' ? 'dot-s busy' : 'dot-s';
        if (s) s.textContent = txt;
    }
    function setBusy(v) {
        S.busy = v;
        $('#btn-send').disabled = v;
        $('#btn-send').style.display = v ? 'none' : '';
        $('#btn-stop').style.display = v ? '' : 'none';
        setStatus(v ? 'busy' : 'ok', v ? '思考中...' : '就绪');
    }
    function hideWelcome() { var w = $('#welcome'); if (w) w.style.display = 'none'; }

    function showWelcome() {
        $('#msgs').innerHTML = '<div class="welcome" id="welcome">' +
            '<div class="welcome-logo"><img src="/static/img/logo.png" alt="MoCobe" onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'flex\'"><div class="welcome-logo-fallback" style="display:none"><span>M</span></div></div>' +
            '<div class="welcome-chips">' +
            '<div class="wc" data-a="code"><div class="wi"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg></div><div class="wl">代码开发</div><div class="wd">编写、调试、执行代码</div></div>' +
            '<div class="wc" data-a="search"><div class="wi"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/></svg></div><div class="wl">信息搜索</div><div class="wd">搜索网页、获取资讯</div></div>' +
            '<div class="wc" data-a="analysis"><div class="wi"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg></div><div class="wl">数据分析</div><div class="wd">分析数据、生成报告</div></div>' +
            '<div class="wc" data-a="creative"><div class="wi"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.828 2.828 0 114 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg></div><div class="wl">创意写作</div><div class="wd">撰写文章、创意内容</div></div>' +
            '</div></div>';
        bindWelcome();
    }
    function bindWelcome() {
        $$('.wc').forEach(function(c) {
            c.addEventListener('click', function() {
                NA.setDropdownValue('dd-agent', c.dataset.a);
                $('#msg-input').focus();
            });
        });
    }

    // ====================================================================
    //  SESSIONS
    // ====================================================================
    function loadSessions() {
        return NA.api('/api/chat/sessions').then(function(d) {
            S.sessions = d.sessions || [];
            renderSessions();
            return S.sessions;
        }).catch(function() { return []; });
    }

    function renderSessions() {
        var q = ($('#s-search') ? $('#s-search').value : '').toLowerCase();
        var list = S.sessions.filter(function(s) { return !q || (s.title || '').toLowerCase().indexOf(q) >= 0; });
        var el = $('#sessions'); if (!el) return;
        el.innerHTML = list.map(function(s) {
            // Indicate pending state in sidebar
            var pend = getPendingFor(s.id);
            var statusDot = pend ? '<span class="si-pend" title="AI正在回复">&#9679;</span>' : '';
            return '<div class="si ' + (s.id === S.curId ? 'on' : '') + '" data-id="' + s.id + '">' +
                '<span class="si-t">' + esc(s.title || '新对话') + '</span>' +
                statusDot +
                '<span class="si-tm">' + NA.fmtTime(s.updated_at) + '</span>' +
                '<button class="si-d" data-id="' + s.id + '">&times;</button></div>';
        }).join('');
        $$('.si', el).forEach(function(i) {
            i.addEventListener('click', function(e) {
                if (!e.target.closest('.si-d')) openSession(i.dataset.id);
            });
        });
        $$('.si-d', el).forEach(function(b) {
            b.addEventListener('click', function(e) {
                e.stopPropagation();
                var sid = b.dataset.id;
                NA.api('/api/chat/session/' + sid, { method: 'DELETE' }).then(function() {
                    // Clear pending if deleting the pending session
                    var p = loadPending();
                    if (p && p.conv_id === sid) clearPending();
                    if (S.curId === sid) {
                        S.curId = null; clearId();
                        showWelcome();
                        $('#chat-title').textContent = '新对话';
                        loadWs();
                    }
                    loadSessions();
                });
            });
        });
    }

    function openSession(id) {
        if (!id) return;
        S.curId = id; saveId(); renderSessions();
        loadSessionMessages(id);
    }

    // ====================================================================
    //  LOAD SESSION MESSAGES — with pending-state recovery
    // ====================================================================
    function loadSessionMessages(id, retryCount) {
        retryCount = retryCount || 0;
        NA.api('/api/chat/history/' + id).then(function(d) {
            $('#chat-title').textContent = d.title || '对话';
            if (d.agent_name) NA.setDropdownValue('dd-agent', d.agent_name);
            var el = $('#msgs'); el.innerHTML = '';
            var msgs = (d.messages || []).filter(function(m) { return m.role !== 'system'; });

            // --- Check if there's a pending request for this conversation ---
            var pend = getPendingFor(id);

            if (msgs.length === 0 && pend) {
                // CASE 1: DB has nothing yet, but we have a pending record
                // → Restore user message + loading bubble, start polling
                restorePendingUI(el, pend, id);
            } else if (msgs.length === 1 && msgs[0].role === 'user' && pend) {
                // CASE 2: DB has user message but no assistant reply
                // → Render user message, add loading bubble, start polling
                msgs.forEach(function(m) { addMsg(m.role, m.content, m.tool_calls); });
                addStreamFromPending(pend);
                startPendingPoll(id, pend);
            } else if (msgs.length === 1 && msgs[0].role === 'user' && !pend) {
                // CASE 3: DB has user msg, no assistant, no pending record
                // → The response is still generating (backend thread running)
                //   but we lost the pending state (e.g., different browser tab)
                msgs.forEach(function(m) { addMsg(m.role, m.content, m.tool_calls); });
                addStream();
                setBusy(true);
                setStatus('busy', '等待响应...');
                startPendingPoll(id, { conv_id: id, content: msgs[0].content, ts: Date.now() });
            } else if (msgs.length > 0) {
                // CASE 4: Normal — render all messages, clear stale pending
                msgs.forEach(function(m) { addMsg(m.role, m.content, m.tool_calls); });
                clearPendingIfMatch(id);
                setBusy(false);
            } else {
                // CASE 5: Empty conversation, no pending
                setBusy(false);
            }
            scroll(); loadWs();
            $$('.m-bubble', el).forEach(function(b) { NA.renderMath(b); });
        }).catch(function(e) {
            if (retryCount < 3) {
                setTimeout(function() { loadSessionMessages(id, retryCount + 1); }, 1000);
            } else {
                clearId(); showWelcome(); loadWs();
            }
        });
    }

    /**
     * Restore full UI from a pending record after page reload.
     * Shows user message + loading bubble + polling.
     */
    function restorePendingUI(el, pend, convId) {
        // Restore user message
        if (pend.content) {
            addMsg('user', pend.content, null, pend.attachments || null);
        }
        // Add loading stream bubble
        addStreamFromPending(pend);
        // Start robust polling
        startPendingPoll(convId, pend);
    }

    /**
     * Insert the assistant loading bubble, possibly with elapsed-time hint.
     */
    function addStreamFromPending(pend) {
        hideWelcome();
        var div = document.createElement('div');
        div.className = 'm assistant'; div.id = 'strm';

        // Calculate elapsed time since the request was sent
        var elapsed = '';
        if (pend.ts) {
            var secs = Math.floor((Date.now() - pend.ts) / 1000);
            if (secs > 5) {
                elapsed = '<div class="pend-elapsed">已等待 ' + formatElapsed(secs) + '</div>';
            }
        }

        div.innerHTML = '<div class="m-av">A</div><div class="m-body">' +
            '<div class="m-sender">智能体</div>' +
            '<div class="m-bubble"><div class="typing"><span></span><span></span><span></span></div>' +
            elapsed + '</div></div>';
        $('#msgs').appendChild(div);
        setBusy(true);
        scroll();
    }

    function formatElapsed(secs) {
        if (secs < 60) return secs + '秒';
        if (secs < 3600) return Math.floor(secs / 60) + '分' + (secs % 60) + '秒';
        return Math.floor(secs / 3600) + '时' + Math.floor((secs % 3600) / 60) + '分';
    }

    // ====================================================================
    //  ROBUST POLLING — up to 5 minutes with backoff
    // ====================================================================
    var _pollTimers = {};  // Track active poll timers by convId

    function startPendingPoll(convId, pend) {
        // Cancel any existing poll for this conversation
        stopPendingPoll(convId);

        setBusy(true);
        setStatus('busy', 'AI 正在回复...');

        var startTime = pend.ts || Date.now();
        var maxDuration = 5 * 60 * 1000; // 5 minutes max
        var attempt = 0;

        function doPoll() {
            // Safety checks
            if (S.curId !== convId) { stopPendingPoll(convId); return; }
            if (Date.now() - startTime > maxDuration) {
                // Timed out — show error, clear pending
                var strm = document.getElementById('strm');
                if (strm) {
                    strm.querySelector('.m-bubble').innerHTML =
                        '<div style="color:var(--err);font-size:13px">AI 回复超时（已等待5分钟）。请刷新或重新发送。</div>';
                    strm.removeAttribute('id');
                }
                setBusy(false);
                clearPending();
                return;
            }

            attempt++;
            // Adaptive interval: fast at first, then slower
            var interval = attempt <= 5 ? 1500 : attempt <= 15 ? 2500 : 4000;

            _pollTimers[convId] = setTimeout(function() {
                NA.api('/api/chat/history/' + convId).then(function(d) {
                    var msgs = (d.messages || []).filter(function(m) { return m.role !== 'system'; });
                    // Check if assistant reply exists
                    var hasAssistant = msgs.some(function(m) { return m.role === 'assistant'; });

                    if (hasAssistant) {
                        // SUCCESS — assistant reply found!
                        clearPendingIfMatch(convId);
                        var el = $('#msgs'); el.innerHTML = '';
                        msgs.forEach(function(m) { addMsg(m.role, m.content, m.tool_calls); });
                        scroll(); loadWs(); loadSessions();
                        setBusy(false);
                        $$('.m-bubble', el).forEach(function(b) { NA.renderMath(b); });
                        return; // Stop polling
                    }

                    // Update elapsed time display
                    var strm = document.getElementById('strm');
                    if (strm) {
                        var secs = Math.floor((Date.now() - startTime) / 1000);
                        var elapsedEl = strm.querySelector('.pend-elapsed');
                        if (elapsedEl) {
                            elapsedEl.textContent = '已等待 ' + formatElapsed(secs);
                        } else if (secs > 5) {
                            var bubble = strm.querySelector('.m-bubble');
                            if (bubble) {
                                var div = document.createElement('div');
                                div.className = 'pend-elapsed';
                                div.textContent = '已等待 ' + formatElapsed(secs);
                                bubble.appendChild(div);
                            }
                        }
                        // Update status bar with elapsed
                        setStatus('busy', 'AI 正在回复... ' + formatElapsed(secs));
                    }

                    // Not done yet — keep polling
                    doPoll();
                }).catch(function() {
                    // Network error — retry
                    doPoll();
                });
            }, interval);
        }

        doPoll();
    }

    function stopPendingPoll(convId) {
        if (_pollTimers[convId]) {
            clearTimeout(_pollTimers[convId]);
            delete _pollTimers[convId];
        }
    }

    function clearPendingIfMatch(convId) {
        var p = loadPending();
        if (p && p.conv_id === convId) clearPending();
    }

    // ====================================================================
    //  NEW CHAT
    // ====================================================================
    function newChat() {
        S.curId = null; S.imgs = []; S.vids = []; S.auds = []; S.files = []; S.steps = [];
        clearId(); clearPending();
        $('#chat-title').textContent = '新对话';
        NA.setDropdownValue('dd-agent', '');
        showWelcome(); renderSessions(); loadWs();
        $('#msg-input').focus();
    }

    // ====================================================================
    //  MESSAGES
    // ====================================================================
    function addMsg(role, content, tc, files) {
        hideWelcome();
        var div = document.createElement('div');
        div.className = 'm ' + role;
        var av = role === 'user' ? 'U' : 'A';
        var sender = role === 'user' ? '你' : '智能体';

        var toolHtml = '';
        if (tc && tc.length) toolHtml = tc.map(function(t) {
            return '<span class="chip chip-tool">' + esc(t.function ? t.function.name : 'tool') + '</span>';
        }).join('');

        var fileHtml = '';
        if (files && files.length) {
            fileHtml = '<div class="m-files">' + files.map(function(f) {
                if (f.type === 'image' && f.data) {
                    return '<div class="m-file-img"><img src="data:image/jpeg;base64,' + f.data + '" alt="' + esc(f.name) + '"></div>';
                }
                return '<div class="m-file"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/></svg><span class="m-file-name">' + esc(f.name) + '</span><span class="m-file-size">' + (f.size || '') + '</span></div>';
            }).join('') + '</div>';
        }

        var body = role === 'assistant' ? md(content) : esc(content).replace(/\n/g, '<br>');
        var actionBtns = '';
        if (role === 'assistant') {
            actionBtns = '<div class="m-actions">' +
                '<button class="m-retry" title="重新生成此回复"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 4v6h-6"/><path d="M1 20v-6h6"/><path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0020.49 15"/></svg> 重试</button>' +
                '<button class="m-branch" title="从此处分支对话" data-idx="' + (S._msgIdx || 0) + '"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 3v12"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 01-9 9"/></svg></button>' +
                '</div>';
        }
        div.innerHTML = '<div class="m-av">' + av + '</div><div class="m-body"><div class="m-sender">' + sender + '</div>' +
            toolHtml + fileHtml + '<div class="m-bubble">' + body + '</div>' + actionBtns + '</div>';
        S._msgIdx = (S._msgIdx || 0) + 1;
        $('#msgs').appendChild(div);
        NA.renderMath(div);
        scroll();
        return div;
    }

    function addStream() {
        hideWelcome();
        var div = document.createElement('div');
        div.className = 'm assistant'; div.id = 'strm';
        div.innerHTML = '<div class="m-av">A</div><div class="m-body"><div class="m-sender">智能体</div>' +
            '<div class="m-bubble"><div class="typing"><span></span><span></span><span></span></div></div></div>';
        $('#msgs').appendChild(div); scroll();
    }

    var _mathTimer = null;
    function updateStream(t) {
        var e = document.getElementById('strm'); if (!e) return;
        var b = e.querySelector('.m-bubble');
        b.innerHTML = linkify(md(t));
        clearTimeout(_mathTimer);
        _mathTimer = setTimeout(function() { NA.renderMath(b); }, 300);
        scroll();
    }

    function linkify(html) {
        // Split by code blocks to avoid linkifying inside them
        var parts = html.split(/(<div class="code-block">[\s\S]*?<\/div>|<code[^>]*>[\s\S]*?<\/code>|<pre[^>]*>[\s\S]*?<\/pre>)/g);
        for (var i = 0; i < parts.length; i++) {
            if (i % 2 === 0) {
                parts[i] = parts[i].replace(/\b([a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*\.(?:py|js|ts|html|css|json|yaml|yml|md|txt|csv|xml|sh|sql|go|rs|java|c|cpp|h|toml|cfg|ini|log|docx|xlsx|pdf|png|jpg))\b/g, function(match) {
                    return '<a href="/pages/workspace.html?open=' + encodeURIComponent(match) + '" class="file-link">' + match + '</a>';
                });
            }
        }
        return parts.join('');
    }

    function addChip(cls, t) {
        var e = document.getElementById('strm'); if (!e) return;
        var b = e.querySelector('.m-body');
        var c = document.createElement('span'); c.className = 'chip ' + cls; c.textContent = t;
        b.insertBefore(c, b.querySelector('.m-bubble'));
    }
    function endStream() { var e = document.getElementById('strm'); if (e) e.removeAttribute('id'); }

    // ====================================================================
    //  REASONING PANEL
    // ====================================================================
    function openReason() {
        var p = $('#rp');
        if (p && p.classList.contains('shut')) p.classList.remove('shut');
        renderReason();
    }

    function renderReason() {
        var body = $('#rp-body'); if (!body) return;
        var html = '', n = 0;
        var toolCount = 0, toolSuccess = 0, toolFail = 0, thinkCount = 0;
        S.steps.forEach(function(s) {
            n++;
            if (s.type === 'routing') {
                html += '<div class="rs rt"><div class="rs-h"><span class="rs-n">' + n + '</span><span class="rs-t">路由</span><span class="badge badge-a">' + esc(s.agent) + '</span></div><div class="rs-b"><span class="rs-agent">' + esc(s.agent) + '</span> 处理此任务</div></div>';
            } else if (s.type === 'think') {
                thinkCount++;
                var thinkLabel = '思考', thinkCls = 'th', content = s.content || '';
                if (content.indexOf('执行计划') >= 0 || content.indexOf('需求:') === 0) { thinkLabel = '执行计划'; thinkCls = 'pl'; }
                else if (content.indexOf('[自我反思]') >= 0 || content.indexOf('[自反思]') >= 0) { thinkLabel = '自我反思'; thinkCls = 'rf'; }
                else if (content.indexOf('[策略调整]') >= 0) { thinkLabel = '策略调整'; thinkCls = 'sa'; }
                else if (content.indexOf('[任务完成总结]') >= 0 || content.indexOf('[任务总结]') >= 0) { thinkLabel = '任务总结'; thinkCls = 'sm'; }
                else if (content.indexOf('准备执行') >= 0) { thinkLabel = '工具准备'; thinkCls = 'tp'; }
                else if (content.indexOf('步骤') >= 0 && content.indexOf('->') >= 0) { thinkLabel = '执行步骤'; thinkCls = 'st'; }
                html += '<div class="rs ' + thinkCls + '"><div class="rs-h"><span class="rs-n">' + n + '</span><span class="rs-t">' + thinkLabel + '</span></div><div class="rs-b">' + md(content) + '</div></div>';
            } else if (s.type === 'tool_call') {
                toolCount++;
                var nm = s.name || '';
                var titles = { ws_list: '浏览工作区', ws_read: '读取文件', ws_write: '写入文件', ws_delete: '删除文件', ws_mkdir: '创建目录', code_executor: '执行代码', web_search: '搜索网络', web_fetch: '获取网页', shell: '执行命令' };
                var title = titles[nm] || nm;
                var args = s.args || {};
                var ah = '';
                for (var k in args) { if (!args.hasOwnProperty(k)) continue; var v = args[k]; var vs = typeof v === 'object' ? JSON.stringify(v, null, 2) : String(v); ah += '<div style="margin:2px 0"><span style="font-weight:600;font-size:11px">' + esc(k) + ':</span> ' + (vs.length > 80 ? '<div class="rs-code"><code>' + esc(vs) + '</code></div>' : '<span style="font-family:var(--fm);font-size:11px;background:var(--bg-s);padding:1px 5px;border-radius:3px">' + esc(vs) + '</span>') + '</div>'; }
                html += '<div class="rs tc"><div class="rs-h"><span class="rs-n">' + n + '</span><span class="rs-t">' + esc(title) + '</span><span class="badge badge-a">' + esc(nm) + '</span></div><div class="rs-b">' + ah + '</div></div>';
            } else if (s.type === 'tool_result') {
                var r = s.result; var rh = '';
                if (typeof r === 'object' && r) {
                    if (r.success && r.path) { rh = '<div class="rs-ok">执行成功</div><div style="display:flex;gap:4px;align-items:center;margin-top:4px"><div class="rs-file" data-path="' + esc(r.path) + '"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>' + esc(r.path) + (r.size ? ' (' + r.size + ')' : '') + '</div><div class="rs-file rs-dl" data-path="' + esc(r.path) + '" style="background:var(--accent-bg);color:var(--accent);border-color:var(--accent-border)"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>下载</div></div>'; }
                    else if (r.items) { rh = '<div class="rs-ok">' + (r.count || r.items.length) + ' 个项目</div><div class="rs-dir">'; r.items.slice(0, 10).forEach(function(f) { rh += '<div class="rs-di ' + (f.is_dir ? 'is-d' : '') + '"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">' + (f.is_dir ? '<path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z"/>' : '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/>') + '</svg><span>' + esc(f.name) + '</span><span class="rs-ds">' + (f.size || '') + '</span></div>'; }); rh += '</div>'; }
                    else if (r.stdout !== undefined) { rh = (r.success ? '<div class="rs-ok">执行成功</div>' : '<div class="rs-err">' + esc((r.stderr || '').slice(0, 200)) + '</div>'); if (r.stdout && r.stdout.trim()) rh += '<div class="rs-out">' + esc(r.stdout.slice(0, 300)) + '</div>'; }
                    else if (r.content !== undefined) { rh = '<div class="rs-ok">' + esc(r.path || '') + ' (' + (r.lines || 0) + ' 行)</div><div class="rs-out">' + esc(r.content.slice(0, 300)) + '</div>'; }
                    else if (r.success) { rh = '<div class="rs-ok">执行成功</div>'; }
                    else { var rs = ''; try { rs = JSON.stringify(r, null, 2); } catch(e) { rs = String(r); } rh = '<div class="rs-out">' + esc(rs.slice(0, 200)) + '</div>'; }
                } else { rh = '<div class="rs-out">' + esc(String(r || '').slice(0, 200)) + '</div>'; }
                html += '<div class="rs tr"><div class="rs-h"><span class="rs-n">' + n + '</span><span class="rs-t">结果</span></div><div class="rs-b">' + rh + '</div></div>';
                if (typeof s.result === 'object' && s.result) {
                    if (s.result.success) toolSuccess++; else toolFail++;
                }
            } else if (s.type === 'error') {
                html += '<div class="rs er"><div class="rs-h"><span class="rs-n">' + n + '</span><span class="rs-t">错误</span><span class="badge badge-err">失败</span></div><div class="rs-b"><div class="rs-err">' + esc(s.content || s.error || '') + '</div></div></div>';
            }
        });
        if (S.steps.length > 0) {
            var hasAnswer = false;
            for (var i = 0; i < S.steps.length; i++) { if (S.steps[i].type === 'answer') { hasAnswer = true; break; } }
            if (!S.busy || hasAnswer) {
                html += '<div class="rs sm"><div class="rs-h"><span class="rs-n" style="font-size:9px">&#8721;</span><span class="rs-t">执行统计</span></div><div class="rs-b">';
                html += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:4px;font-size:11px">';
                html += '<div>工具调用: <strong>' + toolCount + '</strong></div>';
                html += '<div>思考步骤: <strong>' + thinkCount + '</strong></div>';
                if (toolCount > 0) {
                    html += '<div style="color:var(--ok)">成功: <strong>' + toolSuccess + '</strong></div>';
                    if (toolFail > 0) html += '<div style="color:var(--err)">失败: <strong>' + toolFail + '</strong></div>';
                    else html += '<div>失败: <strong>0</strong></div>';
                }
                html += '</div></div></div>';
            }
        }
        body.innerHTML = html;
        NA.renderMath(body);
        $$('.rs-file', body).forEach(function(el) { el.addEventListener('click', function() { previewFile(el.dataset.path); }); });
        $$('.rs-dl', body).forEach(function(el) {
            el.addEventListener('click', function() {
                var cid = S.curId || '';
                var url = '/api/workspace/download?path=' + encodeURIComponent(el.dataset.path) + '&conv_id=' + encodeURIComponent(cid);
                var a = document.createElement('a'); a.href = url;
                a.download = el.dataset.path.split('/').pop();
                document.body.appendChild(a); a.click(); document.body.removeChild(a);
            });
        });
    }

    // ====================================================================
    //  SEND MESSAGE
    // ====================================================================
    function send() {
        var input = $('#msg-input');
        var content = input.value.trim();
        var hasMedia = S.imgs.length || S.vids.length || S.auds.length || S.files.length;
        if (!content && !hasMedia) return;
        if (S.busy) return;

        // Collect attachments for display
        var attachments = [];
        S.imgs.forEach(function(img) { attachments.push({ name: '图片', type: 'image', data: img }); });
        S.files.forEach(function(f) {
            if (!f.type.match(/^(image|video|audio)\//)) {
                attachments.push({ name: f.name, type: 'file', size: f.sizeStr });
            }
        });

        addMsg('user', content, null, attachments.length ? attachments : null);
        input.value = ''; input.style.height = 'auto';
        setBusy(true); addStream();
        var full = ''; S.steps = [];

        var body = {
            content: content,
            conversation_id: S.curId,
            agent: $('#sel-agent').value || undefined,
            model: $('#sel-model').value || undefined,
            auto_route: !$('#sel-agent').value,
            images: S.imgs.length ? S.imgs.slice() : undefined,
            videos: S.vids.length ? S.vids.slice() : undefined,
            audios: S.auds.length ? S.auds.slice() : undefined,
        };

        // ---- PERSIST PENDING STATE IMMEDIATELY ----
        // This must happen BEFORE the fetch, so even if the page
        // unloads right after, we can recover.
        var pendingData = {
            conv_id: S.curId || null,
            content: content,
            attachments: attachments.length ? attachments.map(function(a) {
                // Strip base64 image data to save localStorage space
                if (a.type === 'image') return { name: '图片', type: 'image' };
                return a;
            }) : null,
            agent: $('#sel-agent').value || '',
            ts: Date.now(),
        };
        savePending(pendingData);

        S.imgs = []; S.vids = []; S.auds = []; S.files = [];
        renderMedia();
        if (S.curId) saveId();

        var ctrl = new AbortController();
        var timeout = setTimeout(function() { ctrl.abort(); }, 180000);

        fetch('/api/chat/send', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            signal: ctrl.signal
        })
        .then(function(resp) {
            if (!resp.ok) return resp.json().catch(function() {
                return { error: '请求失败' };
            }).then(function(d) {
                updateStream(d.error || '请求失败');
                endStream();
                clearPending();
                return null;
            });
            return resp;
        }).then(function(resp) {
            if (!resp) return;
            var reader = resp.body.getReader(), dec = new TextDecoder(), buf = '';
            function pump() {
                return reader.read().then(function(r) {
                    if (r.done) { finalize(); return; }
                    buf += dec.decode(r.value, { stream: true });
                    var lines = buf.split('\n'); buf = lines.pop() || '';
                    var ev = '';
                    for (var i = 0; i < lines.length; i++) {
                        var l = lines[i];
                        if (l.indexOf('event: ') === 0) ev = l.slice(7).trim();
                        else if (l.indexOf('data: ') === 0) {
                            try {
                                var d = JSON.parse(l.slice(6));
                                if (ev === 'conversation') {
                                    S.curId = d.id;
                                    // Update pending with actual conv_id
                                    var p = loadPending();
                                    if (p) { p.conv_id = d.id; savePending(p); }
                                    saveId();
                                    $('#chat-title').textContent = d.title || '对话';
                                }
                                else if (ev === 'routing') { S.steps.push({ type: 'routing', agent: d.agent }); addChip('chip-route', d.agent); openReason(); renderReason(); }
                                else if (ev === 'content') {
                                    var chunk = d.content || '';
                                    // Detect [ASK:question|opt1|opt2] pattern in content
                                    var askMatch = chunk.match(/\[ASK:([^\]]+)\]/);
                                    if (askMatch) {
                                        var parts = askMatch[1].split('|');
                                        var question = parts[0] || '';
                                        var options = parts.slice(1).filter(Boolean);
                                        // Remove the [ASK:...] from displayed content
                                        chunk = chunk.replace(/\[ASK:[^\]]+\]/g, '');
                                        // Render as interactive question
                                        var strm = document.getElementById('strm');
                                        if (strm && question) {
                                            var bubble = strm.querySelector('.m-bubble');
                                            var qHtml = '<div class="m-question"><div class="m-question-text">' + esc(question) + '</div>';
                                            if (options.length) {
                                                qHtml += '<div class="m-question-options">';
                                                options.forEach(function(opt) {
                                                    qHtml += '<button class="m-qopt" data-conv="' + esc(S.curId) + '" data-answer="' + esc(opt.trim()) + '">' + esc(opt.trim()) + '</button>';
                                                });
                                                qHtml += '</div>';
                                            }
                                            qHtml += '</div>';
                                            var tempDiv = document.createElement('div');
                                            tempDiv.innerHTML = qHtml;
                                            while (tempDiv.firstChild) bubble.appendChild(tempDiv.firstChild);
                                            // Bind clicks
                                            $$('.m-qopt:not([data-bound])', bubble).forEach(function(btn) {
                                                btn.setAttribute('data-bound', '1');
                                                btn.addEventListener('click', function() {
                                                    btn.classList.add('selected');
                                                    $$('.m-qopt', btn.closest('.m-question')).forEach(function(b) { if(b!==btn) { b.style.opacity='0.4'; b.style.pointerEvents='none'; } });
                                                    var ansDiv = document.createElement('div');
                                                    ansDiv.className = 'm-qanswer';
                                                    ansDiv.textContent = '已选择: ' + btn.dataset.answer;
                                                    btn.closest('.m-question').appendChild(ansDiv);
                                                    NA.api('/api/chat/answer/' + btn.dataset.conv, {method:'POST', body:{answer:btn.dataset.answer}});
                                                });
                                            });
                                        }
                                    }
                                    full += chunk;
                                    updateStream(full);
                                }
                                else if (ev === 'tool_call') { S.steps.push({ type: 'tool_call', name: d.name, args: d.args }); addChip('chip-tool', d.name); setStatus('busy', d.name + '...'); openReason(); renderReason(); }
                                else if (ev === 'tool_result') { S.steps.push({ type: 'tool_result', name: d.name, result: d.result }); setStatus('busy', '思考中...'); renderReason(); if (d.name && d.name.indexOf('ws_') >= 0) loadWs(); }
                                else if (ev === 'thinking') { S.steps.push({ type: 'think', content: d.content }); renderReason(); }
                                else if (ev === 'progress') {
                                    var pct = d.percent || 0;
                                    var eta = d.eta || '...';
                                    setStatus('busy', 'Processing... ' + pct + '% (~' + eta + ')');
                                }
                                else if (ev === 'question') {
                                    // Agent asking user a question with options
                                    var strm = document.getElementById('strm');
                                    if (strm) {
                                        var bubble = strm.querySelector('.m-bubble');
                                        var qHtml = '<div class="m-question"><div class="m-question-text">' + esc(d.question || '') + '</div>';
                                        if (d.options && d.options.length) {
                                            qHtml += '<div class="m-question-options">';
                                            d.options.forEach(function(opt, i) {
                                                qHtml += '<button class="m-qopt" data-conv="' + esc(S.curId) + '" data-answer="' + esc(opt) + '">' + esc(opt) + '</button>';
                                            });
                                            qHtml += '</div>';
                                        }
                                        qHtml += '</div>';
                                        bubble.innerHTML += qHtml;
                                        // Bind option clicks
                                        $$('.m-qopt', bubble).forEach(function(btn) {
                                            btn.addEventListener('click', function() {
                                                // Highlight selected
                                                btn.classList.add('selected');
                                                $$('.m-qopt', bubble).forEach(function(b) { if(b!==btn) b.style.opacity='0.4'; b.style.pointerEvents='none'; });
                                                // Show answer
                                                var ansDiv = document.createElement('div');
                                                ansDiv.className = 'm-qanswer';
                                                ansDiv.textContent = '你的选择: ' + btn.dataset.answer;
                                                btn.closest('.m-question').appendChild(ansDiv);
                                                // Send answer to backend
                                                NA.api('/api/chat/answer/' + btn.dataset.conv, {method:'POST', body:{answer:btn.dataset.answer}});
                                            });
                                        });
                                    }
                                    scroll();
                                }
                                else if (ev === 'error') { S.steps.push({ type: 'error', content: d.error || d.content }); if (!full) { full = '错误: ' + (d.error || d.content || '未知'); updateStream(full); } renderReason(); }
                                else if (ev === 'done') {
                                    if (d.answer && d.answer.length > full.length) { full = d.answer; updateStream(full); }
                                    // Build metrics summary from backend
                                    var m = d.metrics || {};
                                    var metricsContent = '[任务完成总结]\n';
                                    metricsContent += '耗时: ' + (m.elapsed_seconds != null ? m.elapsed_seconds : '?') + 's\n';
                                    metricsContent += '迭代: ' + (m.iterations != null ? m.iterations : '?') + ' 次\n';
                                    metricsContent += '工具: ' + (m.tools_called != null ? m.tools_called : '?') + ' 次 (' + (m.tool_success_rate || '?') + ' 成功率)\n';
                                    if (m.files_created) metricsContent += '创建文件: ' + m.files_created + ' 个\n';
                                    metricsContent += '回答长度: ' + (full || '').length + ' 字符\n';
                                    metricsContent += '复杂度: ' + (m.complexity || '?') + ' | 温度: ' + (m.temperature_used || '?');
                                    // Tool chain visualization
                                    if (m.tool_chain && m.tool_chain.length) {
                                        metricsContent += '\n工具链: ' + m.tool_chain.join(' → ');
                                    }
                                    S.steps.push({ type: 'think', content: metricsContent });
                                    // Don't renderReason here — .finally() will do it after setBusy(false)
                                }
                            } catch(e) {}
                        }
                    }
                    return pump();
                });
            }
            return pump();
        }).catch(function(e) {
            clearTimeout(timeout);
            updateStream(e.name === 'AbortError' ? (full || '请求超时') : '连接错误: ' + e.message);
            endStream();
            clearPending();
        }).finally(function() {
            clearTimeout(timeout); setBusy(false);
            // Final render AFTER busy flag is cleared (so stats section shows)
            renderReason();
            try { $('#msg-input').focus(); } catch(e) {}
        });

        function finalize() {
            endStream();
            clearPending();  // IMPORTANT: clear pending state on success
            loadSessions(); loadWs();
            $$('.m-bubble').forEach(function(b) { NA.renderMath(b); });
        }
    }

    // ====================================================================
    //  FILE UPLOAD
    // ====================================================================
    function handleFiles(files) {
        for (var i = 0; i < files.length; i++) { (function(f) {
            if (f.type.match(/^(image|video|audio)\//)) {
                var r = new FileReader();
                r.onload = function(e) {
                    var b64 = e.target.result.split(',')[1];
                    if (f.type.indexOf('image') === 0) S.imgs.push(b64);
                    else if (f.type.indexOf('video') === 0) S.vids.push(b64);
                    else S.auds.push(b64);
                    renderMedia();
                };
                r.readAsDataURL(f);
            }
            var sizeStr = f.size < 1024 ? f.size + ' B' : f.size < 1048576 ? (f.size/1024).toFixed(1) + ' KB' : (f.size/1048576).toFixed(1) + ' MB';
            S.files.push({ name: f.name, size: f.size, sizeStr: sizeStr, type: f.type });
            var fd = new FormData();
            fd.append('file', f);
            fd.append('conv_id', S.curId || '');
            fetch('/api/workspace/upload', { method: 'POST', body: fd })
                .then(function(r) { return r.json(); })
                .then(function(d) {
                    if (d.success) { NA.toast('已上传: ' + f.name, 'ok'); loadWs(); }
                    else { NA.toast('上传失败: ' + (d.error || ''), 'err'); }
                })
                .catch(function(e) { NA.toast('上传失败: ' + e.message, 'err'); });
            return;
        })(files[i]); }
    }

    function renderMedia() {
        var el = $('#img-strip'); if (!el) return;
        var items = [];
        S.imgs.forEach(function(img, i) { items.push({ t: 'image', d: img, i: i }); });
        S.vids.forEach(function(v, i) { items.push({ t: 'video', d: v, i: i + S.imgs.length }); });
        S.auds.forEach(function(a, i) { items.push({ t: 'audio', d: a, i: i + S.imgs.length + S.vids.length }); });
        S.files.forEach(function(f, i) {
            if (!f.type.match(/^(image|video|audio)\//)) {
                items.push({ t: 'file', name: f.name, i: i + S.imgs.length + S.vids.length + S.auds.length });
            }
        });
        el.innerHTML = items.map(function(it) {
            var inner;
            if (it.t === 'image') inner = '<img src="data:image/jpeg;base64,' + it.d + '">';
            else if (it.t === 'file') inner = '<span style="font-size:9px;display:flex;align-items:center;justify-content:center;height:100%;color:var(--fg-3);padding:2px;text-align:center;line-height:1.2">' + esc((it.name || '').slice(0, 8)) + '</span>';
            else inner = '<span style="font-size:9px;display:flex;align-items:center;justify-content:center;height:100%;color:var(--fg-3)">' + it.t + '</span>';
            return '<div class="img-t">' + inner + '<span class="rm" data-idx="' + it.i + '" data-type="' + it.t + '">&times;</span></div>';
        }).join('');
        $$('.rm', el).forEach(function(b) { b.addEventListener('click', function() {
            var idx = parseInt(b.dataset.idx);
            if (b.dataset.type === 'image') S.imgs.splice(idx, 1);
            else if (b.dataset.type === 'video') S.vids.splice(idx - S.imgs.length, 1);
            else if (b.dataset.type === 'audio') S.auds.splice(idx - S.imgs.length - S.vids.length, 1);
            else S.files.splice(idx - S.imgs.length - S.vids.length - S.auds.length, 1);
            renderMedia();
        }); });
    }

    // ====================================================================
    //  MODELS
    // ====================================================================
    function loadModels() {
        NA.api('/api/models/list').then(function(d) {
            var dd = document.getElementById('dd-model');
            if (!dd) return;
            var menu = dd.querySelector('.dd-menu');
            menu.innerHTML = '<div class="dd-item on" data-value="">默认模型</div>';
            (d.providers || []).forEach(function(p) { NA.addDropdownItem('dd-model', p.name + '/' + p.default_model, p.name + ' / ' + p.default_model); });
            var tag = $('#prov-tag');
            if (tag && d.providers && d.providers.length) tag.textContent = d.providers[0].name + ' / ' + d.providers[0].default_model;
        }).catch(function() {});
    }

    // ====================================================================
    //  WORKSPACE MINI PANEL
    // ====================================================================
    function loadWs() {
        var el = $('#wm'); if (!el) return;
        var cid = S.curId || '';
        NA.api('/api/workspace/list?path=&conv_id=' + cid).then(function(d) {
            var items = d.items || [];
            if (!items.length) { el.innerHTML = '<div style="padding:14px;text-align:center;font-size:11px;color:var(--fg3)">工作区为空</div>'; return; }
            el.innerHTML = renderWi(items); bindWi(el);
        }).catch(function() {});
    }
    function loadWsDir(path) {
        var el = $('#wm'); if (!el) return;
        var cid = S.curId || '';
        NA.api('/api/workspace/list?path=' + encodeURIComponent(path) + '&conv_id=' + cid).then(function(d) {
            var items = d.items || [];
            var html = '<div class="wm-item" style="color:var(--ac);font-weight:500;cursor:pointer" id="ws-back"><span class="wi"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 12H5M12 19l-7-7 7-7"/></svg></span><span class="wn">.. 返回</span></div>';
            html += renderWi(items); el.innerHTML = html;
            var back = document.getElementById('ws-back');
            if (back) back.addEventListener('click', function() { var p = path.split('/').slice(0, -1).join('/'); p ? loadWsDir(p) : loadWs(); });
            bindWi(el);
        }).catch(function() {});
    }
    function renderWi(items) {
        return items.map(function(f) {
            var icon = f.is_dir
                ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z"/></svg>'
                : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';
            return '<div class="wm-item ' + (f.is_dir ? 'is-d' : 'is-f') + '" data-path="' + f.path + '" data-dir="' + f.is_dir + '"><span class="wi">' + icon + '</span><span class="wn">' + esc(f.name) + '</span><span class="ws">' + (f.is_dir ? '' : f.size_human) + '</span></div>';
        }).join('');
    }
    function bindWi(el) {
        $$('.wm-item[data-path]', el).forEach(function(item) {
            item.addEventListener('click', function() {
                if (item.dataset.dir === 'true') loadWsDir(item.dataset.path);
                else previewFile(item.dataset.path);
            });
        });
    }

    // ====================================================================
    //  FILE PREVIEW MODAL
    // ====================================================================
    function previewFile(path) {
        if (!path || path === '/' || path === '.') return;  // Skip directories
        var cid = S.curId || '';
        var name = path.split('/').pop();
        if (!name || name === '/') name = path;  // Fallback
        var ext = (name.match(/\.[^.]+$/) || [''])[0].toLowerCase();
        $('#preview-name').textContent = name;
        $('#preview-content').innerHTML = '<div class="preview-loading">加载中...</div>';
        NA.modal.show('modal-preview');

        $('#btn-preview-dl').onclick = function() {
            var url = '/api/workspace/download?path=' + encodeURIComponent(path) + '&conv_id=' + encodeURIComponent(cid);
            var a = document.createElement('a'); a.href = url; a.download = name;
            document.body.appendChild(a); a.click(); document.body.removeChild(a);
        };

        NA.api('/api/workspace/read?path=' + encodeURIComponent(path) + '&conv_id=' + encodeURIComponent(cid)).then(function(d) {
            var el = $('#preview-content');

            // 1. HTML content (DOCX conversion, image base64)
            if (d.is_html) {
                el.innerHTML = d.content;
                NA.renderMath(el);
            }
            // 2. Binary / unsupported
            else if (d.is_binary) {
                el.innerHTML = '<div class="preview-binary">' +
                    '<p>' + esc(d.content || '二进制文件，无法预览') + '</p>' +
                    '<button class="btn btn-p" onclick="document.getElementById(\'btn-preview-dl\').click()">下载文件</button></div>';
            }
            // 3. Markdown files → render with NA.md()
            else if (ext === '.md' || ext === '.markdown' || ext === '.mdx') {
                el.innerHTML = '<div class="preview-md">' + NA.md(d.content || '') + '</div>';
                NA.renderMath(el);
            }
            // 4. Code files → IDE-style with line numbers
            else {
                var lang = (d.ext || ext || '').replace('.', '');
                if (!lang) lang = 'text';
                var raw = d.content || '';
                var lines = raw.split('\n');
                var lineCount = lines.length;
                var sizeStr = d.size ? (d.size < 1024 ? d.size + ' B' : d.size < 1048576 ? (d.size/1024).toFixed(1) + ' KB' : (d.size/1048576).toFixed(1) + ' MB') : '';

                // Syntax highlight
                var highlighted;
                if (typeof hljs !== 'undefined') {
                    if (hljs.getLanguage(lang)) {
                        try { highlighted = hljs.highlight(raw, { language: lang, ignoreIllegals: true }).value; } catch(e) { highlighted = esc(raw); }
                    } else {
                        try { highlighted = hljs.highlightAuto(raw).value; } catch(e) { highlighted = esc(raw); }
                    }
                } else {
                    highlighted = esc(raw);
                }

                // Build line numbers
                var gutter = '';
                for (var li = 1; li <= lineCount; li++) {
                    gutter += '<span class="line-num">' + li + '</span>';
                }

                // Lang display name
                var langNames = {py:'Python',js:'JavaScript',ts:'TypeScript',html:'HTML',css:'CSS',json:'JSON',go:'Go',rs:'Rust',java:'Java',sh:'Shell',sql:'SQL',c:'C',cpp:'C++',rb:'Ruby',php:'PHP',yaml:'YAML',yml:'YAML',toml:'TOML',xml:'XML',md:'Markdown'};
                var langDisplay = langNames[lang] || lang.toUpperCase();

                el.innerHTML =
                    '<div class="code-preview">' +
                    '<div class="code-preview-head">' +
                    '<div class="code-preview-tabs">' +
                    '<div class="code-preview-tab" data-lang="' + esc(lang) + '">' +
                    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>' +
                    '<span>' + esc(name) + '</span>' +
                    '<span class="file-ext">' + esc(lang) + '</span>' +
                    '</div></div>' +
                    '<div class="code-preview-actions">' +
                    '<button class="code-preview-btn" onclick="NA.copyCodePreview(this)" title="复制全部代码"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/></svg></button>' +
                    '</div></div>' +
                    '<div class="code-preview-body">' +
                    '<div class="code-preview-gutter">' + gutter + '</div>' +
                    '<div class="code-preview-code"><pre><code class="hljs language-' + esc(lang) + '">' + highlighted + '</code></pre></div>' +
                    '</div>' +
                    '<div class="code-preview-foot">' +
                    '<div class="fp-left">' +
                    '<span class="fp-item">' + esc(langDisplay) + '</span>' +
                    '<span class="fp-item">' + lineCount + ' lines</span>' +
                    (sizeStr ? '<span class="fp-item">' + sizeStr + '</span>' : '') +
                    '</div>' +
                    '<div class="fp-right">' +
                    '<span class="fp-item">UTF-8</span>' +
                    '</div></div></div>';
            }
        }).catch(function() {
            $('#preview-content').innerHTML = '<div class="preview-error">读取失败</div>';
        });
    }

    // ====================================================================
    //  SLASH COMMANDS (/skills popup)
    // ====================================================================
    var _slashSkills = [];
    var _slashIdx = 0;
    var _slashOpen = false;

    function loadSlashSkills() {
        NA.api('/api/skills/list').then(function(d) {
            _slashSkills = (d.skills || []).filter(function(s) { return s.enabled; });
        }).catch(function() { _slashSkills = []; });
    }

    function showSlashPopup(filter) {
        var popup = $('#slash-popup');
        if (!popup) return;
        var filtered = _slashSkills;
        if (filter) {
            var q = filter.toLowerCase();
            filtered = _slashSkills.filter(function(s) {
                return (s.name || '').toLowerCase().indexOf(q) >= 0 ||
                       (s.description || '').toLowerCase().indexOf(q) >= 0 ||
                       (s.category || '').toLowerCase().indexOf(q) >= 0;
            });
        }
        if (!filtered.length) {
            popup.innerHTML = '<div style="padding:16px;text-align:center;font-size:12px;color:var(--fg3)">未找到匹配的技能</div>';
            popup.classList.add('open');
            _slashOpen = true;
            return;
        }
        _slashIdx = 0;
        popup.innerHTML = '<div class="slash-header">已安装的技能 (' + filtered.length + ')</div>' +
            filtered.map(function(s, i) {
                var icon = (s.name || '')[0] || 'S';
                return '<div class="slash-item' + (i === 0 ? ' active' : '') + '" data-name="' + esc(s.name) + '">' +
                    '<div class="si-icon">' + esc(icon.toUpperCase()) + '</div>' +
                    '<div class="si-body"><div class="si-name">/' + esc(s.name) + '</div>' +
                    '<div class="si-desc">' + esc(s.description || '无描述') + '</div></div>' +
                    '<span class="si-cat">' + esc(s.category || 'general') + '</span></div>';
            }).join('');

        // Click handler
        $$('.slash-item', popup).forEach(function(item) {
            item.addEventListener('click', function() {
                selectSlashSkill(item.dataset.name);
            });
        });
        popup.classList.add('open');
        _slashOpen = true;
    }

    function hideSlashPopup() {
        var popup = $('#slash-popup');
        if (popup) { popup.classList.remove('open'); popup.innerHTML = ''; }
        _slashOpen = false;
    }

    function selectSlashSkill(name) {
        var input = $('#msg-input');
        // Replace the /command with skill context prefix
        var val = input.value;
        var slashIdx = val.lastIndexOf('/');
        if (slashIdx >= 0) {
            input.value = val.substring(0, slashIdx) + '[技能:' + name + '] ';
        }
        hideSlashPopup();
        input.focus();
    }

    function navigateSlashPopup(dir) {
        var items = $$('.slash-item', $('#slash-popup'));
        if (!items.length) return;
        items[_slashIdx].classList.remove('active');
        _slashIdx = (_slashIdx + dir + items.length) % items.length;
        items[_slashIdx].classList.add('active');
        items[_slashIdx].scrollIntoView({ block: 'nearest' });
    }

    // ====================================================================
    //  INIT
    // ====================================================================
    document.addEventListener('DOMContentLoaded', function() {
        $('#btn-send').addEventListener('click', send);
        $('#btn-new').addEventListener('click', newChat);

        // ---- Sidebar toggle ----
        var btnSb = $('#btn-sb-toggle');
        if (btnSb) {
            btnSb.addEventListener('click', function() {
                var sb = $('#sb');
                if (sb) {
                    sb.classList.toggle('collapsed');
                    try { localStorage.setItem('na_sb_collapsed', sb.classList.contains('collapsed') ? '1' : '0'); } catch(e) {}
                }
            });
            // Restore sidebar state
            try {
                if (localStorage.getItem('na_sb_collapsed') === '1') {
                    $('#sb').classList.add('collapsed');
                } else {
                    $('#sb').classList.remove('collapsed');
                }
            } catch(e) {}
        }

        // ---- Auth check + user display (MUST be logged in) ----
        NA.api('/api/auth/me').then(function(d) {
            if (!d.authenticated) {
                window.location.href = '/login';
                return;
            }
            var u = d.user;
            var el = $('#sb-user');
            if (el) {
                el.style.display = '';
                var av = $('#sb-avatar');
                if (av) {
                    av.textContent = (u.display_name || u.username || 'U')[0].toUpperCase();
                    av.style.background = u.avatar_color || 'var(--accent)';
                }
                var un = $('#sb-username');
                if (un) un.textContent = u.display_name || u.username;
            }
        }).catch(function(){ window.location.href = '/login'; });

        // ---- Logout ----
        var btnLogout = $('#btn-logout');
        if (btnLogout) {
            btnLogout.addEventListener('click', function() {
                if (!confirm('确定退出登录？')) return;
                NA.api('/api/auth/logout', {method:'POST'}).then(function() {
                    window.location.href = '/login';
                });
            });
        }

        // ---- Clear all conversations + workspaces ----
        var btnClear = $('#btn-clear-all');
        if (btnClear) {
            btnClear.addEventListener('click', function() {
                if (!confirm('确定清空所有对话和工作区？\n\n此操作不可撤销！')) return;
                if (!confirm('再次确认：删除所有对话历史和工作区文件？')) return;
                NA.api('/api/chat/clear-all', { method: 'POST' }).then(function(d) {
                    NA.toast('已清空: ' + (d.conversations_deleted||0) + ' 个对话, ' + (d.workspaces_deleted||0) + ' 个工作区', 'ok');
                    S.curId = null; clearId(); clearPending();
                    showWelcome(); loadSessions(); loadWs();
                    $('#chat-title').textContent = '新对话';
                }).catch(function(e) { NA.toast('清空失败: ' + e.message, 'err'); });
            });
        }

        loadSlashSkills();

        // ---- Input keyboard handler (Enter + slash commands) ----
        $('#msg-input').addEventListener('keydown', function(e) {
            if (_slashOpen) {
                if (e.key === 'ArrowDown') { e.preventDefault(); navigateSlashPopup(1); return; }
                if (e.key === 'ArrowUp') { e.preventDefault(); navigateSlashPopup(-1); return; }
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    var active = $('.slash-item.active', $('#slash-popup'));
                    if (active) { selectSlashSkill(active.dataset.name); return; }
                }
                if (e.key === 'Escape') { hideSlashPopup(); return; }
                if (e.key === 'Tab') {
                    e.preventDefault();
                    var active = $('.slash-item.active', $('#slash-popup'));
                    if (active) { selectSlashSkill(active.dataset.name); return; }
                }
            }
            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
        });

        // ---- Slash command detection on input ----
        $('#msg-input').addEventListener('input', function() {
            this.style.height = 'auto';
            this.style.height = Math.min(this.scrollHeight, 120) + 'px';
            var val = this.value;
            // Detect / at start or after space
            var slashMatch = val.match(/(?:^|\s)\/(\w*)$/);
            if (slashMatch) {
                showSlashPopup(slashMatch[1]);
            } else {
                hideSlashPopup();
            }
        });

        // ---- Close popup on outside click ----
        document.addEventListener('click', function(e) {
            if (_slashOpen && !e.target.closest('.slash-popup') && !e.target.closest('#msg-input')) {
                hideSlashPopup();
            }
        });

        // ---- Stop generation ----
        $('#btn-stop').addEventListener('click', function() {
            if (!S.curId) return;
            NA.api('/api/chat/stop/' + S.curId, { method: 'POST' }).then(function(d) {
                NA.toast('已发送停止信号', 'ok');
            }).catch(function() {
                NA.toast('停止失败', 'err');
            });
        });

        // ---- Retry (event delegation) ----
        document.addEventListener('click', function(e) {
            var btn = e.target.closest('.m-retry');
            if (!btn || !S.curId) return;
            if (S.busy) { NA.toast('请等待当前回复完成', 'warn'); return; }
            NA.toast('正在重新生成...', 'ok');
            NA.api('/api/chat/retry/' + S.curId, { method: 'POST' }).then(function(d) {
                if (d.success && d.content) {
                    // Re-send the last user message
                    var input = $('#msg-input');
                    input.value = d.content;
                    send();
                }
            }).catch(function(e) { NA.toast('重试失败: ' + e.message, 'err'); });
        });

        var search = $('#s-search');
        if (search) search.addEventListener('input', NA.debounce ? NA.debounce(renderSessions, 200) : renderSessions);
        $('#btn-img').addEventListener('click', function() { $('#file-in').click(); });
        $('#file-in').addEventListener('change', function(e) { handleFiles(e.target.files); e.target.value = ''; });
        $('#btn-reason').addEventListener('click', function() { $('#rp').classList.toggle('shut'); });
        $('#btn-close-r').addEventListener('click', function() { $('#rp').classList.add('shut'); });
        var wsr = $('#btn-ws-r'); if (wsr) wsr.addEventListener('click', loadWs);
        bindWelcome();

        // Branch conversation handler (event delegation)
        document.addEventListener('click', function(e) {
            var btn = e.target.closest('.m-branch');
            if (!btn || !S.curId) return;
            var msgIdx = parseInt(btn.dataset.idx) || -1;
            NA.api('/api/chat/session/' + S.curId + '/branch', {
                method: 'POST',
                body: { message_index: msgIdx }
            }).then(function(d) {
                if (d.success && d.id) {
                    NA.toast('已创建分支对话', 'ok');
                    openSession(d.id);
                    loadSessions();
                }
            }).catch(function(e) { NA.toast('分支失败: ' + e.message, 'err'); });
        });

        // Restore session
        var p = new URLSearchParams(location.search);
        var restoreId = p.get('session') || loadId();
        loadSessions().then(function(sessions) {
            if (restoreId) {
                openSession(restoreId);
            } else {
                loadWs();
            }
        });
        loadModels();
        $('#msg-input').focus();
    });
})();
