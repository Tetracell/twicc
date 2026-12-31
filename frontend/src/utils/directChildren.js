// Membership changes independently of the title, process and cost shown by each chip.
export function visibleChildParent(session) {
    return session?.hidden ? null : session?.spawned_by ?? null
}

export function updateDirectChildren(index, id, previousParent, nextParent) {
    if (previousParent === nextParent) return
    if (previousParent) {
        const siblings = index.get(previousParent)
        siblings?.delete(id)
        if (siblings?.size === 0) index.delete(previousParent)
    }
    if (nextParent) {
        if (!index.has(nextParent)) index.set(nextParent, new Set())
        index.get(nextParent).add(id)
    }
}

export function visibleDirectChild(session, parentId) {
    return !!parentId && visibleChildParent(session) === parentId
}
