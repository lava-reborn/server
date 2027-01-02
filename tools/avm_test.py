"""Small AVM1 executor shared by emitted hotkey and medicine regression tests.

Only the instructions these patches emit are supported. This executes the
assembled bytecode, not a second Python implementation of the game rule.
It models key state and UI objects, not Windows focus or Flash rendering.
"""
import struct


class Arr(list):
    """AVM arrays also carry named properties such as code16."""

    def push(self, value):
        self.append(value)
        return len(self)

    def slice(self):
        return Arr(self)

    def sortOn(self, field, flags=0):
        convert = float if flags & 16 else str
        self.sort(key=lambda row: convert(row.get(field)), reverse=bool(flags & 2))

    def join(self, separator=","):
        return separator.join("" if value is None else str(value) for value in self)

    def shift(self):
        return self.pop(0) if self else None

    def unshift(self, value):
        self.insert(0, value)
        return len(self)

    def splice(self, start, count, *items):
        start, count = int(start), int(count)
        removed = self[start:start + count]
        self[start:start + count] = items
        return Arr(removed)


def get(obj, key):
    if obj is None:
        return None
    if key == 'apply' and (isinstance(obj, Function) or callable(obj)):
        return lambda target, args: obj.invoke(target, args) if isinstance(obj, Function) else obj(*args)
    if isinstance(obj, dict):
        return obj.get(key)
    if isinstance(obj, list):
        if key == "length":
            return len(obj)
        if isinstance(key, int) or (isinstance(key, float) and key.is_integer()) or str(key).isdigit():
            return obj[int(key)] if 0 <= int(key) < len(obj) else None
    if isinstance(obj, str) and key == 'length':
        return len(obj)
    if isinstance(obj, str) and key == 'charCodeAt':
        return lambda index: ord(obj[index])
    if isinstance(obj, str) and key == 'substring':
        return lambda start, end=None: obj[start:end]
    if isinstance(obj, str) and key == 'indexOf':
        return obj.find
    if isinstance(obj, str) and key == 'split':
        def split(separator):
            parts = obj.split(separator)
            # Plain Python strings need AVM array methods. Specialized test
            # strings already supply them; keep their array type and hooks.
            return Arr(parts) if type(parts) is list else parts
        return split
    if isinstance(obj, str) and key == 'toLowerCase':
        return obj.lower
    return getattr(obj, str(key), None)


class Function:
    def __init__(self, params, body, closure):
        self.params, self.body, self.closure = params, body, closure.copy()

    def invoke(self, target, args):
        scope = dict(self.closure, this=target, arguments=Arr(args))
        scope.update(zip(self.params,args))
        return execute(self.body,scope)


