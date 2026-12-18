// Providers that exist only where the backend was started with them (opt-in).
// They are looked up like any other (a session of that provider still gets its
// helpers) but are NOT listed, so they never appear in a provider picker or
// default on an install whose backend does not have them.

import { ref } from 'vue'

const backendProviders = ref(null)

/** Record the providers the backend reported at bootstrap (``/api/bootstrap/`` ``providers`` keys). */
export function setBackendProviders(providers) {
    backendProviders.value = new Set(providers)
}

/** Whether ``provider`` may be listed: always, unless it is opt-in and the backend did not report it. */
export function isListed(provider, optIn) {
    return !optIn.has(provider) || backendProviders.value?.has(provider) === true
}
