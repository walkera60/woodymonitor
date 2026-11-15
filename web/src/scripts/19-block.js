
(() => {
    const protectedValues = new WeakMap();

    document.addEventListener("focusin", event => {
        const el = event.target;

        if (!el.matches("input, textarea, select"))
            return;

        protectedValues.set(el, {
            value: el.value,
            editing: true
        });
    }, true);

    document.addEventListener("input", event => {
        const el = event.target;

        if (!el.matches("input, textarea, select"))
            return;

        const state = protectedValues.get(el);

        if (state) {
            state.value = el.value;
            state.editing = true;
        }
    }, true);

    document.addEventListener("focusout", event => {
        const el = event.target;
        const state = protectedValues.get(el);

        if (state)
            state.editing = false;
    }, true);

    const observer = new MutationObserver(() => {
        for (const el of document.querySelectorAll(
            "input:focus, textarea:focus, select:focus"
        )) {
            const state = protectedValues.get(el);

            if (
                state?.editing &&
                el.value !== state.value
            ) {
                el.value = state.value;
            }
        }
    });

    observer.observe(document.documentElement, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ["value"]
    });
})();
