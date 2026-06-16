/* MoCobe Common Utilities */
var NA = window.NA || {};
window.NA = NA;

NA.api = function(path, opts) {
    opts = opts || {};
    var cfg = { headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin' };
    if (opts.method) cfg.method = opts.method;
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
        cfg.body = JSON.stringify(opts.body);
    } else if (opts.body) { cfg.body = opts.body; }
    return fetch(path, cfg).then(function(r) {
        if (!r.ok) return r.json().catch(function() { return { error: r.statusText }; }).then(function(d) { throw new Error(d.error || 'HTTP ' + r.status); });
        return r.json();
    });
};

NA.$ = function(s, c) { return (c || document).querySelector(s); };
NA.$$ = function(s, c) { return Array.from((c || document).querySelectorAll(s)); };

NA.esc = function(t) { if (!t) return ''; var d = document.createElement('div'); d.textContent = t; return d.innerHTML; };

/* ====================================================================
   MARKDOWN RENDERING — marked.js + highlight.js + KaTeX integration
   ==================================================================== */

/* ---- Math Store ---- */
NA._mathStore = [];
NA._mathIdx = 0;

/* ---- LaTeX Protection ----
   Replaces LaTeX formulas with opaque placeholders BEFORE marked parses,
   then restores them AFTER marked produces HTML. This prevents marked
   from mangling math syntax (especially _ ^ * etc).

   Strategy: extract code blocks first (so $ inside code is untouched),
   then protect math, then put code blocks back. */
