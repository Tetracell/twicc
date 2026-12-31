/**
 * Recursively merge a freshly fetched directory tree into an existing loaded
 * tree node in place.
 *
 * - Preserves existing node object references for matching `(name, type)` so
 *   recursive FileTree component instances keep their open/collapsed state.
 * - Preserves already-loaded subdirectories when the incoming node is a lazy
 *   stub (`loaded: false`).
 * - Returns `true` if any `children` list or `loaded` flag actually changed,
 *   or `false` when the tree is unchanged (no reactivity churn).
 *
 * @param {object} target - existing loaded directory node
 * @param {object} incoming - freshly fetched directory node from `directory-tree`
 * @returns {boolean} whether anything in `target` changed
 */
export function mergeTreeIntoNode(target, incoming) {
    if (!target || !incoming || incoming.loaded === false) return false

    const existingChildren = Array.isArray(target.children) ? target.children : []
    const incomingChildren = Array.isArray(incoming.children) ? incoming.children : []

    let existingByKey = null
    if (existingChildren.length > 0) {
        existingByKey = new Map()
        for (const child of existingChildren) {
            existingByKey.set(`${child.type}:${child.name}`, child)
        }
    }

    let changed = false
    const nextChildren = incomingChildren.map((inChild) => {
        const old = existingByKey?.get(`${inChild.type}:${inChild.name}`)
        if (!old) {
            changed = true
            return inChild
        }

        if (inChild.type === 'directory') {
            if (old.loaded === false && inChild.loaded !== false) {
                // Previously a stub, now loaded in the incoming BFS snapshot.
                changed = true
                return inChild
            }
            if (old.loaded !== false && inChild.loaded !== false) {
                if (mergeTreeIntoNode(old, inChild)) {
                    changed = true
                }
            }
            // If old is already loaded and incoming is a stub, keep old as-is.
        }

        return old
    })

    const childrenListDiffers =
        nextChildren.length !== existingChildren.length ||
        nextChildren.some((child, i) => child !== existingChildren[i])

    if (target.loaded === false) {
        target.loaded = true
        changed = true
    }

    if (childrenListDiffers) {
        target.children = nextChildren
        changed = true
    }

    return changed
}
