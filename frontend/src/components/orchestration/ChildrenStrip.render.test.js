import test from 'node:test'
import assert from 'node:assert/strict'
import { h, nextTick, reactive } from 'vue'
import { compileComponent, descendants, makeRenderer } from '../../../tests/helpers/scrollerComponentHarness.js'
import { updateDirectChildren, visibleChildParent, visibleDirectChild } from '../../utils/directChildren.js'
import { sessionRouteLocation } from '../../utils/sessionRoute.js'
import * as view from '../../utils/orchestrationView.js'

test('the strip tracks visible direct membership and renders live chip details', async () => {
    const index = reactive(new Map())
    const sessions = reactive({})
    const processes = reactive({})
    const settings = reactive({ areCostsShown: true })
    const put = (id, fields) => {
        const before = visibleChildParent(sessions[id])
        sessions[id] = { id, project_id: 'other', ...sessions[id], ...fields }
        updateDirectChildren(index, id, before, visibleChildParent(sessions[id]))
    }
    const store = {
        getDirectChildIds: id => index.get(id),
        getSession: id => sessions[id],
        getProcessState: id => processes[id],
    }
    const route = { name: 'projects-session', params: { projectId: 'p', sessionId: 'root' }, query: { workspace: 'w' } }
    const common = {
        '../../stores/data': { useDataStore: () => store },
        'vue-router': { useRoute: () => route },
        '../../utils/sessionRoute': { sessionRouteLocation },
    }
    const Chip = compileComponent(new URL('./ChildSessionChip.vue', import.meta.url), {
        ...common,
        '../../stores/settings': { useSettingsStore: () => settings },
        '../../utils/orchestrationView': view,
        '../ui/CostDisplay.vue': compileComponent(new URL('../ui/CostDisplay.vue', import.meta.url)),
        '../ui/ProviderIcon.vue': { props: ['provider'], setup: props => () => h('i', { provider: props.provider }) },
    })
    const Strip = compileComponent(new URL('./ChildrenStrip.vue', import.meta.url), {
        ...common, './ChildSessionChip.vue': Chip,
    })
    const { renderer, root } = makeRenderer()
    const app = renderer.createApp(Strip, { sessionId: 'root', projectId: 'p' })
    app.component('RouterLink', {
        props: ['to'],
        setup: (props, { slots }) => () => h('a', { to: props.to }, slots.default()),
    })
    app.mount(root)
    const find = type => descendants(root, node => node.type === type)
    const chip = () => find('a')[0]
    const hasText = text => descendants(root, node => node.text === text).length > 0
    try {
        put('nested', { spawned_by: 'child' })
        put('hidden', { spawned_by: 'root', hidden: true })
        await nextTick()
        assert.equal(find('nav').length, 0)
        assert.equal(visibleDirectChild(sessions.hidden, 'root'), false)
        assert.equal(visibleDirectChild(sessions.nested, 'root'), false)

        put('child', { spawned_by: 'root', tree_detached: true, title: 'Worker', provider: 'codex', total_cost: 0 })
        await nextTick()
        assert.equal(visibleDirectChild(sessions.child, 'root'), true)
        assert.equal(find('a').length, 2)
        assert.deepEqual(chip().props.to.params, { projectId: 'other', sessionId: 'child' })
        assert.equal(find('a')[1].props.to.name, 'projects-session-orchestration')
        assert.deepEqual(find('a')[1].props.to.query, { workspace: 'w' })
        assert.equal(find('i')[0].props.provider, 'codex')
        assert.equal(hasText('Worker'), true)
        assert.equal(hasText('0.00'), false)

        const membership = index.get('root')
        put('child', { total_cost: 1.25, annotations: { status: 'working' } })
        processes.child = { state: 'assistant_turn' }
        await nextTick()
        assert.equal(index.get('root'), membership)
        assert.equal(hasText('1.25'), true)
        assert.equal(hasText('working'), true)
        assert.equal(descendants(chip(), node => node.props['aria-label'] === 'Assistant turn').length, 1)

        settings.areCostsShown = false
        await nextTick()
        assert.equal(hasText('1.25'), false)
        put('child', { hidden: true })
        await nextTick()
        assert.equal(find('nav').length, 0)
        put('child', { hidden: false })
        await nextTick()
        assert.equal(find('nav').length, 1)
        updateDirectChildren(index, 'child', 'root', null)
        await nextTick()
        assert.equal(find('nav').length, 0)
    } finally {
        app.unmount()
    }
})
