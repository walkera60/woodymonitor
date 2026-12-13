/* Runs before application scripts; observes requests without issuing commands. */
(() => {
    'use strict';
    const current = window.WOODY_FRONTEND_VERSION;
    const interval = 300000;
    const originalFetch = window.fetch.bind(window);
    const dirty = new Map();
    let pending = '', lastCheck = Date.now(), writes = 0, lastAction = Date.now();
    let uncertainCommand = false;
    const value = el => el.isContentEditable ? el.textContent :
        el.type === 'checkbox' || el.type === 'radio' ? el.checked : el.value;
    const editable = el => el?.matches?.('input:not([type=button]):not([type=submit]),textarea,select,[contenteditable=true]');
    document.addEventListener('focusin', event => {
        if (editable(event.target) && !dirty.has(event.target))
            event.target.dataset.woodyClean = JSON.stringify(value(event.target));
    }, true);
    for (const type of ['input', 'change']) document.addEventListener(type, event => {
        const el = event.target;
        if (!editable(el)) return;
        lastAction = Date.now();
        if (el.dataset.woodyClean === JSON.stringify(value(el))) dirty.delete(el);
        else dirty.set(el, value(el));
    }, true);
    for (const type of ['pointerdown', 'keydown', 'submit'])
        document.addEventListener(type, () => { lastAction = Date.now(); }, true);

    function inspect(url, response) {
        if (!/\/api\/v1\/(live|controller\/command-status|settings\/advanced-timer)(\?|$)/.test(url)) return;
        response.clone().json().then(data => {
            const status = data.command_status || data.burner_presentation || (url.includes('command-status') ? data : null);
            if (status) uncertainCommand = !!(status.blocked || status.pending || status.in_flight);
        }).catch(() => {});
    }
    window.fetch = async (input, options) => {
        const url = typeof input === 'string' ? input : input.url;
        const method = (options?.method || input?.method || 'GET').toUpperCase();
        const write = !['GET', 'HEAD', 'OPTIONS'].includes(method);
        if (write) { writes++; lastAction = Date.now(); }
        try {
            const response = await originalFetch(input, options);
            inspect(url, response);
            // A successful generic request cannot prove that every edited field
            // was saved. Keep uncertain edits protected until reverted/navigation.
            return response;
        } finally {
            if (write) { writes--; lastAction = Date.now(); }
        }
    };
    // Include legacy XHR writes if a plugin uses them.
    const open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(method, ...args) {
        this.woodyWrite = !['GET', 'HEAD', 'OPTIONS'].includes(method.toUpperCase());
        return open.call(this, method, ...args);
    };
    XMLHttpRequest.prototype.send = function(...args) {
        if (this.woodyWrite) {
            writes++;
            this.addEventListener('loadend', () => { writes--; lastAction = Date.now(); }, {once:true});
        }
        try { return send.apply(this, args); }
        catch (error) { if (this.woodyWrite) writes--; throw error; }
    };
    function safe() {
        return document.visibilityState === 'visible' && !writes && !uncertainCommand && !dirty.size &&
            !editable(document.activeElement) && !document.querySelector('dialog[open], [aria-busy=true]') &&
            !(typeof burnerCommandBusy !== 'undefined' && burnerCommandBusy) &&
            !(typeof timerPlansBusy !== 'undefined' && timerPlansBusy) &&
            !(typeof timerHeatProtectionDirty !== 'undefined' && timerHeatProtectionDirty) &&
            Date.now() - lastAction >= 10000;
    }
    function refresh() {
        if (!pending || !safe()) return;
        try {
            const key = 'woody-frontend-reload';
            const previous = JSON.parse(sessionStorage.getItem(key) || 'null');
            if (previous && (previous.version === pending || Date.now() - previous.at < interval)) return;
            sessionStorage.setItem(key, JSON.stringify({version: pending, at: Date.now()}));
        } catch (_) { return; } // Never risk a reload loop when storage is unavailable.
        location.reload();
    }
    async function check() {
        if (document.visibilityState !== 'visible' || Date.now() - lastCheck < interval) return;
        lastCheck = Date.now();
        try {
            const response = await originalFetch('/api/v1/frontend-version', {cache:'no-cache'});
            if (!response.ok) return;
            const data = await response.json();
            if (/^[a-f0-9]{64}$/.test(data.version)) pending = data.version === current ? '' : data.version;
            refresh();
        } catch (_) { /* Retry at the next scheduled check, including after offline use. */ }
    }
    setInterval(check, interval);
    setInterval(refresh, 2000); // Local safety check only; no network requests.
    document.addEventListener('visibilitychange', check);
})();
