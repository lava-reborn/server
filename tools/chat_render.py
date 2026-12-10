"""One HTML layout per chat redraw, preserving the native channel semantics."""
from avm_codegen import Compiler

SOURCE = '''
def __chatRender(rows, group):
    this.tempMessArr = rows
    limit = lol.gpui.UserSettings.getSetting(lol.gpui.UserSettings.NUMBER_OF_MESSAGE)
    if len(rows) > limit:
        rows.splice(0, len(rows) - limit)
    showTime = lol.gpui.UserSettings.getSetting(lol.gpui.UserSettings.SHOW_TIME_IN_CHAT)
    own = this.master.playerRegister.gamer.playerInfo.name
    parts = []
    i = 0
    while i < len(rows):
        row = rows[i]
        message = row.mess
        sender = row.fromID
        name = row.name
        channel = row.group
        recipient = row.to_name
        if row.withID:
            recipient = this.getName(row.withID)
        if sender == "server":
            name = "server"
            if channel == lol.core.Chat.CHAT_TRADE_CHANNEL or channel == lol.core.Chat.CHAT_HELP_CHANNEL or channel == lol.core.Chat.CHAT_WORLD_CHANNEL:
                name = own
        else:
            if sender == "events":
                name = "events"
            else:
                if name == None:
                    name = this.getName(sender)
        stamp = ""
        if showTime:
            stamp = " " + row.time + " "
        colon = message.indexOf(":", 0)
        if colon >= 0 and message.substring(3, colon) == this.master.gamer.playerInfo.name:
            message = "<b><i>" + message.substr(0, colon + 1) + "</i></b> " + message.substring(colon + 1, len(message))
        private = sender != None and (channel == None or channel == lol.core.Chat.CHAT_PRIVATE_CHANNEL)
        if name == "events":
            parts.push(stamp + message + "\\r")
        else:
            if name == "server":
                parts.push('Персонаж находится в офлайне.\\rОтправьте Ваше сообщение повторно после его возвращения в игру или <A HREF="asfunction:goToMailInterface"><U>напишите ему письмо</U></A> \\r')
            else:
                if private:
                    # The native renderer normalized htmlText after each row.
                    # A single assignment needs properly nested tags so private
                    # header formatting cannot escape into the message/history.
                    if recipient:
                        parts.push(stamp + ' <font color="#343f15"><A HREF="asfunction:selectPrivateUserNick,' + recipient + '"><b>[' + name + '] private [' + recipient + ']</b>:</A></font> <b>' + message + "</b>\\r")
                    else:
                        parts.push(stamp + ' <font color="#343f15"><A HREF="asfunction:selectPrivateUserNick,' + name + '"><b>[' + name + '] private [' + own + ']:</b></A></font> <b>' + message + "</b>\\r")
                else:
                    parts.push(stamp + ' <A HREF="asfunction:selectUserNick,' + name + '"><b>[' + name + ']:</b></A> ' + message + "\\r")
        i = i + 1
    this.chatOutput.htmlText = parts.join("")
    this.chatOutput.scroll = this.chatOutput.scroll + 1000
'''


def patches(Asm, undef):
    name, args, body = Compiler(Asm, undef).functions(SOURCE)[0]
    return dict(wraps=((('services', 'ChatPan'), 'showMessage', '__chatRenderOrig', args, body),))
