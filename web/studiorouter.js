import { app } from '../../scripts/app.js'

const NODES = ['StudioRouterVideo', 'StudioRouterImage', 'StudioRouterAudio']

function keyLink() {
  const a = document.createElement('a')
  a.href = 'https://studiorouter.com/dashboard#keys'
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  a.textContent = 'studiorouter.com/dashboard'
  return a
}

// When ComfyUI opens a saved workflow, it connects the links first and chooses the saved task after that, which drops
// some links to lists of images, videos and sounds (seen in 0.50). So note a node's links before, and connect the
// missing ones again when everything is loaded.
const savedLinks = new WeakMap()

function noteLinks(node) {
  const configure = node.configure
  node.configure = function (info, ...rest) {
    const links = []
    for (const { name, link } of info?.inputs ?? []) {
      const found = link == null ? null : this.graph?.links.get(link)
      if (found) links.push({ name, from: found.origin_id, slot: found.origin_slot })
    }
    savedLinks.set(this, links)
    return configure.call(this, info, ...rest)
  }
}

function reconnect(node) {
  for (const { name, from, slot } of savedLinks.get(node) ?? []) {
    const at = node.inputs.findIndex((input) => input.name === name)
    if (at < 0 || node.inputs[at].link != null) continue
    const subgraphInput = node.graph.inputNode
    if (subgraphInput?.id === from) subgraphInput.slots[slot]?.connect(node.inputs[at], node)
    else node.graph.getNodeById(from)?.connect(slot, node, at)
  }
  savedLinks.delete(node)
}

app.registerExtension({
  name: 'StudioRouter',
  nodeCreated(node) {
    if (NODES.includes(node.comfyClass)) noteLinks(node)
  },
  loadedGraphNode(node) {
    if (NODES.includes(node.comfyClass)) reconnect(node)
  },
  // The API key is saved with ComfyUI's own settings on the computer it runs on (user/default/comfy.settings.json),
  // never in a workflow.
  settings: [
    {
      id: 'StudioRouter.ApiKey',
      category: ['Studio Router', 'Account', 'API key'],
      name: 'API key',
      tooltip: 'Used by the Studio Router nodes. Saved in the settings of this ComfyUI, not in workflows.',
      type: 'text',
      sortOrder: 100,
      defaultValue: '',
      attrs: { type: 'password', autocomplete: 'off', spellcheck: false }
    },
    {
      id: 'StudioRouter.GetKey',
      category: ['Studio Router', 'Account', 'Get a key'],
      name: 'Create a key',
      type: keyLink,
      sortOrder: 50,
      defaultValue: ''
    }
  ]
})
