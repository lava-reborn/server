"""One deferred input after committed firing, before native action side effects."""
from avm_codegen import Compiler

SOURCE = '''
def __bfCanFire():
    gamer = lol.core.Master.getInstance().gamer
    gun = gamer.equipment.primaryItem
    if gun and gun.__className == "FireArm" and gun.ammo_count == 0:
        return gamer.apManager.ap >= gun.getAP(lol.core.objects.Item.LOAD)
    return this.__bfCanFireOrig()

def __bfReloadSlot(equip, gun):
    if equip.primaryItem == gun:
        return "primary"
    if equip.secondaryItem == gun:
        return "secondary"
    if gun.oID != None and equip.bag.getItem(gun.oID) == gun:
        return "bag"
    return None

def __bfSendReload(equip, gun, ammo):
    # Native loadFireArm installs its listener before canUse and XMC.Send.
    # Only a successfully sent request sets the acknowledgement latch.
    previous = equip.tryLoading
    equip.__bfEquipLoadOrig(gun, ammo)
    if equip.tryLoading and equip.tryLoading != previous and not equip.gamer.itemActivator.coolDownBlock:
        equip.gamer.removeEventListener("useAck", equip, equip.firearmLoaded)
        equip.tryLoading = None

def __bfWeaponCommand(equip, method, args):
    # Both native methods register useAck before attempting a local send.
    equip[method].apply(equip, args)
    if not equip.gamer.itemActivator.coolDownBlock:
        if method == "__bfEquipUnloadOrig":
            equip.gamer.removeEventListener("useAck", equip, equip.firearmUnLoaded)
            equip.tryUnloading = None
        else:
            equip.gamer.removeEventListener("useAck", equip, equip.applyChangeFireMode)
            equip.tryMode = equip.primaryItem.cur_mode

def __bfQueueAfterAck(pending, activator):
    _global.__bfCancelPending()
    # Stale-input limit, never a delay. A matching ACK wakes the input.
    pending.expires = getTimer() + 3000
    _global.__bfPendingInput = pending
    if activator.coolDownBlock:
        pending.waitFor = activator
    else:
        _global.__bfScheduleInput()

def __bfHoldControl(owner, method, args, activator):
    master = lol.core.Master.getInstance()
    gamer = master.gamer
    equip = gamer.equipment
    if master.currentLocation == None or activator != gamer.itemActivator or (owner != equip and owner != activator):
        return
    gun = equip.primaryItem
    pending = {"owner":owner, "method":method, "args":args, "location":master.currentLocation, "control":activator}
    if method == "__bfEquipUnloadOrig":
        pending.gun = args[0]
        pending.slot = _global.__bfReloadSlot(equip, pending.gun)
        if not pending.slot:
            return
    elif method == "__bfEquipModeOrig" or method == "__bfRequestFireOrig":
        if not gun or (method == "__bfRequestFireOrig" and not gun.ammo_count):
            return
        pending.gun = gun
        pending.slot = "primary"
    if method != "__bfRequestFireOrig" and gamer.acManager:
        gamer.acManager.autoFireTargetDead()
    _global.__bfMoveIntent = None
    _global.__bfQueueAfterAck(pending, activator)

def __bfBreakAction():
    # The native timeout, movement stop and death also release the latch.
    # Only the matching native confirmation can advance a queued action.
    pending = _global.__bfPendingInput
    this.__bfBreakActionOrig()
    if pending and pending.waitFor == this:
        if this.__bfConfirming == pending:
            pending.waitFor = None
        else:
            _global.__bfCancelPending()

def __bfItemResult(owner, method, obj, confirmed):
    pending = _global.__bfPendingInput
    if confirmed and pending and pending.waitFor == owner and owner.coolDownBlock:
        owner.__bfConfirming = pending
    owner[method].apply(owner, [obj])
    ready = owner.__bfConfirming
    owner.__bfConfirming = None
    # Finish native AP accounting, event dispatch and inventory updates first.
    # The installed action ACK wrapper unlocks an accepted replacement
    # before faShot. Do not lose that confirmation while waiting for a pose.
    if ready and ready == _global.__bfPendingInput and not owner.coolDownBlock:
        ready.waitFor = None
        _global.__bfScheduleInput()

def __bfUseAck(obj):
    if _global.__bfPendingInput.waitFor != this:
        return this.__bfUseAckOrig(obj)
    if obj.param.res != 0:
        _global.__bfCancelPending()
        return this.__bfUseAckOrig(obj)
    _global.__bfItemResult(this, "__bfUseAckOrig", obj, obj.param.res == 0)

def __bfFireAck(obj):
    if _global.__bfPendingInput.waitFor != this:
        return this.__bfFireAckOrig(obj)
    _global.__bfItemResult(this, "__bfFireAckOrig", obj, not obj.param.id and obj.param.status and this.useFireArm and this.useType == lol.core.objects.Item.FIRE)

def __bfMeleeAck(obj):
    if _global.__bfPendingInput.waitFor != this:
        return this.__bfMeleeAckOrig(obj)
    _global.__bfItemResult(this, "__bfMeleeAckOrig", obj, not obj.param.id and this.useType == lol.core.objects.Item.FIRE)

def __bfHoldReload(equip, gun, ammo):
    # loadFireArm registers a useAck listener before ItemActivator can
    # refuse a blocked send. Keep one intent without changing useType.
    activator = equip.gamer.itemActivator
    if not activator or (not activator.coolDownBlock and not _global.__bfWaiting(False)):
        return False
    if activator.coolDownBlock and activator.useType == lol.core.objects.Item.LOAD:
        return True
    master = lol.core.Master.getInstance()
    slot = _global.__bfReloadSlot(equip, gun)
    if master.currentLocation != None and master.gamer.equipment == equip and slot and (ammo or slot == "primary"):
        # Preserve the normal recovery queue's cancellation of repeat fire.
        if not activator.coolDownBlock and master.gamer.acManager:
            master.gamer.acManager.autoFireTargetDead()
        _global.__bfMoveIntent = None
        pending = {"owner":equip, "method":"loadPrimary", "args":[], "location":master.currentLocation, "reloadGun":gun, "reloadSlot":slot}
        if ammo:
            pending.method = "__bfEquipLoadOrig"
            pending.args = [gun, ammo]
        _global.__bfQueueAfterAck(pending, activator)
    return True

def __bfReload(gun):
    # The ammoType getter hides the server type at zero rounds. The last
    # stack may have disappeared, so resolve by type in the current bag.
    preferred = gun.ammo_type or gun.__lastAmmoType
    stacks = this.bag.getItems()
    choice = None
    fallback = None
    locked = 0
    i = 0
    while i < len(stacks):
        ammo = stacks[i]
        i = i + 1
        if ammo and ammo.__className == "Ammo" and ammo.size != 0 and gun.compare(ammo):
            same = ammo.typeID == preferred
            if same or gun.ammo_count == 0:
                premium = ammo.getProp("premium")
                if premium and premium > this.gamer.premium:
                    if same:
                        lol.utils.ErrorReport.callReport(0, 1001 + Number(premium))
                        return
                    locked = premium
                elif same:
                    if not choice or ammo.size > choice.size:
                        choice = ammo
                elif not fallback:
                    fallback = ammo
    if choice or fallback:
        if _global.__bfHoldReload(this, gun, None):
            return
        this.loadFireArm(gun, choice or fallback)
    elif locked:
        lol.utils.ErrorReport.callReport(0, 1001 + Number(locked))

def __bfCancelPending():
    if _global.__bfInputTimer:
        clearInterval(_global.__bfInputTimer)
    _global.__bfInputTimer = None
    _global.__bfInputTimerAt = None
    _global.__bfPendingInput = None

def __bfClearInput():
    _global.__bfCancelPending()
    _global.__bfSwap = None
    _global.__bfRecoveryUntil = 0
    _global.__bfNoRecovery = False
    _global.__bfOwnerFigure = None
    _global.__bfMoveIntent = None
    _global.__bfObservedFigure = None

def __bfWaiting(serverOnly):
    now = getTimer()
    serverWaiting = _global.__bfRecoveryUntil and now < _global.__bfRecoveryUntil
    figure = _global.__bfOwnerFigure
    if figure and (figure.behavior == "fire" or figure.behavior == "fire_out") and figure.onEnterFrame and figure.animationEnabled != False and figure.isActive != False and figure.is_default != True:
        if figure.__bfBursts and len(figure.__bfBursts) > 0 and figure.__bfBursts[0].got > 0:
            bundle = figure.__bfBursts[0]
            if _global.__bfNoRecovery and not serverWaiting:
                # The impact is committed. Remaining animation is cosmetic;
                # the next action still has its own server aim/strike timer.
                _global.__bfObservedFigure = None
                return False
            if serverOnly and not bundle.melee:
                # A follow-up shot or movement follows the server deadline.
                # Native playback is cosmetic and is never fast-forwarded.
                _global.__bfObservedFigure = None
                return serverWaiting
            if bundle.melee and figure.behavior == "fire_out":
                # A blade's lowering is cosmetic, as before serialization.
                # Its committed swing must still meet the server deadline.
                _global.__bfObservedFigure = None
                return serverWaiting
            observed = _global.__bfObservedFigure
            if not observed or observed.figure != figure or observed.bundle != bundle or observed.frame != figure.currentFrameNumber or observed.got != bundle.got or now < observed.at:
                observed = {"figure":figure, "bundle":bundle, "frame":figure.currentFrameNumber, "got":bundle.got, "at":now}
                _global.__bfObservedFigure = observed
            # Normal completion still releases immediately via nextSequence.
            # Only a full second with NO frame/bullet progress may escape a
            # broken visual wait, and never before the authoritative floor.
            return serverWaiting or now - observed.at < 1000
    _global.__bfObservedFigure = None
    if serverWaiting:
        return True
    return False

def __bfScheduleInput():
    now = getTimer()
    due = now + 10
    if _global.__bfPendingInput.waitFor:
        return
    if _global.__bfRecoveryUntil and _global.__bfRecoveryUntil > now:
        # No visual change can release a command before the server deadline.
        due = _global.__bfRecoveryUntil
    elif _global.__bfObservedFigure:
        # nextSequence releases immediately. Only sample stalled playback
        # once per nominal 25 fps frame as a fallback.
        due = now + 40
    if _global.__bfInputTimer:
        if _global.__bfInputTimerAt == due or (_global.__bfObservedFigure and _global.__bfInputTimerAt <= due):
            return
        clearInterval(_global.__bfInputTimer)
    _global.__bfInputTimerAt = due
    _global.__bfInputTimer = setInterval(_global.__bfDrainInput, Math.max(1, due - now))

def __bfDefer(owner, method, args):
    if not _global.__bfWaiting(method == "__bfRequestFireOrig" or method == "__bfRequestMoveOrig"):
        figure = _global.__bfOwnerFigure
        if method != "__bfRequestFireOrig" and figure and figure.__bfScene:
            if figure.__bfBursts and len(figure.__bfBursts) > 0 and figure.__bfBursts[0].got > 0:
                _global.__bfVisualFlush(figure.__bfScene, figure, False)
        _global.__bfCancelPending()
        _global.__bfObservedFigure = None
        return False
    master = lol.core.Master.getInstance()
    if method != "__bfRequestFireOrig" and method != "__bfRequestStrikeOrig":
        if master.gamer.acManager:
            master.gamer.acManager.autoFireTargetDead()
    _global.__bfPendingInput = {"owner":owner, "method":method, "args":args, "location":master.currentLocation}
    _global.__bfScheduleInput()
    return True

def __bfDrainInput():
    # setInterval is available in the native client; clear it before handling
    # the callback so each authoritative deadline acts as a single wake-up.
    if _global.__bfInputTimer:
        clearInterval(_global.__bfInputTimer)
    _global.__bfInputTimer = None
    _global.__bfInputTimerAt = None
    pending = _global.__bfPendingInput
    if not pending or pending.waitFor:
        return
    master = lol.core.Master.getInstance()
    if (pending.method == "__bfRequestSwapOrig" or pending.method == "changeWeapon") and _global.__bfSwapBlocked(master):
        _global.__bfCancelPending()
        return
    if master.currentLocation != pending.location:
        _global.__bfClearInput()
        return
    if pending.control:
        equip = master.gamer.equipment
        if pending.control != master.gamer.itemActivator or (pending.owner != equip and pending.owner != pending.control) or getTimer() >= pending.expires:
            _global.__bfCancelPending()
            return
        if pending.gun and _global.__bfReloadSlot(equip, pending.gun) != pending.slot:
            _global.__bfCancelPending()
            return
        if pending.method == "__bfRequestFireOrig" and not pending.gun.ammo_count:
            _global.__bfCancelPending()
            return
    if pending.reloadGun:
        # Keep only intent. loadPrimary will read current stacks after the ACK.
        equip = master.gamer.equipment
        if equip != pending.owner or _global.__bfReloadSlot(equip, pending.reloadGun) != pending.reloadSlot or getTimer() >= pending.expires:
            _global.__bfCancelPending()
            return
        activator = master.gamer.itemActivator
        if activator.coolDownBlock:
            _global.__bfCancelPending()
            return
        if pending.method == "__bfEquipLoadOrig":
            # Never substitute a different stack chosen via the context menu.
            ammo = pending.args[1]
            if equip.bag.getItem(ammo.oID) != ammo or ammo.size == 0 or not pending.reloadGun.compare(ammo):
                _global.__bfCancelPending()
                return
    if pending.emptyGun:
        # A late acknowledgement must never turn a reload into a shot.
        if pending.emptyGun != master.gamer.equipment.primaryItem or pending.emptyGun.ammo_count != 0:
            _global.__bfCancelPending()
            return
        if pending.owner.coolDownBlock or getTimer() >= pending.expires:
            _global.__bfCancelPending()
            return
    if _global.__bfWaiting(pending.method == "__bfRequestFireOrig" or pending.method == "__bfRequestMoveOrig"):
        _global.__bfScheduleInput()
        return
    _global.__bfPendingInput = None
    _global.__bfObservedFigure = None
    figure = _global.__bfOwnerFigure
    if pending.method != "__bfRequestFireOrig" and figure and figure.__bfBursts and len(figure.__bfBursts) > 0:
        _global.__bfVisualFlush(figure.__bfScene, figure, False)
    if pending.method == "__bfEquipLoadOrig":
        return _global.__bfSendReload(pending.owner, pending.args[0], pending.args[1])
    # Recheck the latch after visual recovery as well as on the initial click.
    if pending.owner.coolDownBlock or (pending.owner == master.gamer.equipment and pending.method != "__bfRequestSwapOrig" and master.gamer.itemActivator.coolDownBlock):
        return
    if pending.method == "__bfEquipUnloadOrig" or pending.method == "__bfEquipModeOrig":
        return _global.__bfWeaponCommand(pending.owner, pending.method, pending.args)
    pending.owner[pending.method].apply(pending.owner, pending.args)

def __bfRecovery(obj):
    p = obj.param
    if not p.id and p.recovery_ms == 0:
        _global.__bfNoRecovery = True
        _global.__bfRecoveryUntil = 0
        _global.__bfObservedFigure = None
    if not p.id and p.recovery_ms and p.recovery_ms > 0:
        _global.__bfNoRecovery = False
        until = getTimer() + p.recovery_ms
        _global.__bfRecoveryUntil = Math.max(_global.__bfRecoveryUntil or 0, until)
        _global.__bfObservedFigure = None
        pending = _global.__bfPendingInput
        if pending:
            _global.__bfWaiting(pending.method == "__bfRequestFireOrig" or pending.method == "__bfRequestMoveOrig")
            _global.__bfScheduleInput()

def __bfRecoveryNotify(cmd):
    _global.__bfQuietHit = (cmd.messID == "faHit" or cmd.messID == "caHit") and cmd.params.no_war
    if cmd.messID == "faShot" or cmd.messID == "caHit" or cmd.messID == "caMiss" or cmd.messID == "breakMv":
        # Foreign actions still reach the scene, but cannot release our input.
        if not cmd.params.id:
            _global.__bfRecovery({"param":cmd.params})
    this.__bfRecoveryNotifyOrig(cmd)
    _global.__bfQuietHit = False
    if cmd.messID == "userMove" and not cmd.params.id and cmd.params.path and len(cmd.params.path) > 1:
        # The route has been accepted. Do not wait for the first position
        # tick to release a finished burst, even if its victim just died.
        figure = _global.__bfOwnerFigure
        if figure and figure.__bfScene and figure.__bfScene.currentLocation == lol.core.Master.getInstance().currentLocation:
            bundle = figure.__bfIncoming
            if bundle and not bundle.melee and bundle.got >= bundle.expected and (figure.behavior == "fire" or figure.behavior == "fire_out"):
                _global.__bfVisualFlush(figure.__bfScene, figure, False)
                figure.behavior = "run"

def __bfExitTimer():
    if not _global.__bfQuietHit:
        this.__bfExitTimerOrig()

def __bfRetryMove(obj):
    # Native refusal consumes the original movement callback before any retry.
    this.__bfRetryMoveOrig(obj)
    p = obj.param
    intent = _global.__bfMoveIntent
    master = lol.core.Master.getInstance()
    if p.id or not p.recovery_ms or not (p.recovery_ms > 0) or not intent or intent.retried or intent.waitingSwap or intent.location != master.currentLocation:
        return
    pending = _global.__bfPendingInput
    if pending and pending.method != "__bfRequestMoveOrig":
        return
    intent.retried = True
    _global.__bfRecovery(obj)
    _global.__bfDefer(intent.owner, "__bfRequestMoveOrig", intent.args)

def __bfLocationShot(obj):
    if not obj.param.id:
        _global.__bfRecovery(obj)
    this.__bfLocationShotOrig(obj)

def __bfNextSequence():
    this.__bfNextSequenceOrig()
    if this.__bfAdvanceReady:
        this.__bfAdvanceReady = False
        if this.__bfBursts and len(this.__bfBursts) > 0:
            _global.__bfVisualStart(this.__bfScene, this, this.__bfBursts[0])
    elif this.behavior == "fire_out" and this.__bfBursts:
        # All finalFrame listeners have run, including the native last shot.
        _global.__bfLinkAim(this)
    if not this.id:
        _global.__bfDrainInput()

def __bfHitTarget(event):
    figure = this.getWalker(event.targetID)
    if not figure and event.__bfPoint:
        return event.__bfPoint
    if figure and figure.behavior == "die":
        return event.__bfPoint or {"x":figure._x, "y":figure._y - 50}
    if figure and figure.__bfBursts and len(figure.__bfBursts) > 0:
        # Native hitTarget replaces FIRE_IN with DAMAGE then STAND.
        # Keep the accepted pose while still returning the impact point.
        if figure.behavior == "fire_in" and figure.__bfIncoming:
            return event.__bfPoint or {"x":figure._x, "y":figure._y - 50}
        if figure.__bfBursts[0].got > 0 and (figure.behavior == "fire" or figure.behavior == "fire_out"):
            return event.__bfPoint or {"x":figure._x, "y":figure._y - 50}
    point = this.__bfHitTargetOrig(event)
    return event.__bfPoint or point

def __bfProtectedVisual(figure):
    return figure and figure.__bfBursts and len(figure.__bfBursts) > 0 and figure.__bfBursts[0].got > 0 and (figure.behavior == "fire" or figure.behavior == "fire_out")

def __bfChangingWeapon(figure):
    return figure and (figure.behavior == "arm_in" or figure.behavior == "arm_out")

def __bfBreakMove(pos):
    # A late authoritative stop must correct position, not overwrite a swap.
    this.__bfStoppingMove = True
    this.__bfStopMoveOrig(pos)
    this.__bfStoppingMove = False

def __bfFinishMove(obj):
    figure = this.getWalker(obj.walker.id)
    if not _global.__bfProtectedVisual(figure) and not _global.__bfChangingWeapon(figure):
        this.__bfFinishMoveOrig(obj)

def __bfPosition(obj):
    walker = obj.walker
    figure = this.getWalker(walker.id)
    if walker.__bfStoppingMove and (_global.__bfProtectedVisual(figure) or _global.__bfChangingWeapon(figure)):
        this.placeWalker(figure, walker.x, walker.y)
        return
    if _global.__bfProtectedVisual(figure):
        # A real new step supersedes delayed cosmetic firing on observers.
        # An authoritative stop above only corrects the position.
        _global.__bfVisualFlush(this, figure, False)
    this.__bfPositionOrig(obj)

def __bfSwapBlocked(master):
    return master.currentState == "dead" or lol.server.SCMCommands.instance.__lcDeathAt

def __bfCurrentSwap(equip, location):
    swap = _global.__bfSwap
    if swap and swap.location == location and swap.panel.equipment == equip and equip.transferStack and swap.transfer == equip.transferStack[0]:
        return swap
    return None

def __bfPanelSwap():
    # Native WeaponPan locks changeFlag before calling PersEquip. Queue before
    # that lock; a replaced input must not leave the weapon button disabled.
    equip = this.equipment
    if not equip:
        return
    master = lol.core.Master.getInstance()
    if _global.__bfSwapBlocked(master):
        return
    if equip.transferStack and len(equip.transferStack) > 0:
        # Only a hotkey/button swap owns a repeat. An inventory transfer
        # must never turn a blocked keypress into a later weapon change.
        swap = _global.__bfCurrentSwap(equip, master.currentLocation)
        if swap and swap.panel == this and len(equip.transferStack) == 1:
            swap.again = not swap.again
            _global.__bfMoveIntent = None
        return
    if master.gamer.acManager:
        master.gamer.acManager.autoFireTargetDead()
    _global.__bfMoveIntent = None
    pending = _global.__bfPendingInput
    if pending and pending.owner == this and pending.method == "changeWeapon" and pending.location == master.currentLocation:
        # Both presses preceded the first send. Keep the shot deadline.
        _global.__bfCancelPending()
        return
    if _global.__bfDefer(this, "changeWeapon", []):
        return
    # No transfer is in flight: a flag left by a refusal is not a real lock.
    this.changeFlag = True
    this.__bfPanelSwapOrig()
    if equip.transferStack and len(equip.transferStack) == 1:
        _global.__bfSwap = {"panel":this, "transfer":equip.transferStack[0], "location":master.currentLocation, "again":False}

def __bfApplyTransfer(success):
    swap = _global.__bfSwap
    if not swap or swap.panel.equipment != this or not this.transferStack or swap.transfer != this.transferStack[0]:
        return this.__bfApplyTransferOrig(success)
    _global.__bfSwap = None
    # Native applyTransfer updates BOTH slots and dispatches changePrimary.
    # Re-enter the normal panel path only after it has finished.
    this.__bfApplyTransferOrig(success)
    if not swap.again or _global.__bfPendingInput:
        return
    master = lol.core.Master.getInstance()
    if master.currentLocation != swap.location or master.gamer.equipment != this or swap.panel.equipment != this:
        return
    if _global.__bfSwapBlocked(master):
        _global.__bfMoveIntent = None
        return
    move = _global.__bfMoveIntent
    if success and len(this.transferStack) == 0:
        swap.panel.changeWeapon()
    # A click AFTER the double press must follow the return request, or the
    # server would stop the new walk when applying the second change.
    if move and move.waitingSwap and move.location == swap.location:
        move.owner.movePlayer.apply(move.owner, move.args)

def __bfCancelUnsentTransfer(transfer):
    # No ACK will arrive for a locally filtered command. Remove its exact
    # queue entry, preserving earlier requests and their FIFO callbacks.
    i = 0
    while i < len(this.transferStack):
        if this.transferStack[i] == transfer:
            this.transferStack.splice(i, 1)
            this.__applyTransfer(False, transfer)
            this.dispatchEvent({"type":lol.gpui.DDEvents.TRANSFER_ERROR})
            return
        i = i + 1

def __bfTransferRequest(transfer):
    if not this.checkTransfer(transfer):
        _global.__bfCancelUnsentTransfer.apply(this, [transfer])
        return
    source = transfer["from"]
    dest = transfer.to
    # Native slot indices occupy the low byte, maskIndex the next byte.
    sourceID = source.maskIndex * 256 + source.index
    destID = dest.maskIndex * 256 + dest.index
    oid = new(lol.data.BigUINT, new(lol.data.BigUINTCluster, transfer.item.id))
    message = new(lol.server.mess.CSM_SSMove, sourceID, destID, oid)
    if this.XMC.Send(message):
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.transferAck)
        return
    _global.__bfCancelUnsentTransfer.apply(this, [transfer])

def __bfLocationKill():
    _global.__bfClearInput()
    this.__bfLocationKillOrig()
'''

