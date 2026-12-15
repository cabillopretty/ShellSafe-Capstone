/* Real-time in-app notifications.
   Feed arrives over the live SSE connection (`shellsafe:notifications`, sent
   by live.js) or, where SSE is unavailable (Vercel), by polling
   /api/notifications. Updates the bell, the unread badges and shows a toast
   for each notification that arrives while the page is open. */
(function () {
    'use strict';

    const body = document.body;
    const feedUrl = body.dataset.notifUrl;
    if (!feedUrl) return;
    const readAllUrl = body.dataset.notifReadallUrl;
    const stateUrl = body.dataset.notifStateUrl;
    const csrf = body.dataset.csrfToken || '';

    const POLL_MS = 8000;
    const TOAST_MS = 9000;
    const MAX_TOASTS = 3;

    const root = document.querySelector('[data-notif]');
    const toggle = root && root.querySelector('[data-notif-toggle]');
    const panel = root && root.querySelector('[data-notif-panel]');
    const list = root && root.querySelector('[data-notif-list]');
    const badge = root && root.querySelector('[data-notif-badge]');
    const readAll = root && root.querySelector('[data-notif-readall]');
    const toasts = document.querySelector('[data-toast-stack]');

    const ICONS = { alert: 'bi-exclamation-triangle', account: 'bi-person', security: 'bi-shield-lock', system: 'bi-info-circle' };

    let feed = null;
    let lastVersion = null;
    const seen = new Set();      // ids already shown (no toast for these)
    let baselineDone = false;    // first feed only records what already exists
    let pollTimer = null;
    let inFlight = false;

    /* ---------- helpers ---------- */

    function el(tag, cls, text) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }

    function relTime(iso) {
        if (!iso) return '';
        const then = Date.parse(iso);
        if (Number.isNaN(then)) return '';
        const s = Math.max(0, Math.round((Date.now() - then) / 1000));
        if (s < 45) return 'just now';
        const m = Math.round(s / 60);
        if (m < 60) return `${m} min ago`;
        const h = Math.round(m / 60);
        if (h < 24) return `${h} hr ago`;
        const d = Math.round(h / 24);
        return d === 1 ? 'yesterday' : `${d} days ago`;
    }

    async function send(url) {
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrf, Accept: 'application/json' },
            cache: 'no-store',
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
    }

    /* ---------- painting ---------- */

    function paintCounts(data) {
        const unread = data.unread || 0;
        if (badge) {
            badge.textContent = unread > 99 ? '99+' : String(unread);
            badge.hidden = unread === 0;
        }
        if (toggle) toggle.setAttribute('aria-label', unread ? `Notifications, ${unread} unread` : 'Notifications');

        const alerts = data.alert_unread || 0;
        document.querySelectorAll('[data-alert-count]').forEach(function (n) {
            n.textContent = String(alerts);
            n.setAttribute('aria-label', `${alerts} unread`);
            n.hidden = alerts === 0;
        });
        document.querySelectorAll('[data-alert-dot]').forEach(function (n) { n.hidden = alerts === 0; });
        document.querySelectorAll('[data-alert-unread-text]').forEach(function (n) { n.textContent = String(alerts); });
    }

    function itemNode(item) {
        const li = el('li', 'notif-item' + (item.read ? ' is-read' : ''));
        li.dataset.level = item.level || 'info';

        const icon = el('span', 'notif-icon');
        icon.setAttribute('aria-hidden', 'true');
        icon.appendChild(el('i', `bi ${ICONS[item.category] || ICONS.system}`));
        li.appendChild(icon);

        const text = el('div', 'notif-text');
        const title = item.link ? el('a', 'notif-title', item.title) : el('span', 'notif-title', item.title);
        if (item.link) {
            title.href = item.link;
            title.addEventListener('click', function (event) {
                if (item.read) return;
                event.preventDefault();
                setState(item.id, 'read').finally(function () { window.location.href = item.link; });
            });
        }
        const line = el('span', 'notif-line');
        if (!item.read) {
            const dot = el('span', 'unread-dot');
            dot.setAttribute('aria-hidden', 'true');
            line.appendChild(dot);
            line.appendChild(el('span', 'visually-hidden', 'Unread: '));
        }
        line.appendChild(title);
        text.appendChild(line);
        text.appendChild(el('p', 'notif-msg', item.message));
        const time = el('time', 'notif-time', relTime(item.created_at));
        if (item.created_at) time.dateTime = item.created_at;
        text.appendChild(time);
        li.appendChild(text);

        const btn = el('button', 'btn btn-ghost btn-icon notif-mark');
        btn.type = 'button';
        btn.setAttribute('aria-label', item.read ? 'Mark as unread' : 'Mark as read');
        btn.title = item.read ? 'Mark as unread' : 'Mark as read';
        btn.appendChild(el('i', item.read ? 'bi bi-envelope' : 'bi bi-check2'));
        btn.addEventListener('click', function () { setState(item.id, item.read ? 'unread' : 'read'); });
        li.appendChild(btn);
        return li;
    }

    function paintList(data) {
        if (!list) return;
        list.replaceChildren();
        if (!data.items || !data.items.length) {
            list.appendChild(el('li', 'notif-empty', 'No notifications yet. Alerts and account activity will appear here.'));
        } else {
            data.items.forEach(function (item) { list.appendChild(itemNode(item)); });
        }
        if (readAll) readAll.disabled = !data.unread;
    }

    function dismissToast(node) {
        if (!node.isConnected) return;
        node.classList.add('is-leaving');
        setTimeout(function () { node.remove(); }, 200);
    }

    function toast(item) {
        if (!toasts) return;
        while (toasts.children.length >= MAX_TOASTS) toasts.firstElementChild.remove();
        const node = el('div', 'toast');
        node.dataset.level = item.level || 'info';
        node.setAttribute('role', item.level === 'high' ? 'alert' : 'status');
        const icon = el('span', 'notif-icon');
        icon.setAttribute('aria-hidden', 'true');
        icon.appendChild(el('i', `bi ${ICONS[item.category] || ICONS.system}`));
        node.appendChild(icon);
        const text = el('div', 'notif-text');
        const title = item.link ? el('a', 'notif-title', item.title) : el('strong', 'notif-title', item.title);
        if (item.link) title.href = item.link;
        text.appendChild(title);
        text.appendChild(el('p', 'notif-msg', item.message));
        node.appendChild(text);
        const close = el('button', 'btn btn-ghost btn-icon');
        close.type = 'button';
        close.setAttribute('aria-label', 'Dismiss');
        close.appendChild(el('i', 'bi bi-x-lg'));
        close.addEventListener('click', function () { dismissToast(node); });
        node.appendChild(close);
        toasts.appendChild(node);
        setTimeout(function () { dismissToast(node); }, item.level === 'high' ? TOAST_MS * 2 : TOAST_MS);
    }

    function applyFeed(data) {
        if (!data || !Array.isArray(data.items)) return;
        feed = data;
        lastVersion = data.version;
        paintCounts(data);
        paintList(data);
        data.items.forEach(function (item) {
            if (seen.has(item.id)) return;
            seen.add(item.id);
            if (baselineDone && !item.read) toast(item);
        });
        baselineDone = true;
        document.dispatchEvent(new CustomEvent('shellsafe:notifications-applied', { detail: data }));
    }

    /* ---------- actions ---------- */

    function setState(id, state) {
        const url = stateUrl.replace('__ID__', encodeURIComponent(id)).replace('__STATE__', state);
        return send(url).then(applyFeed).catch(function () { /* next feed repaints */ });
    }

    if (readAll) {
        readAll.addEventListener('click', function () {
            readAll.disabled = true;
            send(readAllUrl).then(applyFeed).catch(function () { readAll.disabled = false; });
        });
    }

    /* ---------- panel ---------- */

    function openPanel(open) {
        if (!panel || !toggle) return;
        panel.hidden = !open;
        toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open && feed) paintList(feed);  // refresh relative times
    }
    if (toggle) {
        toggle.addEventListener('click', function (event) {
            event.stopPropagation();
            openPanel(panel.hidden);
        });
        document.addEventListener('click', function (event) {
            if (!panel.hidden && !root.contains(event.target)) openPanel(false);
        });
        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && !panel.hidden) { openPanel(false); toggle.focus(); }
        });
    }

    /* ---------- transport ---------- */

    async function poll() {
        if (inFlight || document.hidden) return;
        inFlight = true;
        try {
            const res = await fetch(feedUrl, { cache: 'no-store', headers: { Accept: 'application/json' } });
            if (res.redirected || !res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            if (data.version !== lastVersion || !baselineDone) applyFeed(data);
        } catch (err) {
            /* server unreachable: live.js already shows that */
        } finally {
            inFlight = false;
        }
    }

    function tick() {
        // The SSE stream pushes changes itself; poll only when it is not open.
        const live = window.ShellSafeLive;
        if (!(live && live.streaming)) poll();
    }

    document.addEventListener('shellsafe:notifications', function (event) { applyFeed(event.detail); });
    document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); });

    poll();
    pollTimer = setInterval(tick, POLL_MS);
})();
