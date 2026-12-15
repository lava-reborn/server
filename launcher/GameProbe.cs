// Asking the game server the two questions the window needs answered:
// is it there, and is this password right.
//
// Both are asked over the game socket itself, with the client's own
// handshake -- hello, login, cmdAck -- because that is the only authority on
// either. No new endpoint, no second copy of the rules, and the answer the
// launcher shows is the answer the client would have got.
//
// The probe logs in and leaves without selecting a character, so it never
// touches the world: server.py has no objection to a second session on one
// account, and Session.close() on a session that picked nobody does nothing.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Text;

// One character of the account, as persInfo lists it.
// Level 0 and an empty place are "not said" (an older server).
class Pers
{
    public string Name = "", Place = "";
    public long Id;
    public int Slot, Level;
}

enum Verdict
{
    Ok,
    BadCredentials,
    Banned,
    Unreachable,
    Unexpected,
}

static class GameProbe
{
    internal const int PageSize = 6;
    // accounts.py allocates slot IDs independently of the roster size.
    const int SlotLimit = 100;
    const int RosterMs = 3000;
    internal static string LaunchHash(string hash, Pers selected, bool create)
    {
        if (selected == null) return hash + ".create";
        if (selected.Id == 0) return hash;
        return hash + "." + (create ? "create" : selected.Id.ToString(System.Globalization.CultureInfo.InvariantCulture));
    }

    const int ConnectMs = 6000;
    const int ReadMs = 12000;

    // Frame: "<name>;<key>=<value>;" terminated by NUL, UTF-8 (protocol.py).
    static void Send(NetworkStream s, string frame)
    {
        byte[] b = Encoding.UTF8.GetBytes(frame);
        s.Write(b, 0, b.Length);
        s.WriteByte(0);
        s.Flush();
    }

    static string Read(NetworkStream s, Stopwatch roster = null)
    {
        MemoryStream buf = new MemoryStream();
        int timeout = 0;
        while (true)
        {
            if (roster != null)
            {
                int remaining = RosterMs - (int)roster.ElapsedMilliseconds;
                if (remaining <= 0) return null;
                if (timeout != remaining) s.ReadTimeout = timeout = remaining;
            }
            int c = s.ReadByte();
            if (c < 0) return null;          // closed under us
            if (c == 0) break;
            if (buf.Length >= 65536) return null;
            buf.WriteByte((byte)c);
        }
        return Encoding.UTF8.GetString(buf.ToArray());
    }

    static string Name(string frame)
    {
        int i = frame.IndexOf(';');
        return i < 0 ? frame : frame.Substring(0, i);
    }

    static Dictionary<string, string> Params(string frame)
    {
        Dictionary<string, string> d = new Dictionary<string, string>();
        string[] parts = frame.Split(';');
        for (int i = 1; i < parts.Length; i++)
        {
            int eq = parts[i].IndexOf('=');
            if (eq <= 0) continue;
            d[parts[i].Substring(0, eq)] = parts[i].Substring(eq + 1);
        }
        return d;
    }

    static TcpClient Open(string host, int port)
    {
        TcpClient c = new TcpClient();
        IAsyncResult ar = c.BeginConnect(host, port, null, null);
        if (!ar.AsyncWaitHandle.WaitOne(ConnectMs, false))
        {
            try { c.Close(); } catch { }
            return null;
        }
        try { c.EndConnect(ar); }
        catch { try { c.Close(); } catch { } return null; }
        c.NoDelay = true;
        return c;
    }

    // The status line: the server answers hello, or it does not.
    public static bool Ping(string host, int port)
    {
        TcpClient c = null;
        try
        {
            c = Open(host, port);
            if (c == null) return false;
            NetworkStream s = c.GetStream();
            s.ReadTimeout = ReadMs;
            s.WriteTimeout = ReadMs;
            Send(s, "hello;minor=2;major=0;");
            string frame = Read(s);
            return frame != null && Name(frame) == "hello";
        }
        catch { return false; }
        finally { if (c != null) try { c.Close(); } catch { } }
    }

    public static Verdict Check(string host, int port, string hash)
    {
        Pers[] chars;
        return Check(host, port, hash, out chars);
    }

    // The same question, and on a yes the account's characters as well: the
    // server follows cmdAck with one persInfo per character in slot
    // order and then accountInfo, unasked.
    public static Verdict Check(string host, int port, string hash, out Pers[] chars)
    {
        string ignored;
        return Request(host, port, hash, false, out chars, out ignored);
    }

    internal static string Ticket(string host, int port, string selection)
    {
        Pers[] ignored;
        string token;
        Verdict result = Request(host, port, selection, true, out ignored, out token);
        if (result != Verdict.Ok || token == null)
            throw new IOException("Не удалось подтвердить вход. Обновите список персонажей.");
        return token;
    }

    internal static string LaunchCredential(string host, int port, string hash, Pers selected, bool create)
    {
        string selection = LaunchHash(hash, selected, create);
        // A roster without CIDs belongs to the legacy protocol, which has
        // neither selected-character login nor one-use launch tickets.
        return selected != null && selected.Id == 0 ? selection : Ticket(host, port, selection);
    }

