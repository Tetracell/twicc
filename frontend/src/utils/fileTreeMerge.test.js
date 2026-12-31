import test from 'node:test'
import assert from 'node:assert/strict'
import { mergeTreeIntoNode } from './fileTreeMerge.js'

test('mergeTreeIntoNode adds new files and preserves existing object identity', () => {
    const existingFile = { name: 'a.txt', type: 'file' }
    const existingDir = { name: 'src', type: 'directory', loaded: true, children: [{ name: 'index.js', type: 'file' }] }
    const tree = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [existingDir, existingFile],
    }

    const incoming = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [
            { name: 'src', type: 'directory', loaded: true, children: [{ name: 'index.js', type: 'file' }, { name: 'new.js', type: 'file' }] },
            { name: 'a.txt', type: 'file' },
            { name: 'b.txt', type: 'file' },
        ],
    }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, true)
    assert.equal(tree.children[0], existingDir)
    assert.equal(tree.children[1], existingFile)
    assert.equal(tree.children[2].name, 'b.txt')
    assert.deepEqual(existingDir.children.map(c => c.name), ['index.js', 'new.js'])
})

test('mergeTreeIntoNode returns false and leaves arrays untouched when unchanged', () => {
    const children = [{ name: 'a.txt', type: 'file' }]
    const tree = { name: 'root', type: 'directory', loaded: true, children }
    const incoming = { name: 'root', type: 'directory', loaded: true, children: [{ name: 'a.txt', type: 'file' }] }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, false)
    assert.equal(tree.children, children)
})

test('mergeTreeIntoNode preserves already-loaded subtree when incoming node is a stub', () => {
    const deepChild = { name: 'deep.txt', type: 'file' }
    const expandedDir = { name: 'deep', type: 'directory', loaded: true, children: [deepChild] }
    const tree = { name: 'root', type: 'directory', loaded: true, children: [expandedDir] }
    const incoming = { name: 'root', type: 'directory', loaded: true, children: [{ name: 'deep', type: 'directory', loaded: false }] }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, false)
    assert.equal(tree.children[0], expandedDir)
    assert.equal(tree.children[0].loaded, true)
    assert.equal(tree.children[0].children[0], deepChild)
})

test('mergeTreeIntoNode upgrades a stub node when incoming is loaded', () => {
    const stubDir = { name: 'sub', type: 'directory', loaded: false }
    const tree = { name: 'root', type: 'directory', loaded: true, children: [stubDir] }
    const incoming = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [{ name: 'sub', type: 'directory', loaded: true, children: [{ name: 'hello.txt', type: 'file' }] }],
    }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, true)
    assert.equal(tree.children[0].loaded, true)
    assert.deepEqual(tree.children[0].children, [{ name: 'hello.txt', type: 'file' }])
})

test('mergeTreeIntoNode removes deleted entries', () => {
    const tree = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [{ name: 'old.txt', type: 'file' }, { name: 'keep.txt', type: 'file' }],
    }
    const incoming = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [{ name: 'keep.txt', type: 'file' }],
    }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, true)
    assert.deepEqual(tree.children.map(c => c.name), ['keep.txt'])
})

test('mergeTreeIntoNode replaces entry when name matches but type changes', () => {
    const oldNode = { name: 'foo', type: 'file' }
    const tree = { name: 'root', type: 'directory', loaded: true, children: [oldNode] }
    const incoming = {
        name: 'root',
        type: 'directory',
        loaded: true,
        children: [{ name: 'foo', type: 'directory', loaded: true, children: [] }],
    }

    const changed = mergeTreeIntoNode(tree, incoming)
    assert.equal(changed, true)
    assert.equal(tree.children[0].type, 'directory')
    assert.notEqual(tree.children[0], oldNode)
})
