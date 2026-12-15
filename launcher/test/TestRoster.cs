// Real TCP frames into GameProbe and actual AuthPanel selection state.
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

static class TestRoster
{
    static int checks;
    static void Check(bool ok, string label)
    {
        if (!ok) throw new Exception(label);
        checks++;
        Console.WriteLine("ok " + label);
    }
    static string Read(NetworkStream stream)
    {
        MemoryStream bytes = new MemoryStream();
        int c;
        while ((c = stream.ReadByte()) > 0) bytes.WriteByte((byte)c);
        return Encoding.UTF8.GetString(bytes.ToArray());
    }
    static Pers[] Probe(string[] frames)
    {
        TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        int port = ((IPEndPoint)listener.LocalEndpoint).Port;
        Exception failure = null;
        Thread worker = new Thread(delegate()
        {
            try
            {
                using (TcpClient client = listener.AcceptTcpClient())
                using (NetworkStream stream = client.GetStream())
                {
                    stream.ReadTimeout = 5000;
                    Read(stream);
                    byte[] hello = Encoding.UTF8.GetBytes("hello;minor=2;major=0;\0");
                    stream.Write(hello, 0, hello.Length);
                    Read(stream);
                    foreach (string frame in frames)
                    {
                        byte[] bytes = Encoding.UTF8.GetBytes(frame + "\0");
                        stream.Write(bytes, 0, bytes.Length);
                    }
                }
            }
            catch (Exception e) { failure = e; }
        });
        worker.IsBackground = true;
        worker.Start();
        Pers[] chars;
        Verdict verdict = GameProbe.Check("127.0.0.1", port, new string('a', 32), out chars);
        worker.Join(6000);
        listener.Stop();
        if (failure != null) throw failure;
        Check(verdict == Verdict.Ok, "credential accepted independently of roster validity");
        return chars;
    }
    static string Character(long cid, int slot)
    {
        return "persInfo;cid=" + cid + ";num=" + slot + ";name=@Hero" + cid + "@;level=17;loc=@Abu%26Hamed@;";
    }
    static void CheckLaunch(Pers selected, bool create, string suffix)
    {
        TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        string login = null;
        Exception failure = null;
        string token = "T" + new string('b', 32);
        Thread worker = new Thread(delegate()
        {
            try
            {
                using (TcpClient client = listener.AcceptTcpClient())
                using (NetworkStream stream = client.GetStream())
                {
                    stream.ReadTimeout = 5000;
                    Read(stream);
                    byte[] hello = Encoding.UTF8.GetBytes("hello;minor=2;major=0;\0");
                    stream.Write(hello, 0, hello.Length);
                    login = Read(stream);
                    byte[] ack = Encoding.UTF8.GetBytes("cmdAck;res=0;token=@" + token + "@;\0");
                    stream.Write(ack, 0, ack.Length);
                }
            }
            catch (Exception e) { failure = e; }
        });
        worker.IsBackground = true;
        worker.Start();
        string credential = GameProbe.LaunchCredential("127.0.0.1", ((IPEndPoint)listener.LocalEndpoint).Port,
                                                      new string('a', 32), selected, create);
        Check(worker.Join(6000), "launch probe completed");
        listener.Stop();
        if (failure != null) throw failure;
        Check(login == "login;hash=@" + new string('a', 32) + suffix + "@;launch=1;" && credential == token,
              "modern launch receives a ticket for " + suffix);
    }
    static object Field(AuthPanel panel, string name)
    {
        return typeof(AuthPanel).GetField(name, BindingFlags.NonPublic | BindingFlags.Instance).GetValue(panel);
    }
    static void Click(AuthPanel panel, int index)
    {
        typeof(AuthPanel).GetMethod("OnMouseClick", BindingFlags.NonPublic | BindingFlags.Instance)
            .Invoke(panel, new object[] { new MouseEventArgs(MouseButtons.Left, 1, Theme.S(45), Theme.S(220 + index * 29), 0) });
    }
    [STAThread]
    static int Main()
    {
        try
        {
            Theme.Init();
            Check(GameProbe.LaunchCredential("127.0.0.1", 0, "legacy-hash", new Pers(), false) == "legacy-hash",
                  "legacy play bypasses ticket server entirely");
            CheckLaunch(new Pers { Id = 42 }, false, ".42");
            CheckLaunch(new Pers { Id = 42 }, true, ".create");
            CheckLaunch(null, false, ".create");
            string ack = "cmdAck;res=0;";
            Pers[] one = Probe(new string[] { ack, Character(1, 99), "accountInfo;nPers=1;" });
            Check(one.Length == 1 && one[0].Id == 1 && one[0].Slot == 99 && one[0].Place == "Abu&Hamed", "CID and real slot are decoded");
            int[] slots = { 0, 2, 7, 20, 50, 99 };
            string[] full = new string[8];
            full[0] = ack;
            for (int i = 0; i < 6; i++) full[i + 1] = Character(i + 10, slots[5 - i]);
            full[7] = "accountInfo;nPers=6;";
            Pers[] chars = Probe(full);
            Check(chars.Length == 6 && chars[0].Slot == 0 && chars[5].Slot == 99, "six sparse slots sorted without renumbering");
            foreach (string[] bad in new string[][] {
                new string[] { ack, Character(1, 0), "accountInfo;nPers=2;" },
                new string[] { ack, Character(1, 0) },
                new string[] { ack, Character(1, 0), Character(1, 2), "accountInfo;nPers=2;" },
                new string[] { ack, Character(1, 0), Character(2, 0), "accountInfo;nPers=2;" },
                new string[] { ack, Character(0, 0), "accountInfo;nPers=1;" },
                new string[] { ack, Character(1, 100), "accountInfo;nPers=1;" },
                new string[] { ack, Character(1, 1), "persInfo;num=0;name=@MissingID@;", "accountInfo;nPers=2;" },
                new string[] { ack, "persInfo;cid=1;name=@MissingSlot@;", "accountInfo;nPers=1;" }
            }) Check(Probe(bad) == null, "invalid or incomplete roster rejected");
            Check(Probe(new string[] { ack, "accountInfo;nPers=0;" }).Length == 0, "empty account is complete");
            using (AuthPanel panel = new AuthPanel())
            {
                panel.ShowAccount("account", null);
                Check(!panel.RosterReady && panel.SelectedCharacter == null, "loading cannot authorize play");
                int creates = 0;
                panel.CreateCharacter += delegate { creates++; };
                Pers[] legacy = Probe(new string[] { ack, "persInfo;num=0;name=@First@;", "accountInfo;nPers=1;" });
                panel.ShowAccount("account", legacy);
                Check(!panel.CanCreate && GameProbe.LaunchHash("h", panel.SelectedCharacter, false) == "h",
                      "legacy server keeps native login");
                panel.ShowAccount("account", one);
                Click(panel, 0);
                Check(creates == 0, "creator waits for launcher readiness");
                panel.LaunchEnabled = true;
                Click(panel, 0);
                Check(creates == 1 && panel.CanCreate, "one character has a creator instead of a duplicate");
                Check(GameProbe.LaunchHash("h", one[0], true) == "h.create" &&
                      GameProbe.LaunchHash("h", one[0], false) == "h.1", "creator and selection are distinct");
                panel.ShowAccount("account", chars);
                Check(!panel.CanCreate, "full account disables creation");
                Pers[] five = new Pers[5];
                Array.Copy(chars, five, 5);
                panel.ShowAccount("account", five);
                Click(panel, 5);
                Check(creates == 2, "sixth row opens creator");
                panel.RosterLoading();
                Click(panel, 5);
                Check(!panel.CanCreate && creates == 2, "loading blocks creation");
                string[] seven = new string[9];
                Array.Copy(full, seven, 7);
                seven[7] = Character(99, 98);
                seven[8] = "accountInfo;nPers=7;";
                Pers[] larger = Probe(seven);
                panel.ShowAccount("account", larger);
                typeof(AuthPanel).GetMethod("OnMouseClick", BindingFlags.NonPublic | BindingFlags.Instance)
                    .Invoke(panel, new object[] { new MouseEventArgs(MouseButtons.Left, 1, Theme.S(40), Theme.S(180), 0) });
                Click(panel, 0);
                Check(!panel.CanCreate && panel.SelectedCharacter.Id == larger[6].Id, "seventh character is selectable");
                panel.ShowAccount("account", chars);
                for (int i = 0; i < chars.Length; i++)
                {
                    Click(panel, i);
                    Check(panel.SelectedCharacter.Id == chars[i].Id, "each row selects its own character");
                    Check((string)Field(panel, "name") == chars[i].Name && (string)Field(panel, "place") == chars[i].Place,
                          "selected preview reflects character");
                }
                long selected = panel.SelectedCharacter.Id;
                Array.Reverse(chars);
                panel.RosterLoading();
                panel.ShowAccount("account", chars);
                Check(panel.SelectedCharacter.Id == selected, "refresh preserves ID rather than row index");
                panel.SelectionLocked = true;
                Click(panel, 1);
                Check(panel.SelectedCharacter.Id == selected, "launch freezes selection");
                panel.SelectionLocked = false;
                panel.RosterUnavailable();
                Click(panel, 1);
                Check(!panel.RosterReady && panel.SelectedCharacter.Id == selected, "failed refresh blocks play and stale rows");
                int retries = 0;
                panel.RetryRoster += delegate { retries++; };
                typeof(AuthPanel).GetMethod("OnMouseClick", BindingFlags.NonPublic | BindingFlags.Instance)
                    .Invoke(panel, new object[] { new MouseEventArgs(MouseButtons.Left, 1, Theme.S(40), Theme.S(180), 0) });
                Check(retries == 1, "roster error is retryable");
                panel.ShowLogin();
                Check(!panel.RosterReady && panel.SelectedCharacter == null, "logout drops character identity");
            }
            Console.WriteLine("PASS " + checks + " checks");
            return 0;
        }
        catch (Exception e) { Console.WriteLine(e); return 1; }
    }
}
