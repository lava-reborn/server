"""Bounded maintenance of the authenticated login audit trail."""
import asyncio
import logging
import time


RETENTION = 30 * 86400
BATCH = 500
log = logging.getLogger('lava')


async def maintain(store):
    while True:
        try:
            now = time.time()
            import boss_switch
            boss_switch.prune_cache(store, now)
            while store.prune_login_history(now - RETENTION, limit=BATCH) == BATCH:
                await asyncio.sleep(.05)
            while store.prune_boss_switch_locks(now, limit=BATCH) == BATCH:
                await asyncio.sleep(.05)
        except Exception:
            log.exception('Could not prune login history / expired boss locks')
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(3600)
