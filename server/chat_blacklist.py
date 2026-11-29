"""Per-character chat restrictions, cached by stable character ID."""
import storage
from protocol import Str


LIMIT = 200


class Blacklist:
    def __init__(self, session, store):
        self.session, self.store = session, store
        self.owner = None
        self.rows = {}

    def load(self, refresh=False):
        owner = self.session.char_id
        if owner != self.owner or refresh:
            self.rows = {}
            if owner:
                rows = self.store.db.execute(
                    'SELECT b.ignored_id, c.name, b.hide_public, b.block_private '
                    'FROM char_chat_blacklist b JOIN characters c ON c.id = b.ignored_id '
                    'WHERE b.char_id = ? ORDER BY b.ignored_id LIMIT ?', (owner, LIMIT)).fetchall()
                self.rows = {row['ignored_id']: dict(ignored_id=row['ignored_id'], name=row['name'],
                             public=row['hide_public'], private=row['block_private']) for row in rows}
            self.owner = owner
        return self.rows

    def blocks(self, char_id, private=False):
        row = self.load().get(char_id)
        return bool(row and row['private' if private else 'public'])

    def blocks_nick(self, nick):
        return any(row['private'] and row['name'].casefold() == nick.casefold()
                   for row in self.load().values())

    def blocks_frame(self, params):
        import rooms  # Keep the Session/rooms/combat startup order unchanged.
        group = params.get('group')
        # The public checkbox includes party chat; clan chat stays visible.
        if group not in (None, -1, 0, 1, 4, 6):
            return False
        sender = params.get('from')
        if not isinstance(sender, int) or sender <= 0:
            return False
        if not rooms.is_player_id(sender):
            return False
        sender -= rooms.PLAYER_ID_BASE
        return self.blocks(sender, private=group in (None, -1))

    def snapshot(self, request, error=''):
        rows = sorted(self.load().values(), key=lambda row: row['name'].casefold())
        self.session.send('bl', phase=0, req=request, res=int(bool(error)), text=Str(error))
        for row in rows:
            self.session.send('bl', phase=1, req=request, nick=Str(row['name']),
                              public=row['public'], private=row['private'])
        self.session.send('bl', phase=2, req=request)

    def handle(self, params):
        request = params.get('req', 0)
        if not isinstance(request, int) or not 0 <= request <= 2147483647:
            request = 0
        if not self.session.char_id or self.session.char is None:
            self.snapshot(request, 'Сначала выберите персонажа.')
            return
        op = params.get('op', 'list')
        error = ''
        if op == 'list':
            self.load(refresh=True)
        elif op not in ('add', 'remove', 'set'):
            error = 'Неизвестное действие.'
        else:
            nick = params.get('nick')
            if not isinstance(nick, str) or not 1 <= len(nick.strip()) <= 32:
                error = 'Введите никнейм персонажа.'
            else:
                with storage.atomic(self.store.db):
                    self.store.lock_quest_character(self.session.char_id)
                    target = self.store.character_by_name(nick.strip())
                    self.load(refresh=True)
                    if target is None:
                        error = 'Персонаж не найден.'
                    elif target['id'] == self.session.char_id:
                        error = 'Нельзя добавить себя в чёрный список.'
                    elif op == 'add':
                        if target['id'] not in self.rows:
                            if len(self.rows) >= LIMIT:
                                error = 'В чёрном списке может быть не более 200 персонажей.'
                            else:
                                self.store.db.execute(
                                    'INSERT INTO char_chat_blacklist '
                                    '(char_id, ignored_id, hide_public, block_private) VALUES (?, ?, 1, 1)',
                                    (self.session.char_id, target['id']))
                    elif op == 'remove':
                        self.store.db.execute(
                            'DELETE FROM char_chat_blacklist WHERE char_id = ? AND ignored_id = ?',
                            (self.session.char_id, target['id']))
                    elif target['id'] not in self.rows:
                        error = 'Персонажа нет в чёрном списке.'
                    elif params.get('public') not in (0, 1) or params.get('private') not in (0, 1):
                        error = 'Неверные настройки чёрного списка.'
                    else:
                        self.store.db.execute(
                            'UPDATE char_chat_blacklist SET hide_public = ?, block_private = ? '
                            'WHERE char_id = ? AND ignored_id = ?',
                            (params['public'], params['private'], self.session.char_id, target['id']))
                # Publish/cache only committed state; never the speculative update.
                self.load(refresh=True)
        self.snapshot(request, error)
