"""Yield between batches of the initial string table, publishing one update."""
from avm_codegen import Compiler


# Flash enumerates XML child arrays backwards. Keep the same event order
# and native SCString objects. Only plain text bypasses XML serialization.
SOURCE = '''
def parse(doc):
    nodes = doc.firstChild.childNodes
    if this.__stringsPending:
        this.__stringsPending.queue.push(doc)
        return
    if not nodes or len(nodes) < __THRESHOLD__:
        return this.__stringsParseOrig(doc)
    batch = {"nodes": nodes, "left": len(nodes), "data": [], "queue": []}
    this.__stringsPending = batch
    this.__stringsStep()

def step():
    batch = this.__stringsPending
    if not batch:
        return
    if batch.timer:
        clearInterval(batch.timer)
        batch.timer = None
    nodes = batch.nodes
    data = batch.data
    collection = this.stringCollection
    end = Math.max(0, batch.left - __BATCH_SIZE__)
    i = batch.left
    while i > end:
        i = i - 1
        node = nodes[i]
        key = Number(node.attributes.id)
        child = node.firstChild
        if child and child.nodeType == 3 and not child.nextSibling and child.nodeValue.indexOf("&") < 0:
            text = child.nodeValue
        else:
            text = mx.utils.XMLString.unescape(node.childNodes.join(""))
        item = new(lol.utils.SCString, key, text)
        collection[key] = item
        data.push(item)
    batch.left = i
    if i:
        batch.timer = setInterval(this, "__stringsStep", 1)
    else:
        this.__stringsPending = None
        this.dispatchEvent({"type": "update", "data": data})
        while len(batch.queue):
            this.parse(batch.queue.shift())
'''


def patches(Asm, undef, *, threshold=2048, batch_size=1600):
    source = SOURCE.replace('__THRESHOLD__', str(threshold)).replace('__BATCH_SIZE__', str(batch_size))
    functions = Compiler(Asm, undef).functions(source)
    path = ('utils', 'StringCollector')
    return ((path, 'parse', '__stringsParseOrig', *functions[0][1:]),
            (path, '__stringsStep', '__stringsStepOrig', *functions[1][1:]))