REQUESTS = (
    (('core','location','Location'), 'movePlayer', '__bfRequestMoveOrig', ('cell','spliceNum')),
    (('core','objects','ItemActivator'), 'fire', '__bfRequestFireOrig', ('targetType','target')),
    (('core','objects','ItemActivator'), 'strike', '__bfRequestStrikeOrig', ('targetType','target')),
    (('core','objects','ItemActivator'), 'loadObject', '__bfRequestLoadOrig', ('fireArm','ammo')),
    (('core','objects','ItemActivator'), 'useObjectIdle', '__bfRequestHealOrig', ('item',)),
    (('core','objects','ItemActivator'), 'useObjectToTarget', '__bfRequestTargetHealOrig', ('item','target')),
    (('core','objects','ItemActivator'), 'unloadObject', '__bfRequestUnloadOrig', ('fireArm',)),
    (('core','objects','ItemActivator'), 'changeUseMode', '__bfRequestModeOrig', ('fireArm','mode')),
    (('core','player','PersEquip'), 'changePrimary', '__bfRequestSwapOrig', ()),
    # These methods install useAck listeners or start UI effects. Defer them
    # before those side effects, not just ItemActivator's eventual request.
    (('core','player','PersEquip'), 'loadFireArm', '__bfEquipLoadOrig', ('fireArm','ammo')),
    (('core','player','PersEquip'), 'unloadFireArm', '__bfEquipUnloadOrig', ('fireArm',)),
    (('core','player','PersEquip'), 'changeFireMode', '__bfEquipModeOrig', ('mode',)),
    (('core','player','PersEquip'), 'useHealItem', '__bfEquipHealOrig', ()),
    (('core','player','PersEquip'), 'useEatItem', '__bfEquipEatOrig', ()),
)