    static Verdict Request(string host, int port, string hash, bool launch, out Pers[] chars, out string token)
    {
        token = null;
        chars = new Pers[0];
        TcpClient c = null;
        try
        {
            c = Open(host, port);
            if (c == null) return Verdict.Unreachable;
            NetworkStream s = c.GetStream();
            s.ReadTimeout = ReadMs;
            s.WriteTimeout = ReadMs;

            Send(s, "hello;minor=2;major=0;");
            string frame = Read(s);
            if (frame == null) return Verdict.Unreachable;
            if (Name(frame) != "hello") return Verdict.Unexpected;

            Send(s, "login;hash=@" + hash + "@;" + (launch ? "launch=1;" : ""));

            // cmdAck is first, but the server follows it with the account's
            // state without being asked, so read until the acknowledgement
            // rather than assuming it is frame one.
            for (int i = 0; i < 16; i++)
            {
                frame = Read(s);
                if (frame == null) return Verdict.Unexpected;
                if (Name(frame) != "cmdAck") continue;

                string res;
                if (!Params(frame).TryGetValue("res", out res)) return Verdict.Unexpected;
                if (res == "0" && launch)
                {
                    string value;
                    if (!Params(frame).TryGetValue("token", out value)) return Verdict.Unexpected;
                    value = Text(value);
                    if (!System.Text.RegularExpressions.Regex.IsMatch(value, "^T[0-9a-f]{32}$"))
                        return Verdict.Unexpected;
                    token = value;
                }
                else if (res == "0") chars = Characters(s);
                try { Send(s, "logout;"); } catch { }
                switch (res)
                {
                    case "0": return Verdict.Ok;
                    case "1": return Verdict.BadCredentials;
                    case "2": return Verdict.Banned;
                    default: return Verdict.Unexpected;
                }
            }
            return Verdict.Unexpected;
        }
        catch (IOException) { return Verdict.Unreachable; }
        catch (SocketException) { return Verdict.Unreachable; }
        catch { return Verdict.Unexpected; }
        finally { if (c != null) try { c.Close(); } catch { } }
    }

    // Read on to accountInfo, which closes the account state, and keep the
    // persInfo frames on the way: name, level and the place the character
    // comes back to (server.py, Session.login). Strings on the wire are
    // wrapped in @...@ and escaped. An incomplete list cannot authorize play.
    static Pers[] Characters(NetworkStream s)
    {
        List<Pers> chars = new List<Pers>();
        try
        {
            Stopwatch roster = Stopwatch.StartNew();
            for (int i = 0; i < SlotLimit + 32; i++)
            {
                string frame = Read(s, roster);
                if (frame == null) break;
                string name = Name(frame);
                if (name == "accountInfo")
                {
                    string count;
                    int expected;
                    if (!Params(frame).TryGetValue("nPers", out count) ||
                        !int.TryParse(count, out expected) || expected < 0 ||
                        expected > SlotLimit || expected != chars.Count) return null;
                    chars.Sort(delegate(Pers a, Pers b) { return a.Slot.CompareTo(b.Slot); });
                    // Older servers only support the native default slot.
                    if (chars.Count > 0 && chars[0].Id == 0)
                        return chars[0].Slot == 0 ? new Pers[] { chars[0] } : null;
                    return chars.ToArray();
                }
                if (name != "persInfo") continue;
                Dictionary<string, string> p = Params(frame);
                string v;
                if (chars.Count >= SlotLimit || !p.TryGetValue("name", out v)) return null;
                Pers c = new Pers();
                c.Name = Text(v);
                if (p.TryGetValue("cid", out v) && (!long.TryParse(v, out c.Id) || c.Id <= 0)) return null;
                if (chars.Count > 0 && (chars[0].Id == 0) != (c.Id == 0)) return null;
                if (!p.TryGetValue("num", out v) ||
                    !int.TryParse(v, out c.Slot) || c.Slot < 0 || c.Slot >= SlotLimit) return null;
                foreach (Pers previous in chars)
                    if (previous.Slot == c.Slot || (c.Id != 0 && previous.Id == c.Id)) return null;
                if (string.IsNullOrWhiteSpace(c.Name)) return null;
                if (p.TryGetValue("level", out v)) int.TryParse(v, out c.Level);
                if (p.TryGetValue("loc", out v)) c.Place = Text(v);
                chars.Add(c);
            }
        }
        catch { }
        return null;  // A partial reply must not replace the previous roster.
    }

    // A string off the wire: @...@ taken off and XMLString.escape undone, in
    // one left-to-right pass, as protocol.unescape does it.
    static readonly string[,] ESCAPES = {
        { "%25", "%" }, { "%3C", "<" }, { "%3E", ">" }, { "%27", "'" },
        { "%5C", "\"" }, { "%26", "&" }, { "%40", "@" } };

    static string Text(string v)
    {
        if (v.Length >= 2 && v[0] == '@' && v[v.Length - 1] == '@') v = v.Substring(1, v.Length - 2);
        StringBuilder b = new StringBuilder(v.Length);
        for (int i = 0; i < v.Length; i++)
        {
            bool done = false;
            if (v[i] == '%' && i + 3 <= v.Length)
                for (int k = 0; k < ESCAPES.GetLength(0); k++)
                    if (string.CompareOrdinal(v, i, ESCAPES[k, 0], 0, 3) == 0)
                    {
                        b.Append(ESCAPES[k, 1]);
                        i += 2;
                        done = true;
                        break;
                    }
            if (!done) b.Append(v[i]);
        }
        return b.ToString().Trim();
    }
}
