"""Coalesce layout only inside synchronous native bulk inventory clears.

Keep card destruction, listeners and per-item events in the native methods.
No frame callbacks, packet handling or item-model changes are introduced.
"""
import struct

from avm_codegen import Compiler


SOURCE = '''
def align():
    if this.__ilClearing:
        this.__ilDirty = True
        return
    return this.__ilAlignOrig()

def begin_all():
    bag = this
    previous = bag.__ilClearing
    bag.__ilClearing = True

def begin_bag(target):
    bag = this.slots[target.id]
    if not bag or not bag.__ilAlignOrig:
        return this.__ilClearBagOrig(target)
    previous = bag.__ilClearing
    bag.__ilClearing = True

def clear_all():
    this.__ilRemoveAllOrig()

def clear_bag(target):
    this.__ilClearBagOrig(target)

def finish():
    bag.__ilClearing = previous
    if not previous and bag.__ilDirty:
        bag.__ilDirty = False
        bag.align()
'''


def patches(Asm, undef):
    bodies = {name: (args, body) for name, args, body
              in Compiler(Asm, undef).functions(SOURCE)}

    def batch(begin, native):
        args, prefix = bodies[begin]
        out = Asm()
        out.parts.append(prefix.assemble())
        body = bodies[native][1].assemble()
        final = bodies['finish'][1].assemble()
        # Native removal can throw. Always restore the per-container flag,
        # flush any partial clear and propagate the original failure.
        header = bytes((2,)) + struct.pack('<HHH', len(body), 0, len(final)) + b'unused\0'
        out.parts.append(b'\x8f' + struct.pack('<H', len(header)) + header + body + final)
        return args, out

    return dict(wraps=(
        (('gpui', 'BagInterface'), 'align', '__ilAlignOrig', *bodies['align']),
        (('gpui', 'BagInterface'), 'removeAllItems', '__ilRemoveAllOrig',
         *batch('begin_all', 'clear_all')),
        (('gpui', 'StaffInterface'), 'clearBag', '__ilClearBagOrig',
         *batch('begin_bag', 'clear_bag')),
    ))