def execute(code, env, registers=None):
    if registers is None:
        registers = {}
    stack, at = [], 0
    instructions = 0
    while at < len(code):
        instructions += 1
        if instructions > 100000:
            raise AssertionError("AVM test exceeded its instruction budget")
        op = code[at]
        at += 1
        payload = b""
        if op >= 128:
            size, = struct.unpack_from("<H", code, at)
            at += 2
            payload = code[at:at + size]
            at += size
        if op == 0x96:  # Push
            i = 0
            while i < len(payload):
                kind = payload[i]
                i += 1
                if kind == 0:
                    end = payload.index(b"\0", i)
                    stack.append(payload[i:end].decode())
                    i = end + 1
                elif kind in (2, 3):
                    stack.append(None)
                elif kind == 4:
                    stack.append(registers.get(payload[i]))
                    i += 1
                elif kind == 5:
                    stack.append(bool(payload[i]))
                    i += 1
                elif kind == 7:
                    stack.append(struct.unpack_from("<i", payload, i)[0])
                    i += 4
                else:
                    raise AssertionError(kind)
        elif op == 0x87:  # StoreRegister leaves the value on the stack.
            registers[payload[0]] = stack[-1]
        elif op == 0x1C:  # GetVariable
            stack.append(env.get(stack.pop()))
        elif op == 0x34:  # GetTime
            stack.append(env['getTimer']())
        elif op == 0x4E:  # GetMember
            key, obj = stack.pop(), stack.pop()
            stack.append(get(obj, key))
        elif op == 0x4F:  # SetMember
            value, key, obj = stack.pop(), stack.pop(), stack.pop()
            if isinstance(obj, dict):
                obj[key] = value
            elif isinstance(obj, list) and (str(key).isdigit() or
                                           isinstance(key, float) and key >= 0 and key.is_integer()):
                index = int(key)
                if index >= len(obj):
                    obj.extend([None] * (index + 1 - len(obj)))
                obj[index] = value
            else:
                setattr(obj, str(key), value)
        elif op == 0x3A:  # Delete
            key, obj = stack.pop(), stack.pop()
            if isinstance(obj, dict):
                obj.pop(key, None)
            elif hasattr(obj, str(key)):
                delattr(obj, str(key))
            stack.append(True)
        elif op == 0x3C:  # DefineLocal
            value, key = stack.pop(), stack.pop()
            env[key] = value
        elif op in (0x52, 0x3D, 0x53, 0x40):  # CallMethod / CallFunction / NewMethod
            name = stack.pop()
            obj = stack.pop() if op in (0x52, 0x53) else env
            count = stack.pop()
            args = [stack.pop() for _ in range(count)]
            fn = get(obj,name)
            stack.append(fn.invoke(obj,args) if isinstance(fn,Function) else fn(*args))
        elif op == 0x42:  # InitArray
            count = stack.pop()
            stack.append(Arr(stack.pop() for _ in range(count)))
        elif op == 0x43:  # InitObject
            count = stack.pop()
            result = {}
            for _ in range(count):
                value, key = stack.pop(), stack.pop()
                result[key] = value
            stack.append(result)
        elif op in (0x9B, 0x8E):  # DefineFunction, DefineFunction2
            end = payload.index(b"\0")
            name = payload[:end].decode()
            count, = struct.unpack_from("<H",payload,end+1)
            pos,params = end+3,[]
            if op == 0x8E:
                assert payload[pos + 1:pos + 3] == b'\0\0'
                pos += 3
            for _ in range(count):
                if op == 0x8E:
                    assert payload[pos] == 0
                    pos += 1
                stop = payload.index(b"\0",pos)
                params.append(payload[pos:stop].decode());pos=stop+1
            size, = struct.unpack_from("<H",payload,pos)
            fn = Function(params,code[at:at+size],env)
            at += size
            if name: env[name]=fn
            else: stack.append(fn)
        elif op == 0x4C:
            stack.append(stack[-1])
        elif op == 0x4D:  # StackSwap
            stack[-2], stack[-1] = stack[-1], stack[-2]
        elif op == 0x55:  # Enumerate2: sparse property keys and a null sentinel.
            obj = stack.pop()
            stack.append(None)
            stack.extend(list(obj) if isinstance(obj, dict) else
                         [str(i) for i, value in enumerate(obj) if value is not None])
        elif op == 0x44:
            v = stack.pop()
            stack.append('undefined' if v is None else 'boolean' if isinstance(v, bool)
                         else 'number' if isinstance(v, (int, float)) else 'string'
                         if isinstance(v, str) else 'object')
        elif op == 0x8F:
            flags = payload[0]
            size, catch_size, finally_size = struct.unpack_from('<HHH', payload, 1)
            start = payload.index(b'\0', 7) + 1
            assert start == len(payload), 'ActionTry header excludes its code blocks'
            blocks = code[at:at + size + catch_size + finally_size]
            at += len(blocks)
            try:
                execute(blocks[:size], env, registers)
            except Exception:
                if not flags & 1:
                    raise
                execute(blocks[size:size + catch_size], env, registers)
            finally:
                if flags & 2:
                    execute(blocks[size + catch_size:], env, registers)
        elif op == 0x49:  # Equals2
            b, a = stack.pop(), stack.pop()
            stack.append(a == b)
        elif op == 0x12:  # Not
            stack.append(not stack.pop())
        elif op == 0x17:  # Pop
            stack.pop()
        elif op in (0x0B, 0x0C, 0x0D, 0x3F, 0x47, 0x48):  # Subtract / Multiply / Add2 / Less2
            b, a = stack.pop(), stack.pop()
            if op == 0x0B:
                stack.append(a - b)
            elif op == 0x0C:
                stack.append(a * b)
            elif op == 0x0D:
                stack.append(a / b)
            elif op == 0x3F:
                stack.append(a % b)
            elif op == 0x48:
                stack.append(a < b)
            else:
                stack.append(str(a) + str(b) if isinstance(a, str) or isinstance(b, str) else a + b)
        elif op == 0x9D:  # If
            if stack.pop():
                at += struct.unpack("<h", payload)[0]
        elif op == 0x3E:  # Return
            result = stack.pop()
            assert not stack, stack
            return result
        else:
            raise AssertionError(hex(op))
    assert not stack, stack