def patches(Asm, undef):
    source = SOURCE
    for i, (path, method, keep, params) in enumerate(REQUESTS):
        args = ', '.join(params)
        if method in ('fire', 'strike'):
            empty = '''
        if this.useType == lol.core.objects.Item.FIRE and this.gamer:
            gun = this.gamer.equipment.primaryItem
            if gun and gun.__className == "FireArm" and gun.ammo_count == 0 and lol.gpui.UserSettings.getSetting(lol.gpui.UserSettings.AUTO_RELOAD):
                master = lol.core.Master.getInstance()
                _global.__bfMoveIntent = None
                pending = {"owner":this, "method":"__bfRequestFireOrig", "args":[targetType, target], "location":master.currentLocation, "emptyGun":gun}
                _global.__bfQueueAfterAck(pending, this)
            elif _global.__bfMoveIntent:
                # Movement made this a fresh press, not automatic repeat fire.
                _global.__bfHoldControl(this, "__bfRequestFireOrig", [targetType, target], this)
        elif this.gamer:
            _global.__bfHoldControl(this, "__bfRequestFireOrig", [targetType, target], this)
''' if method == 'fire' else ''
            source += f'''
def __bfRequest{i}({args}):
    # Keep the native acknowledgement latch; a repeated space must neither
    # restart the aim/swing bar nor enqueue another request/timer.
    if this.coolDownBlock:{empty}
        return
    _global.__bfMoveIntent = None
    if _global.__bfDefer(this, "{keep}", [{args}]):
        return
    return this.{keep}({args})
'''
            continue
        stop_auto = ''
        if method in ('changePrimary', 'movePlayer'):
            # Stop repeat fire even before recovery starts, while still aiming.
            stop_auto = '''    master = lol.core.Master.getInstance()
    if master.gamer.acManager:
        master.gamer.acManager.autoFireTargetDead()
'''
        if method == 'changePrimary':
            stop_auto = """    if _global.__bfSwapBlocked(lol.core.Master.getInstance()):
        return
""" + stop_auto
        remember = '    _global.__bfMoveIntent = None\n'
        if method == 'movePlayer':
            remember = '''    master = lol.core.Master.getInstance()
    _global.__bfMoveIntent = {"owner":this, "args":[cell, spliceNum], "location":master.currentLocation, "retried":False}
'''
            source += f'''
def __bfRequest{i}({args}):
{stop_auto}{remember}    _global.__bfCancelPending()
    swap = _global.__bfSwap
    if swap and swap.again and _global.__bfCurrentSwap(master.gamer.equipment, master.currentLocation):
        # Keep only the latest destination until the first swap resolves.
        # A late breakMv still belongs to the previous, already sent walk.
        _global.__bfMoveIntent.waitingSwap = True
        return
    return this.{keep}({args})
'''
            continue
        # Native item methods set useType and install listeners before they
        # discover the busy latch. Leave the in-flight action untouched.
        if path[-1] == 'ItemActivator':
            remember = "    if this.coolDownBlock:\n        return\n" + remember
        elif method in ('unloadFireArm', 'changeFireMode', 'useHealItem', 'useEatItem'):
            remember = f"""    if this.gamer.itemActivator.coolDownBlock:
        _global.__bfHoldControl(this, "{keep}", [{args}], this.gamer.itemActivator)
        return
""" + remember
        if method == 'loadFireArm':
            remember += """    if _global.__bfHoldReload(this, fireArm, ammo):
        return
"""
        send = 'return _global.__bfSendReload(this, fireArm, ammo)' if method == 'loadFireArm' else f'return this.{keep}({args})'
        if method in ('unloadFireArm', 'changeFireMode'):
            send = f'return _global.__bfWeaponCommand(this, "{keep}", [{args}])'
        source += f'''
def __bfRequest{i}({args}):
{stop_auto}{remember}    if _global.__bfDefer(this, "{keep}", [{args}]):
        return
    {send}
'''
    functions = Compiler(Asm, undef).functions(source)
    bodies = {name:(params,body) for name,params,body in functions}
    wraps=[]
    for path,method,keep,helper in (
        (('core','objects','ItemActivator'),'breakAction','__bfBreakActionOrig','__bfBreakAction'),
        (('core','objects','ItemActivator'),'useAck','__bfUseAckOrig','__bfUseAck'),
        (('core','objects','ItemActivator'),'useFirearmAck','__bfFireAckOrig','__bfFireAck'),
        (('core','objects','ItemActivator'),'useMeleeAck','__bfMeleeAckOrig','__bfMeleeAck'),
        (('services','AutoCommandManager'),'canFire','__bfCanFireOrig','__bfCanFire'),
        (('core','player','PersEquip'),'reloadloadFireArm','__bfReloadOrig','__bfReload'),
        (('server','XMLConnection'),'sendNotification','__bfRecoveryNotifyOrig','__bfRecoveryNotify'),
        (('core','location','Location'),'faShot','__bfLocationShotOrig','__bfLocationShot'),
        (('core','location','Location'),'breakMv','__bfRetryMoveOrig','__bfRetryMove'),
        (('gpui','LocationInterface'),'startExitTimer','__bfExitTimerOrig','__bfExitTimer'),
        (('core','location','LocWalker'),'breakMove','__bfStopMoveOrig','__bfBreakMove'),
        (('core','location','Char'),'nextSequence','__bfNextSequenceOrig','__bfNextSequence'),
        (('core','location','DisplayLocScene'),'hitTarget','__bfHitTargetOrig','__bfHitTarget'),
        (('core','location','DisplayLocScene'),'finishMove','__bfFinishMoveOrig','__bfFinishMove'),
        (('core','location','DisplayLocScene'),'position','__bfPositionOrig','__bfPosition'),
        (('gpui','WeaponPan'),'changeWeapon','__bfPanelSwapOrig','__bfPanelSwap'),
        (('core','player','PersEquip'),'requestTranfer','__bfTransferRequestOrig','__bfTransferRequest'),
        (('core','player','PersEquip'),'applyTransfer','__bfApplyTransferOrig','__bfApplyTransfer'),
        (('core','location','Location'),'kill','__bfLocationKillOrig','__bfLocationKill'),
    ):
        params,body=bodies[helper]
        wraps.append((path,method,keep,params,body))
    for i,(path,method,keep,_) in enumerate(REQUESTS):
        params,body=bodies[f'__bfRequest{i}']
        wraps.append((path,method,keep,params,body))
    return dict(globals=functions,wraps=tuple(wraps))
