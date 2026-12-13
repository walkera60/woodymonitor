(function restoreWoodyBrowserSettingsOnce() {
    const marker = "woodyBackupSettingsGeneration";
    fetch("/api/v1/system/backup/browser-settings", {cache: "no-store"})
        .then(response => response.status === 404 ? null : response.ok ? response.json() : null)
        .then(payload => {
            if (!payload || !payload.generation || !payload.values ||
                    localStorage.getItem(marker) === payload.generation) return;
            let imported = 0;
            for (const [key, value] of Object.entries(payload.values)) {
                if (/^woody[A-Za-z0-9:._-]{0,96}$/.test(key) &&
                        !/(token|password|secret|auth|api.?key)/i.test(key) &&
                        typeof value === "string" && value.length <= 8192) {
                    localStorage.setItem(key, value);
                    imported += 1;
                }
            }
            localStorage.setItem(marker, payload.generation);
            if (imported) window.setTimeout(() => window.location.reload(), 1200);
        })
        .catch(() => {});
})();