NA._protectMath = function(src) {
    NA._mathStore = [];
    NA._mathIdx = 0;

    // Step 1: Extract fenced code blocks and inline code to protect them
    var codeStore = [];
    var ci = 0;
    // Fenced: ```...```
    src = src.replace(/```(\w*)\n([\s\S]*?)```/g, function(m, lang, code) {
        var key = '%%CODE_' + (ci++) + '%%';
        codeStore.push({ key: key, raw: m, lang: lang, code: code });
        return key;
    });
    // Inline: `...`
    src = src.replace(/`([^`\n]+)`/g, function(m, code) {
        var key = '%%CODE_' + (ci++) + '%%';
        codeStore.push({ key: key, raw: m, code: code, inline: true });
        return key;
    });

    // Step 2: Protect display math: $$...$$
    src = src.replace(/\$\$([\s\S]+?)\$\$/g, function(m, p) {
        var key = '%%MATH_D_' + (NA._mathIdx++) + '%%';
        NA._mathStore.push({ key: key, tex: p.trim(), display: true });
        return key;
    });
    // Protect display math: \[...\]
    src = src.replace(/\\\[([\s\S]+?)\\\]/g, function(m, p) {
        var key = '%%MATH_D_' + (NA._mathIdx++) + '%%';
        NA._mathStore.push({ key: key, tex: p.trim(), display: true });
        return key;
    });
    // Protect inline math: $...$  (not greedy, not across newlines, not $..$$)
    src = src.replace(/\$([^\$\n]+?)\$/g, function(m, p) {
        var key = '%%MATH_I_' + (NA._mathIdx++) + '%%';
        NA._mathStore.push({ key: key, tex: p.trim(), display: false });
        return key;
    });
    // Protect inline math: \(...\)
    src = src.replace(/\\\(([\s\S]+?)\\\)/g, function(m, p) {
        var key = '%%MATH_I_' + (NA._mathIdx++) + '%%';
        NA._mathStore.push({ key: key, tex: p.trim(), display: false });
        return key;
    });

    // Step 3: Restore code blocks
    for (var j = 0; j < codeStore.length; j++) {
        src = src.replace(codeStore[j].key, codeStore[j].raw);
    }

    return src;
};

/* Restore math placeholders back to KaTeX-renderable elements */
NA._restoreMath = function(html) {
    for (var i = 0; i < NA._mathStore.length; i++) {
        var m = NA._mathStore[i];
        var cls = m.display ? 'katex-display' : 'katex-inline';
        var tag = m.display ? 'div' : 'span';
        var escaped = NA.esc(m.tex).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        html = html.replace(m.key,
            '<' + tag + ' class="' + cls + '" data-tex="' + escaped + '"></' + tag + '>');
    }
    NA._mathStore = [];
    return html;
};

/* ---- Marked.js Initialization ---- */
NA._markedReady = false;

NA._initMarked = function() {
    if (typeof marked === 'undefined') {
        console.warn('[NA] marked.js not loaded');
        return;
    }

    // Detect API version
    var useV12 = typeof marked.use === 'function';
    var hasSetOpts = typeof marked.setOptions === 'function';

    // Build renderer overrides
    var rendererFns = {};

    // Code blocks: language label + copy button + highlight.js
    rendererFns.code = function(codeObj, langStr, escaped) {
        var text, lang;
        if (codeObj && typeof codeObj === 'object' && codeObj.text !== undefined) {
            text = codeObj.text;
            lang = codeObj.lang || '';
        } else {
            text = codeObj;
            lang = langStr || '';
        }
        var langLabel = lang || 'text';
        var highlighted;
        if (typeof hljs !== 'undefined') {
            if (lang && hljs.getLanguage(lang)) {
                try { highlighted = hljs.highlight(text, { language: lang, ignoreIllegals: true }).value; } catch(e) { highlighted = NA.esc(text); }
            } else {
                try { highlighted = hljs.highlightAuto(text).value; } catch(e) { highlighted = NA.esc(text); }
            }
        } else {
            highlighted = NA.esc(text);
        }
        return '<div class="code-block"><div class="code-head">' +
            '<span class="code-lang">' + NA.esc(langLabel) + '</span>' +
            '<button class="code-copy" onclick="NA.copyCode(this)" title="复制">' +
            '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/></svg>' +
            '<span>复制</span></button></div>' +
            '<pre><code class="hljs language-' + NA.esc(langLabel) + '">' + highlighted + '</code></pre></div>';
    };

    // Inline code
    rendererFns.codespan = function(codeObj) {
        var text = (codeObj && typeof codeObj === 'object') ? codeObj.text : codeObj;
        return '<code class="inline-code">' + NA.esc(text) + '</code>';
    };

    // Task list items
    rendererFns.listitem = function(itemObj, taskFlag, checkedFlag) {
        var text, task, checked;
        if (itemObj && typeof itemObj === 'object' && itemObj.text !== undefined) {
            text = itemObj.text; task = itemObj.task; checked = itemObj.checked;
        } else {
            text = itemObj; task = taskFlag; checked = checkedFlag;
        }
        if (task) {
            return '<li class="task-item' + (checked ? ' checked' : '') + '">' +
                '<input type="checkbox" disabled' + (checked ? ' checked' : '') + '> ' +
                '<span>' + text + '</span></li>';
        }
        return '<li>' + text + '</li>';
    };

    // Headings with anchor ids
    rendererFns.heading = function(headObj, levelOrRaw, rawOrSlugger, sluggerOrUndef) {
        var text, level;
        if (headObj && typeof headObj === 'object' && headObj.text !== undefined) {
            text = headObj.text; level = headObj.depth;
        } else {
            text = headObj; level = levelOrRaw;
        }
        var clean = text.replace(/<[^>]*>/g, '');
        var id = clean.replace(/[^\w一-鿿]+/g, '-').replace(/^-|-$/g, '').toLowerCase();
        if (!id) id = 'h-' + Math.random().toString(36).substr(2, 6);
        return '<h' + level + ' id="' + id + '">' + text + '</h' + level + '>';
    };

    // Tables: wrap in scrollable container
    rendererFns.table = function(tableObj, bodyStr) {
        var hHtml, bHtml;
        if (tableObj && typeof tableObj === 'object' && tableObj.header) {
            var hdr = tableObj.header;
            var rows = tableObj.rows || [];
            hHtml = '<tr>';
            for (var i = 0; i < hdr.length; i++) {
                var c = hdr[i];
                hHtml += '<th' + (c.align ? ' style="text-align:' + c.align + '"' : '') + '>' + c.text + '</th>';
            }
            hHtml += '</tr>';
            bHtml = '';
            for (var r = 0; r < rows.length; r++) {
                bHtml += '<tr>';
                for (var j = 0; j < rows[r].length; j++) {
                    var cell = rows[r][j];
                    bHtml += '<td' + (cell.align ? ' style="text-align:' + cell.align + '"' : '') + '>' + cell.text + '</td>';
                }
                bHtml += '</tr>';
            }
        } else {
            hHtml = tableObj;
            bHtml = bodyStr;
        }
        return '<div class="table-wrap"><table><thead>' + hHtml + '</thead><tbody>' + bHtml + '</tbody></table></div>';
    };

    // Links: external open in new tab
    rendererFns.link = function(linkObj, titleStr, textStr) {
        var href, title, text;
        if (linkObj && typeof linkObj === 'object' && linkObj.href !== undefined) {
            href = linkObj.href; title = linkObj.title; text = linkObj.text;
        } else {
            href = linkObj; title = titleStr; text = textStr;
        }
        var t = title ? ' title="' + NA.esc(title) + '"' : '';
        var ext = href && (href.indexOf('http') === 0 || href.indexOf('//') === 0) ? ' target="_blank" rel="noopener noreferrer"' : '';
        return '<a href="' + NA.esc(href) + '"' + t + ext + '>' + text + '</a>';
    };

    // Images: lazy loading
    rendererFns.image = function(imgObj, titleStr, textStr) {
        var href, title, text;
        if (imgObj && typeof imgObj === 'object' && imgObj.href !== undefined) {
            href = imgObj.href; title = imgObj.title; text = imgObj.text;
        } else {
            href = imgObj; title = titleStr; text = textStr;
        }
        var t = title ? ' title="' + NA.esc(title) + '"' : '';
        return '<img src="' + NA.esc(href) + '" alt="' + NA.esc(text) + '"' + t + ' loading="lazy">';
    };

    // Apply configuration — try marked.use() first (v12+), then setOptions
    if (useV12) {
        try {
            marked.use({
                renderer: rendererFns,
                breaks: true,
                gfm: true,
            });
            NA._markedReady = true;
            return;
        } catch(e) { console.warn('[NA] marked.use failed:', e); }
    }

    if (hasSetOpts) {
        try {
            var r = new marked.Renderer();
            for (var fn in rendererFns) {
                if (rendererFns.hasOwnProperty(fn)) r[fn] = rendererFns[fn];
            }
            marked.setOptions({
                renderer: r,
                breaks: true,
                gfm: true,
            });
            NA._markedReady = true;
            return;
        } catch(e) { console.warn('[NA] marked.setOptions failed:', e); }
    }

    // Last resort: just set breaks/gfm
    try { marked.setOptions({ breaks: true, gfm: true }); } catch(e) {}
    NA._markedReady = true;
};

/* ---- Main Markdown Render ---- */
NA.md = function(text) {
    if (!text) return '';

    // 1. Protect LaTeX (extracts math before marked can mangle it)
    var src = NA._protectMath(text);

    // 2. Parse with marked
    var html;
    if (typeof marked !== 'undefined') {
        try {
            // marked v12+: marked.parse(src) — synchronous by default
            html = marked.parse(src);
        } catch(e) {
            console.warn('[NA] marked.parse error:', e);
            html = NA.esc(src).replace(/\n/g, '<br>');
        }
    } else {
        html = NA.esc(src).replace(/\n/g, '<br>');
    }

    // 3. Restore LaTeX placeholders into KaTeX-renderable elements
    html = NA._restoreMath(html);

    return html;
};

/* ---- Copy Code Button Handler ---- */
NA.copyCode = function(btn) {
    var block = btn.closest('.code-block');
    if (!block) return;
    var code = block.querySelector('code');
    if (!code) return;
    var text = code.textContent;

    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function() {
            var span = btn.querySelector('span');
            if (span) { var orig = span.textContent; span.textContent = '已复制'; btn.classList.add('copied'); setTimeout(function() { span.textContent = orig; btn.classList.remove('copied'); }, 1500); }
        });
    } else {
        // Fallback for insecure contexts
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.style.cssText = 'position:fixed;opacity:0;left:-9999px';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); } catch(e) {}
        document.body.removeChild(ta);
        var span = btn.querySelector('span');
        if (span) { span.textContent = '已复制'; setTimeout(function() { span.textContent = '复制'; }, 1500); }
    }
};

/* ---- Copy Code (IDE preview variant) ---- */
NA.copyCodePreview = function(btn) {
    var preview = btn.closest('.code-preview');
    if (!preview) return;
    var code = preview.querySelector('.code-preview-code code');
    if (!code) return;
    var text = code.textContent;
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function() {
            btn.classList.add('copied');
            setTimeout(function() { btn.classList.remove('copied'); }, 1500);
        });
    }
};

/* ---- KaTeX Rendering ---- */
NA.renderMath = function(el) {
    if (!el) return;

    // Render elements with data-tex attribute (from _restoreMath)
    var texEls = el.querySelectorAll('[data-tex]');
    for (var i = 0; i < texEls.length; i++) {
        var texEl = texEls[i];
        if (texEl.getAttribute('data-rendered')) continue;
        var tex = texEl.getAttribute('data-tex');
        var isDisplay = texEl.classList.contains('katex-display');
        try {
            if (typeof katex !== 'undefined') {
                katex.render(tex, texEl, {
                    displayMode: isDisplay,
                    throwOnError: false,
                    trust: true,
                    strict: false,
                });
                texEl.setAttribute('data-rendered', '1');
            }
        } catch(e) {
            texEl.textContent = tex;
            texEl.style.color = '#dc2626';
        }
    }

    // Auto-render fallback (for any raw LaTeX not caught by _protectMath)
    if (typeof renderMathInElement !== 'undefined' && texEls.length === 0) {
        try {
            renderMathInElement(el, {
                delimiters: [
                    {left: '$$', right: '$$', display: true},
                    {left: '$', right: '$', display: false},
                    {left: '\\[', right: '\\]', display: true},
                    {left: '\\(', right: '\\)', display: false},
                ],
                throwOnError: false,
                trust: true,
            });
        } catch(e) {}
    }
};

NA.fmtTime = function(ts) {
    if (!ts) return '';
    var d = new Date(ts * 1000), df = Date.now() - d;
    if (df < 60000) return '刚刚';
    if (df < 3600000) return Math.floor(df / 60000) + '分钟前';
    if (df < 86400000) return Math.floor(df / 3600000) + '小时前';
    if (df < 604800000) return Math.floor(df / 86400000) + '天前';
    return d.toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' });
};

NA.debounce = function(fn, ms) { ms = ms || 300; var t; return function() { var a = arguments, c = this; clearTimeout(t); t = setTimeout(function() { fn.apply(c, a); }, ms); }; };

NA.toast = function(msg, type, dur) {
    type = type || 'ok'; dur = dur || 3000;
    var box = document.getElementById('toast-box');
    if (!box) { box = document.createElement('div'); box.id = 'toast-box'; box.className = 'toast-box'; document.body.appendChild(box); }
    var t = document.createElement('div');
    t.className = 'toast ' + (type === 'err' ? 'err' : type === 'warn' ? 'warn' : 'ok');
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(function() { t.style.opacity = '0'; t.style.transform = 'translateX(14px)'; t.style.transition = 'all .2s'; setTimeout(function() { t.remove(); }, 200); }, dur);
};

NA.modal = {
    show: function(id) { var el = document.getElementById(id); if (el) el.classList.add('show'); },
    hide: function(id) { var el = document.getElementById(id); if (el) el.classList.remove('show'); }
};

NA.getSvg = function(name) {
    var s = {
        chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z"/></svg>',
        settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 1v4M12 19v4M4.22 4.22l2.83 2.83M16.95 16.95l2.83 2.83M1 12h4M19 12h4"/></svg>',
        cpu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9h6v6H9z"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M1 9h3M1 15h3M20 9h3M20 15h3"/></svg>',
        pkg: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16.5 9.4l-9-5.19M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16z"/><path d="M3.27 6.96L12 12.01l8.73-5.05M12 22.08V12"/></svg>',
        clip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 4h2a2 2 0 012 2v14a2 2 0 01-2 2H6a2 2 0 01-2-2V6a2 2 0 012-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/></svg>',
        folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z"/></svg>',
        file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>',
        clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>',
        back: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>',
        refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M23 4v6h-6"/><path d="M1 20v-6h6"/><path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0020.49 15"/></svg>',
        close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 6L6 18M6 6l12 12"/></svg>',
        plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 5v14M5 12h14"/></svg>',
        send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"/></svg>',
        img: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>',
        attach: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48"/></svg>',
        info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>',
        code: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>',
        search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/></svg>',
        chart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>',
        pen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.828 2.828 0 114 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>',
        wrench: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"/></svg>',
    };
    return s[name] || '';
};

document.addEventListener('DOMContentLoaded', function() {
    document.addEventListener('keydown', function(e) { if (e.key === 'Escape') { NA.$$('.modal-bg.show').forEach(function(m) { m.classList.remove('show'); }); NA.$$('.dd.open').forEach(function(d) { d.classList.remove('open'); }); } });
    NA.$$('.modal-bg').forEach(function(bg) { bg.addEventListener('click', function(e) { if (e.target === bg) bg.classList.remove('show'); }); });
    var menu = NA.$('#btn-menu');
    var sb = NA.$('.sidebar');
    if (menu && sb) menu.addEventListener('click', function() { sb.classList.toggle('open'); });

    // ---- Custom Dropdowns ----
    NA.initDropdowns();
});

NA.initDropdowns = function() {
    NA.$$('.dd').forEach(function(dd) {
        var btn = dd.querySelector('.dd-btn');
        var menu = dd.querySelector('.dd-menu');
        var hidden = dd.querySelector('input[type="hidden"]');
        if (!btn || !menu) return;

        btn.addEventListener('click', function(e) {
            e.stopPropagation();
            // Close all other dropdowns
            NA.$$('.dd.open').forEach(function(d) { if (d !== dd) d.classList.remove('open'); });
            dd.classList.toggle('open');
        });

        menu.addEventListener('click', function(e) {
            var item = e.target.closest('.dd-item');
            if (!item) return;
            var value = item.dataset.value || '';
            var text = item.textContent.trim();
            // Update button text
            btn.innerHTML = text + ' <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M6 9l6 6 6-6"/></svg>';
            // Update hidden input
            if (hidden) hidden.value = value;
            // Update active state
            NA.$$('.dd-item', menu).forEach(function(i) { i.classList.remove('on'); });
            item.classList.add('on');
            // Close dropdown
            dd.classList.remove('open');
            // Dispatch change event
            btn.dispatchEvent(new Event('change', { bubbles: true }));
        });
    });

    // Close dropdowns on outside click
    document.addEventListener('click', function() {
        NA.$$('.dd.open').forEach(function(d) { d.classList.remove('open'); });
    });
};

NA.setDropdownValue = function(ddId, value) {
    var dd = document.getElementById(ddId);
    if (!dd) return;
    var menu = dd.querySelector('.dd-menu');
    var btn = dd.querySelector('.dd-btn');
    var hidden = dd.querySelector('input[type="hidden"]');
    var items = NA.$$('.dd-item', menu);
    items.forEach(function(item) {
        if (item.dataset.value === value) {
            item.classList.add('on');
            btn.innerHTML = item.textContent.trim() + ' <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M6 9l6 6 6-6"/></svg>';
            if (hidden) hidden.value = value;
        } else {
            item.classList.remove('on');
        }
    });
};

NA.addDropdownItem = function(ddId, value, text) {
    var dd = document.getElementById(ddId);
    if (!dd) return;
    var menu = dd.querySelector('.dd-menu');
    var item = document.createElement('div');
    item.className = 'dd-item';
    item.dataset.value = value;
    item.textContent = text;
    menu.appendChild(item);
};
